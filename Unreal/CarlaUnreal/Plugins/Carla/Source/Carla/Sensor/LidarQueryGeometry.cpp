// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "Carla/Sensor/LidarQueryGeometry.h"
#include "Carla.h"

#include <util/ue-header-guard-begin.h>
#include "Engine/World.h"
#include "Components/PrimitiveComponent.h"
#include "PhysicsEngine/BodyInstance.h"
#include "Physics/Experimental/PhysScene_Chaos.h"
#include "Physics/Experimental/PhysicsUserData_Chaos.h"
#include "Physics/PhysicsInterfaceUtils.h"
#include "PhysicsEngine/PhysicsObjectExternalInterface.h"
#include "ChaosInterfaceWrapperCore.h"
#include "CollisionQueryParams.h"
#include "Chaos/ISpatialAcceleration.h"
#include "Chaos/ISpatialAccelerationCollection.h"
#include "Chaos/SpatialAccelerationCollection.h"
#include "Chaos/ParticleHandle.h"
#include "Chaos/ShapeInstance.h"
#include "Chaos/ImplicitObject.h"
#include "Chaos/ImplicitObjectScaled.h"
#include "Chaos/TriangleMeshImplicitObject.h"
#include "Chaos/Convex.h"
#include "Chaos/Capsule.h"
#include "Chaos/Sphere.h"
#include "Chaos/Box.h"
#include "HAL/PlatformTime.h"
#include <util/ue-header-guard-end.h>

static TAutoConsoleVariable<int32> CVarLidarStaticCheckInterval(
    TEXT("carla.Lidar.StaticCheckInterval"), 30,
    TEXT("Ticks between checks of the static physics shapes for changes (streaming, spawned props),\n")
    TEXT("for the LiDAR ray backends that keep a copy of them. Movable shapes are re-read every tick."));

namespace CarlaLidarQueryGeometry
{
namespace
{
  using FLeaf = CarlaLidarQueryGeometry::FLeaf;

  class FCollectParticles final
    : public Chaos::ISpatialVisitor<Chaos::FAccelerationStructureHandle, Chaos::FReal>
  {
  public:
    TArray<const Chaos::FGeometryParticle *> Particles;

    virtual bool Overlap(const Chaos::TSpatialVisitorData<Chaos::FAccelerationStructureHandle> &Instance) override
    {
      if (const Chaos::FGeometryParticle *Particle = Instance.Payload.GetExternalGeometryParticle_ExternalThread())
      {
        Particles.Add(Particle);
      }
      return true;
    }

    virtual bool Raycast(const Chaos::TSpatialVisitorData<Chaos::FAccelerationStructureHandle> &, Chaos::FQueryFastData &) override
    {
      return true;
    }

    virtual bool Sweep(const Chaos::TSpatialVisitorData<Chaos::FAccelerationStructureHandle> &, Chaos::FQueryFastData &) override
    {
      return true;
    }
  };


  /// The query filter of the lidars' trace: single hit, complex, sensor
  /// trace channel, default responses (RayCastSemanticLidar::ShootLaser).
  Chaos::Filter::FQueryFilterData MakeLidarQueryFilter()
  {
    FCollisionQueryParams Params(FName(TEXT("Laser_Trace")), true);
    Params.bTraceComplex = true;
    return CreateChaosQueryFilterData(
        ECC_GameTraceChannel2, /*bTraceComplex=*/true,
        FCollisionResponseParams::DefaultResponseParam.CollisionResponse,
        Params, FCollisionObjectQueryParams::DefaultObjectQueryParam, /*bMultitrace=*/false);
  }

  /// FCollisionQueryFilterCallback::PreFilterImp for a single-hit trace with
  /// no ignored actors: the shape must be query-enabled, share the trace's
  /// complexity flag, and block the trace channel.
  bool ShapeBlocksTrace(const Chaos::FPerShapeData &Shape, const Chaos::Filter::FQueryFilterData &QueryFilter)
  {
    if (!Shape.GetQueryEnabled())
    {
      return false;
    }
    const Chaos::Filter::FCombinedShapeFilterData Combined = ChaosInterface::GetCombinedShapeFilterData(Shape);
    const Chaos::Filter::FShapeFilterData &ShapeFilter = Combined.GetShapeFilterData();
    const Chaos::EFilterFlags Common = ShapeFilter.GetFlags() & QueryFilter.GetFlags();
    if (!EnumHasAnyFlags(Common, Chaos::EFilterFlags::SimpleCollision | Chaos::EFilterFlags::ComplexCollision))
    {
      return false;
    }
    return QueryFilter.NarrowFilter(ShapeFilter) == Chaos::Filter::ENarrowFilterResult::Block;
  }

  void CollectLeaves(
      const Chaos::FGeometryParticle &Particle,
      const Chaos::Filter::FQueryFilterData &QueryFilter,
      TArray<FLeaf> &OutLeaves,
      int32 &OutSkipped)
  {
    const FTransform ParticleTM(FQuat(Particle.GetR()), FVector(Particle.GetX()));
    for (const TUniquePtr<Chaos::FPerShapeData> &Shape : Particle.ShapesArray())
    {
      if (!Shape.IsValid() || !ShapeBlocksTrace(*Shape, QueryFilter))
      {
        continue;
      }
      const Chaos::FImplicitObject *Geometry = Shape->GetGeometry();
      if (Geometry == nullptr)
      {
        continue;
      }
      Geometry->VisitLeafObjects(
          [&](const Chaos::FImplicitObject *Leaf, const Chaos::FRigidTransform3 &LeafTM, const int32, const int32, const int32)
          {
            FVector Scale(1.0);
            const Chaos::FImplicitObject *Inner = Leaf;
            const Chaos::EImplicitObjectType Type = Leaf->GetType();
            if (Chaos::IsScaled(Type))
            {
              const auto *Scaled = static_cast<const Chaos::FImplicitObjectScaled *>(Leaf);
              Scale = FVector(Scaled->GetScale());
              Inner = Scaled->GetInnerObject().Get();
            }
            else if (Chaos::IsInstanced(Type))
            {
              Inner = static_cast<const Chaos::FImplicitObjectInstanced *>(Leaf)->GetInnerObject().Get();
            }
            if (Inner == nullptr)
            {
              ++OutSkipped;
              return;
            }
            FLeaf &Out = OutLeaves.AddDefaulted_GetRef();
            Out.Concrete = Inner;
            Out.LocalToWorld = FTransform(FQuat::Identity, FVector::ZeroVector, Scale) * FTransform(LeafTM) * ParticleTM;
          });
    }
  }

  void AddQuad(TArray<uint32> &I, uint32 A, uint32 B, uint32 C, uint32 D)
  {
    I.Append({A, B, C, A, C, D});
  }

  /// A capsule from A to B (a sphere when A == B), tessellated. The chord
  /// error is Radius * (1 - cos(pi / Segments)), 0.9% of the radius.
  void AddCapsule(const FVector3f &A, const FVector3f &B, float Radius, TArray<FVector3f> &V, TArray<uint32> &I)
  {
    constexpr int32 Segments = 24;
    constexpr int32 HalfRings = 6;
    FVector3f Axis = B - A;
    const float Length = Axis.Size();
    Axis = Length > UE_KINDA_SMALL_NUMBER ? Axis / Length : FVector3f::UpVector;
    FVector3f X, Y;
    Axis.FindBestAxisVectors(X, Y);

    const uint32 Base = V.Num();
    int32 RingCount = 0;
    for (int32 Half = 0; Half < 2; ++Half)
    {
      const FVector3f &Center = Half == 0 ? A : B;
      for (int32 R = 0; R <= HalfRings; ++R)
      {
        // Latitude from -90 to 0 around A, then 0 to 90 around B.
        const float Lat = (Half == 0 ? -1.0f + float(R) / HalfRings : float(R) / HalfRings) * UE_HALF_PI;
        const float Z = FMath::Sin(Lat) * Radius;
        const float Rr = FMath::Cos(Lat) * Radius;
        for (int32 S = 0; S < Segments; ++S)
        {
          const float Lon = UE_TWO_PI * float(S) / Segments;
          V.Add(Center + Axis * Z + (X * FMath::Cos(Lon) + Y * FMath::Sin(Lon)) * Rr);
        }
        ++RingCount;
      }
    }
    for (int32 R = 0; R + 1 < RingCount; ++R)
    {
      for (int32 S = 0; S < Segments; ++S)
      {
        const uint32 S1 = (S + 1) % Segments;
        AddQuad(I, Base + R * Segments + S, Base + R * Segments + S1,
                Base + (R + 1) * Segments + S1, Base + (R + 1) * Segments + S);
      }
    }
  }

  void AddBox(const FVector3f &Min, const FVector3f &Max, TArray<FVector3f> &V, TArray<uint32> &I)
  {
    const uint32 B = V.Num();
    for (int32 C = 0; C < 8; ++C)
    {
      V.Add(FVector3f(C & 1 ? Max.X : Min.X, C & 2 ? Max.Y : Min.Y, C & 4 ? Max.Z : Min.Z));
    }
    AddQuad(I, B + 0, B + 1, B + 3, B + 2); // -Z
    AddQuad(I, B + 4, B + 6, B + 7, B + 5); // +Z
    AddQuad(I, B + 0, B + 4, B + 5, B + 1); // -Y
    AddQuad(I, B + 2, B + 3, B + 7, B + 6); // +Y
    AddQuad(I, B + 0, B + 2, B + 6, B + 4); // -X
    AddQuad(I, B + 1, B + 5, B + 7, B + 3); // +X
  }
} // namespace

bool Triangulate(const Chaos::FImplicitObject &Concrete, TArray<FVector3f> &V, TArray<uint32> &I)
{
  switch (Chaos::GetInnerType(Concrete.GetType()))
  {
    case Chaos::ImplicitObjectType::TriangleMesh:
    {
      const auto &Mesh = Concrete.GetObjectChecked<Chaos::FTriangleMeshImplicitObject>();
      const auto &Particles = Mesh.Particles();
      V.SetNumUninitialized(Particles.Size());
      for (uint32 Index = 0; Index < Particles.Size(); ++Index)
      {
        V[Index] = FVector3f(Particles.GetX(Index));
      }
      const Chaos::FTrimeshIndexBuffer &Elements = Mesh.Elements();
      if (Elements.RequiresLargeIndices())
      {
        const auto &Tris = Elements.GetLargeIndexBuffer();
        I.Reserve(Tris.Num() * 3);
        for (const auto &T : Tris)
        {
          I.Append({uint32(T[0]), uint32(T[1]), uint32(T[2])});
        }
      }
      else
      {
        const auto &Tris = Elements.GetSmallIndexBuffer();
        I.Reserve(Tris.Num() * 3);
        for (const auto &T : Tris)
        {
          I.Append({uint32(T[0]), uint32(T[1]), uint32(T[2])});
        }
      }
      return I.Num() > 0;
    }
    case Chaos::ImplicitObjectType::Box:
    {
      const auto &Box = Concrete.GetObjectChecked<Chaos::TBox<Chaos::FReal, 3>>();
      AddBox(FVector3f(Box.Min()), FVector3f(Box.Max()), V, I);
      return true;
    }
    case Chaos::ImplicitObjectType::Sphere:
    {
      const auto &Sphere = Concrete.GetObjectChecked<Chaos::TSphere<Chaos::FReal, 3>>();
      AddCapsule(Sphere.GetCenterf(), Sphere.GetCenterf(), Sphere.GetRadiusf(), V, I);
      return true;
    }
    case Chaos::ImplicitObjectType::Capsule:
    {
      const auto &Capsule = Concrete.GetObjectChecked<Chaos::FCapsule>();
      AddCapsule(Capsule.GetX1f(), Capsule.GetX2f(), Capsule.GetRadiusf(), V, I);
      return true;
    }
    case Chaos::ImplicitObjectType::Convex:
    {
      const auto &Convex = Concrete.GetObjectChecked<Chaos::FConvex>();
      for (int32 Index = 0; Index < Convex.NumVertices(); ++Index)
      {
        V.Add(FVector3f(Convex.GetVertex(Index)));
      }
      for (int32 Plane = 0; Plane < Convex.NumPlanes(); ++Plane)
      {
        const int32 Count = Convex.NumPlaneVertices(Plane);
        for (int32 K = 1; K + 1 < Count; ++K)
        {
          I.Append({uint32(Convex.GetPlaneVertex(Plane, 0)),
                    uint32(Convex.GetPlaneVertex(Plane, K)),
                    uint32(Convex.GetPlaneVertex(Plane, K + 1))});
        }
      }
      return I.Num() > 0;
    }
    default:
      return false;
  }
}

bool CullsBackFaces(const Chaos::FImplicitObject &Concrete)
{
  return Chaos::GetInnerType(Concrete.GetType()) == Chaos::ImplicitObjectType::TriangleMesh &&
         Concrete.GetObjectChecked<Chaos::FTriangleMeshImplicitObject>().GetCullsBackFaceRaycast();
}

void FCollector::Collect(UWorld &World, FCollectResult &Out)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(CarlaLidarQueryGeometry::FCollector::Collect);
  Out = FCollectResult();
  FPhysScene *PhysScene = World.GetPhysicsScene();
  if (PhysScene == nullptr || PhysScene->GetSpacialAcceleration() == nullptr)
  {
    return;
  }

  static const Chaos::Filter::FQueryFilterData QueryFilter = MakeLidarQueryFilter();

  auto AddParticle = [&](const Chaos::FGeometryParticle *Particle, TArray<FLeaf> &Leaves)
  {
    const int32 First = Leaves.Num();
    CollectLeaves(*Particle, QueryFilter, Leaves, Out.Skipped);
    if (Leaves.Num() == First)
    {
      return;
    }
    TWeakObjectPtr<UPrimitiveComponent> Component;
    if (const FBodyInstance *Body = FPhysicsUserData_Chaos::Get<FBodyInstance>(Particle->UserData()))
    {
      Component = Body->OwnerComponent;
    }
    for (int32 Index = First; Index < Leaves.Num(); ++Index)
    {
      Leaves[Index].Component = Component;
    }
  };

  // Static shapes only change with streaming or spawned props, so they are
  // enumerated every StaticCheckInterval calls; movable ones every call.
  const bool bCheckStatic = !bHasStatic ||
      ++TicksSinceStaticCheck >= FMath::Max(1, CVarLidarStaticCheckInterval.GetValueOnGameThread());
  if (bCheckStatic)
  {
    TicksSinceStaticCheck = 0;
  }

  auto Lock = FPhysicsObjectExternalInterface::LockRead(PhysScene);
  double T0 = FPlatformTime::Seconds();
  FCollectParticles Visitor;
  const Chaos::FAABB3 Everything(Chaos::FVec3(-1.0e9), Chaos::FVec3(1.0e9));
  using FCollection = Chaos::ISpatialAccelerationCollection<Chaos::FAccelerationStructureHandle, Chaos::FReal, 3>;
  auto *Acceleration = PhysScene->GetSpacialAcceleration();
  FCollection *Collection = Acceleration->As<FCollection>();
  bool bStaticEnumerated = false;
  if (Collection != nullptr && !bCheckStatic)
  {
    // Static bodies live in the Default (and DefaultQueryOnly) substructures
    // of each bucket when p.Chaos.AccelerationStructureSplitStaticDynamic is on.
    for (const Chaos::FSpatialAccelerationIdx Idx : Collection->GetAllSpatialIndices())
    {
      const auto Inner = static_cast<Chaos::ESpatialAccelerationCollectionBucketInnerIndex>(Idx.InnerIdx);
      if (Inner == Chaos::ESpatialAccelerationCollectionBucketInnerIndex::Dynamic ||
          Inner == Chaos::ESpatialAccelerationCollectionBucketInnerIndex::DynamicQueryOnly)
      {
        if (const auto *Sub = Collection->GetSubstructure(Idx))
        {
          Sub->Overlap(Everything, Visitor);
        }
      }
    }
  }
  else
  {
    Acceleration->Overlap(Everything, Visitor);
    bStaticEnumerated = true;
  }
  Out.EnumerateMs = (FPlatformTime::Seconds() - T0) * 1000.0;

  T0 = FPlatformTime::Seconds();
  TArray<const Chaos::FGeometryParticle *> StaticParticles;
  uint64 Signature = 0;
  for (const Chaos::FGeometryParticle *Particle : Visitor.Particles)
  {
    if (Particle->ObjectState() == Chaos::EObjectStateType::Static)
    {
      if (!bStaticEnumerated)
      {
        continue;  // a static body outside the static substructures; picked up at the next check
      }
      StaticParticles.Add(Particle);
      // Order-independent: the tree may visit the same set in another order.
      Signature += (uint64(Particle->UniqueIdx().Idx) + 1) * 0x9E3779B97F4A7C15ull ^ uint64(Particle->ShapesArray().Num());
    }
    else
    {
      AddParticle(Particle, Out.Dynamic);
    }
  }
  Out.NumStaticParticles = StaticParticles.Num();
  if (bStaticEnumerated && (!bHasStatic || Signature != StaticSignature))
  {
    for (const Chaos::FGeometryParticle *Particle : StaticParticles)
    {
      AddParticle(Particle, Out.Static);
    }
    Out.bStaticChanged = true;
    StaticSignature = Signature;
    bHasStatic = true;
  }
  Out.CollectMs = (FPlatformTime::Seconds() - T0) * 1000.0;
}

} // namespace CarlaLidarQueryGeometry
