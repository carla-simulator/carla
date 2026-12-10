// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "Carla/Sensor/CarlaEmbreeScene.h"
#include "Carla.h"
#include "Carla/Sensor/LidarQueryGeometry.h"

#include <util/ue-header-guard-begin.h>
#include "Engine/World.h"
#include "Engine/HitResult.h"
#include "Components/PrimitiveComponent.h"
#include "GameFramework/Actor.h"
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

bool FCarlaEmbreeScene::IsSupported()
{
  return USE_EMBREE != 0;
}

#if USE_EMBREE

static TAutoConsoleVariable<int32> CVarEmbreePackets(
    TEXT("carla.Lidar.Embree.Packets"), 1,
    TEXT("Trace LiDAR rays in Embree packets of 8 (1) or one at a time (0)."));

namespace
{
  using CarlaLidarQueryGeometry::Triangulate;
  using CarlaLidarQueryGeometry::CullsBackFaces;

  void SetInstanceTransform(RTCGeometry Geometry, const FTransform &Transform)
  {
    // UE transforms row vectors (p' = p * M); Embree's column-major 3x4 takes
    // the basis vectors and the translation as its columns, which are M's rows.
    const FMatrix M = Transform.ToMatrixWithScale();
    const float Xfm[12] = {
        float(M.M[0][0]), float(M.M[0][1]), float(M.M[0][2]),
        float(M.M[1][0]), float(M.M[1][1]), float(M.M[1][2]),
        float(M.M[2][0]), float(M.M[2][1]), float(M.M[2][2]),
        float(M.M[3][0]), float(M.M[3][1]), float(M.M[3][2])};
    rtcSetGeometryTransform(Geometry, 0, RTC_FORMAT_FLOAT3X4_COLUMN_MAJOR, Xfm);
  }

  /// Chaos skips the back faces of a single-sided triangle mesh
  /// (FTriangleMeshRaycastVisitor: dot(Dir, (B - A) x (C - A)) > 0). Embree's
  /// Ng is the same (B - A) x (C - A), and in a filter function both the ray
  /// and Ng are in the instanced geometry's frame, as Chaos tests them.
  void CullBackFaces(const RTCFilterFunctionNArguments *Args)
  {
    for (unsigned int I = 0; I < Args->N; ++I)
    {
      if (Args->valid[I] == 0)
      {
        continue;
      }
      const float Dot =
          RTCRayN_dir_x(Args->ray, Args->N, I) * RTCHitN_Ng_x(Args->hit, Args->N, I) +
          RTCRayN_dir_y(Args->ray, Args->N, I) * RTCHitN_Ng_y(Args->hit, Args->N, I) +
          RTCRayN_dir_z(Args->ray, Args->N, I) * RTCHitN_Ng_z(Args->hit, Args->N, I);
      if (Dot > 0.0f)
      {
        Args->valid[I] = 0;
      }
    }
  }

  void OnEmbreeError(void *, RTCError Code, const char *Message)
  {
    UE_LOG(LogCarla, Error, TEXT("Embree error %d: %hs"), int32(Code), Message != nullptr ? Message : "");
  }
} // namespace

FCarlaEmbreeScene::FCarlaEmbreeScene()
{
  Device = rtcNewDevice(nullptr);
  if (Device == nullptr)
  {
    UE_LOG(LogCarla, Error, TEXT("FCarlaEmbreeScene: rtcNewDevice failed (%d)"), int32(rtcGetDeviceError(nullptr)));
    return;
  }
  rtcSetDeviceErrorFunction(Device, &OnEmbreeError, nullptr);
  bNativePackets = rtcGetDeviceProperty(Device, RTC_DEVICE_PROPERTY_NATIVE_RAY8_SUPPORTED) != 0;
  UE_LOG(LogCarla, Log, TEXT("FCarlaEmbreeScene: native 8-wide ray packets %s"),
      bNativePackets ? TEXT("supported") : TEXT("not supported"));
}

FCarlaEmbreeScene::~FCarlaEmbreeScene()
{
  ReleaseScene(DynamicTop);
  ReleaseScene(StaticTop);
  ClearBlasCache();
  if (Device != nullptr)
  {
    rtcReleaseDevice(Device);
    Device = nullptr;
  }
}

void FCarlaEmbreeScene::ReleaseScene(RTCScene &Scene)
{
  if (Scene != nullptr)
  {
    rtcReleaseScene(Scene);
    Scene = nullptr;
  }
}

void FCarlaEmbreeScene::ClearBlasCache()
{
  for (auto &Pair : BlasCache)
  {
    ReleaseScene(Pair.Value.Scene);
  }
  BlasCache.Empty();
  Stats.Blas = 0;
  Stats.Triangles = 0;
}

RTCScene FCarlaEmbreeScene::GetOrBuildBlas(const Chaos::FImplicitObject &Concrete)
{
  if (const FBlas *Found = BlasCache.Find(&Concrete))
  {
    return Found->Scene;
  }
  FBlas &Blas = BlasCache.Add(&Concrete);
  Blas.Keep = TRefCountPtr<const Chaos::FImplicitObject>(&Concrete);

  TArray<FVector3f> Vertices;
  TArray<uint32> Indices;
  if (!Triangulate(Concrete, Vertices, Indices))
  {
    return nullptr;
  }

  RTCGeometry Geometry = rtcNewGeometry(Device, RTC_GEOMETRY_TYPE_TRIANGLE);
  void *VB = rtcSetNewGeometryBuffer(Geometry, RTC_BUFFER_TYPE_VERTEX, 0, RTC_FORMAT_FLOAT3,
                                     sizeof(FVector3f), Vertices.Num());
  FMemory::Memcpy(VB, Vertices.GetData(), Vertices.Num() * sizeof(FVector3f));
  void *IB = rtcSetNewGeometryBuffer(Geometry, RTC_BUFFER_TYPE_INDEX, 0, RTC_FORMAT_UINT3,
                                     3 * sizeof(uint32), Indices.Num() / 3);
  FMemory::Memcpy(IB, Indices.GetData(), Indices.Num() * sizeof(uint32));
  if (CullsBackFaces(Concrete))
  {
    rtcSetGeometryIntersectFilterFunction(Geometry, &CullBackFaces);
  }
  rtcCommitGeometry(Geometry);

  Blas.Scene = rtcNewScene(Device);
  rtcAttachGeometry(Blas.Scene, Geometry);
  rtcReleaseGeometry(Geometry);
  rtcCommitScene(Blas.Scene);

  ++Stats.Blas;
  Stats.Triangles += Indices.Num() / 3;
  return Blas.Scene;
}

void FCarlaEmbreeScene::Update(UWorld &World)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(FCarlaEmbreeScene::Update);
  if (Device == nullptr)
  {
    return;
  }
  const double StartTime = FPlatformTime::Seconds();

  if (StaticTop == nullptr)
  {
    Collector.InvalidateStatic();
  }
  CarlaLidarQueryGeometry::FCollectResult Collected;
  Collector.Collect(World, Collected);

  auto SetInfo = [](FInstance &Info, const CarlaLidarQueryGeometry::FLeaf &Leaf)
  {
    Info.Component = Leaf.Component;
    Info.Actor = Leaf.Component.IsValid() ? Leaf.Component->GetOwner() : nullptr;
    Info.Rotation = FQuat4f(Leaf.LocalToWorld.GetRotation());
    const FVector3f Scale(Leaf.LocalToWorld.GetScale3D());
    Info.InvScale = FVector3f(
        FMath::IsNearlyZero(Scale.X) ? 0.0f : 1.0f / Scale.X,
        FMath::IsNearlyZero(Scale.Y) ? 0.0f : 1.0f / Scale.Y,
        FMath::IsNearlyZero(Scale.Z) ? 0.0f : 1.0f / Scale.Z);
  };

  auto AddInstances = [this, &SetInfo](RTCScene Top, const TArray<CarlaLidarQueryGeometry::FLeaf> &Leaves, TArray<FInstance> &OutInstances)
  {
    OutInstances.Reset();
    for (const CarlaLidarQueryGeometry::FLeaf &Leaf : Leaves)
    {
      RTCScene Blas = GetOrBuildBlas(*Leaf.Concrete);
      if (Blas == nullptr)
      {
        ++Stats.SkippedShapes;
        continue;
      }
      RTCGeometry Instance = rtcNewGeometry(Device, RTC_GEOMETRY_TYPE_INSTANCE);
      rtcSetGeometryInstancedScene(Instance, Blas);
      SetInstanceTransform(Instance, Leaf.LocalToWorld);
      rtcCommitGeometry(Instance);
      const uint32 Id = rtcAttachGeometry(Top, Instance);
      rtcReleaseGeometry(Instance);
      if (int32(Id) >= OutInstances.Num())
      {
        OutInstances.SetNum(Id + 1);
      }
      SetInfo(OutInstances[Id], Leaf);
    }
  };

  if (Collected.bStaticChanged)
  {
    const double StaticStart = FPlatformTime::Seconds();
    ReleaseScene(DynamicTop);
    ReleaseScene(StaticTop);
    ClearBlasCache();
    DynamicBlas.Reset();
    Stats.SkippedShapes = Collected.Skipped;
    StaticTop = rtcNewScene(Device);
    rtcSetSceneBuildQuality(StaticTop, RTC_BUILD_QUALITY_HIGH);
    AddInstances(StaticTop, Collected.Static, StaticInstances);
    rtcCommitScene(StaticTop);
    Stats.LastStaticBuildMs = (FPlatformTime::Seconds() - StaticStart) * 1000.0;
    UE_LOG(LogCarla, Log,
        TEXT("FCarlaEmbreeScene: static scene rebuilt in %.1f ms: %d instances, %d BVHs, %lld triangles, %d shapes skipped"),
        Stats.LastStaticBuildMs, StaticInstances.Num(), Stats.Blas, Stats.Triangles, Stats.SkippedShapes);
  }
  if (StaticTop == nullptr)
  {
    return;
  }

  const double DynamicStart = FPlatformTime::Seconds();
  // Same instanced BVHs in the same order as last tick (the usual case: the
  // same vehicles and walkers, moved): update the transforms in place.
  TArray<RTCScene> NewDynamicBlas;
  NewDynamicBlas.Reserve(Collected.Dynamic.Num());
  for (const CarlaLidarQueryGeometry::FLeaf &Leaf : Collected.Dynamic)
  {
    NewDynamicBlas.Add(GetOrBuildBlas(*Leaf.Concrete));
  }
  if (DynamicTop != nullptr && NewDynamicBlas == DynamicBlas)
  {
    uint32 Id = 0;
    for (int32 Index = 0; Index < Collected.Dynamic.Num(); ++Index)
    {
      if (NewDynamicBlas[Index] == nullptr)
      {
        continue;
      }
      const CarlaLidarQueryGeometry::FLeaf &Leaf = Collected.Dynamic[Index];
      RTCGeometry Instance = rtcGetGeometry(DynamicTop, Id);
      SetInstanceTransform(Instance, Leaf.LocalToWorld);
      rtcCommitGeometry(Instance);
      SetInfo(DynamicInstances[Id], Leaf);
      ++Id;
    }
    rtcCommitScene(DynamicTop);
    ++Stats.DynamicRefits;
  }
  else
  {
    ReleaseScene(DynamicTop);
    DynamicTop = rtcNewScene(Device);
    rtcSetSceneBuildQuality(DynamicTop, RTC_BUILD_QUALITY_LOW);
    rtcSetSceneFlags(DynamicTop, RTC_SCENE_FLAG_DYNAMIC);
    AddInstances(DynamicTop, Collected.Dynamic, DynamicInstances);
    rtcCommitScene(DynamicTop);
    DynamicBlas = MoveTemp(NewDynamicBlas);
    ++Stats.DynamicRebuilds;
  }

  Stats.StaticInstances = StaticInstances.Num();
  Stats.DynamicInstances = DynamicInstances.Num();
  Stats.LastUpdateMs = (FPlatformTime::Seconds() - StartTime) * 1000.0;

  static int32 UpdateCount = 0;
  if (++UpdateCount % 200 == 0)
  {
    UE_LOG(LogCarla, Log,
        TEXT("FCarlaEmbreeScene: update %.2f ms (enumerate %.2f, collect %.2f, dynamic %.2f), %d dynamic instances, refits %lld rebuilds %lld"),
        Stats.LastUpdateMs, Collected.EnumerateMs, Collected.CollectMs, (FPlatformTime::Seconds() - DynamicStart) * 1000.0,
        DynamicInstances.Num(), Stats.DynamicRefits, Stats.DynamicRebuilds);
  }
}

bool FCarlaEmbreeScene::FillHit(const FVector &Start, const FVector &End, const FVector &Dir, float Distance,
                                bool bDynamic, uint32 InstId, const FVector3f &LocalNormal, FHitResult &OutHit) const
{
  const TArray<FInstance> &Instances = bDynamic ? DynamicInstances : StaticInstances;
  if (!Instances.IsValidIndex(int32(InstId)))
  {
    return false;
  }
  const FInstance &Instance = Instances[InstId];

  // Ng is in the instanced geometry's frame: apply the inverse transpose of
  // the instance transform (rotation times inverse scale).
  FVector Normal = FVector(Instance.Rotation.RotateVector(LocalNormal * Instance.InvScale)).GetSafeNormal();
  if (FVector::DotProduct(Normal, Dir) > 0.0)
  {
    Normal = -Normal;
  }

  const double Length = (End - Start).Size();
  OutHit = FHitResult(Start, End);
  OutHit.bBlockingHit = true;
  OutHit.Time = float(Distance / Length);
  OutHit.Distance = Distance;
  OutHit.Location = OutHit.ImpactPoint = Start + Dir * double(Distance);
  OutHit.Normal = OutHit.ImpactNormal = Normal;
  OutHit.Component = Instance.Component;
  OutHit.HitObjectHandle = FActorInstanceHandle(Instance.Actor.Get());
  return true;
}

bool FCarlaEmbreeScene::Raycast(const FVector &Start, const FVector &End, FHitResult &OutHit) const
{
  if (StaticTop == nullptr || DynamicTop == nullptr)
  {
    return false;
  }
  const FVector Delta = End - Start;
  const double Length = Delta.Size();
  if (Length <= UE_SMALL_NUMBER)
  {
    return false;
  }
  const FVector Dir = Delta / Length;

  auto Trace = [&](RTCScene Scene, float TFar, RTCRayHit &RayHit)
  {
    RayHit.ray.org_x = float(Start.X);
    RayHit.ray.org_y = float(Start.Y);
    RayHit.ray.org_z = float(Start.Z);
    RayHit.ray.dir_x = float(Dir.X);
    RayHit.ray.dir_y = float(Dir.Y);
    RayHit.ray.dir_z = float(Dir.Z);
    RayHit.ray.tnear = 0.0f;
    RayHit.ray.tfar = TFar;
    RayHit.ray.mask = 0xFFFFFFFFu;
    RayHit.ray.flags = 0;
    RayHit.ray.time = 0.0f;
    RayHit.hit.geomID = RTC_INVALID_GEOMETRY_ID;
    RayHit.hit.instID[0] = RTC_INVALID_GEOMETRY_ID;
    rtcIntersect1(Scene, &RayHit);
    return RayHit.hit.geomID != RTC_INVALID_GEOMETRY_ID;
  };

  RTCRayHit StaticHit, DynamicHit;
  const bool bStaticHit = Trace(StaticTop, float(Length), StaticHit);
  const bool bDynamicHit = Trace(DynamicTop, bStaticHit ? StaticHit.ray.tfar : float(Length), DynamicHit);
  if (!bStaticHit && !bDynamicHit)
  {
    return false;
  }
  const RTCRayHit &Hit = bDynamicHit ? DynamicHit : StaticHit;
  return FillHit(Start, End, Dir, Hit.ray.tfar, bDynamicHit, Hit.hit.instID[0],
                 FVector3f(Hit.hit.Ng_x, Hit.hit.Ng_y, Hit.hit.Ng_z), OutHit);
}

uint32 FCarlaEmbreeScene::RaycastPacket(const FVector &Start, const FVector *Ends, const bool *Valid, uint32 Count, FHitResult *OutHits) const
{
  check(Count <= PacketSize);
  uint32 HitMask = 0u;
  if (!bNativePackets || CVarEmbreePackets.GetValueOnAnyThread() == 0)
  {
    for (uint32 I = 0u; I < Count; ++I)
    {
      if (Valid[I] && Raycast(Start, Ends[I], OutHits[I]))
      {
        HitMask |= 1u << I;
      }
    }
    return HitMask;
  }
  if (StaticTop == nullptr || DynamicTop == nullptr)
  {
    return 0u;
  }

  alignas(32) int32 ValidMask[PacketSize];
  alignas(32) RTCRayHit8 Packet;
  FVector Dirs[PacketSize];
  float Lengths[PacketSize];
  for (uint32 I = 0u; I < PacketSize; ++I)
  {
    const bool bValid = I < Count && Valid[I];
    FVector Dir = FVector::ForwardVector;
    float Length = 0.0f;
    if (bValid)
    {
      const FVector Delta = Ends[I] - Start;
      Length = float(Delta.Size());
      Dir = Length > UE_SMALL_NUMBER ? Delta / Length : FVector::ForwardVector;
    }
    ValidMask[I] = (bValid && Length > UE_SMALL_NUMBER) ? -1 : 0;
    Dirs[I] = Dir;
    Lengths[I] = Length;
    Packet.ray.org_x[I] = float(Start.X);
    Packet.ray.org_y[I] = float(Start.Y);
    Packet.ray.org_z[I] = float(Start.Z);
    Packet.ray.dir_x[I] = float(Dir.X);
    Packet.ray.dir_y[I] = float(Dir.Y);
    Packet.ray.dir_z[I] = float(Dir.Z);
    Packet.ray.tnear[I] = 0.0f;
    Packet.ray.tfar[I] = Length;
    Packet.ray.mask[I] = 0xFFFFFFFFu;
    Packet.ray.flags[I] = 0u;
    Packet.ray.time[I] = 0.0f;
    Packet.ray.id[I] = I;
    Packet.hit.geomID[I] = RTC_INVALID_GEOMETRY_ID;
    Packet.hit.instID[0][I] = RTC_INVALID_GEOMETRY_ID;
  }

  RTCIntersectArguments Args;
  rtcInitIntersectArguments(&Args);
  Args.flags = RTC_RAY_QUERY_FLAG_COHERENT;

  // Static scene first; the dynamic one is then traced only up to the static
  // hits (tfar keeps the static distance), as Raycast does.
  rtcIntersect8(ValidMask, StaticTop, &Packet, &Args);
  uint32 StaticInst[PacketSize];
  FVector3f StaticNg[PacketSize];
  bool bStaticHit[PacketSize];
  for (uint32 I = 0u; I < PacketSize; ++I)
  {
    bStaticHit[I] = ValidMask[I] != 0 && Packet.hit.geomID[I] != RTC_INVALID_GEOMETRY_ID;
    StaticInst[I] = Packet.hit.instID[0][I];
    StaticNg[I] = FVector3f(Packet.hit.Ng_x[I], Packet.hit.Ng_y[I], Packet.hit.Ng_z[I]);
    Packet.hit.geomID[I] = RTC_INVALID_GEOMETRY_ID;
    Packet.hit.instID[0][I] = RTC_INVALID_GEOMETRY_ID;
  }
  rtcIntersect8(ValidMask, DynamicTop, &Packet, &Args);

  for (uint32 I = 0u; I < Count; ++I)
  {
    if (ValidMask[I] == 0)
    {
      continue;
    }
    const bool bDynamicHit = Packet.hit.geomID[I] != RTC_INVALID_GEOMETRY_ID;
    if (!bDynamicHit && !bStaticHit[I])
    {
      continue;
    }
    const bool bFilled = bDynamicHit
        ? FillHit(Start, Ends[I], Dirs[I], Packet.ray.tfar[I], true, Packet.hit.instID[0][I],
                  FVector3f(Packet.hit.Ng_x[I], Packet.hit.Ng_y[I], Packet.hit.Ng_z[I]), OutHits[I])
        : FillHit(Start, Ends[I], Dirs[I], Packet.ray.tfar[I], false, StaticInst[I], StaticNg[I], OutHits[I]);
    if (bFilled)
    {
      HitMask |= 1u << I;
    }
  }
  return HitMask;
}

#else // USE_EMBREE

FCarlaEmbreeScene::FCarlaEmbreeScene() {}
FCarlaEmbreeScene::~FCarlaEmbreeScene() {}
void FCarlaEmbreeScene::Update(UWorld &) {}
bool FCarlaEmbreeScene::Raycast(const FVector &, const FVector &, FHitResult &) const { return false; }
uint32 FCarlaEmbreeScene::RaycastPacket(const FVector &, const FVector *, const bool *, uint32, FHitResult *) const { return 0u; }

#endif // USE_EMBREE
