// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <util/ue-header-guard-begin.h>
#include "CoreMinimal.h"
#include "UObject/WeakObjectPtrTemplates.h"
#include <util/ue-header-guard-end.h>

class UWorld;
class UPrimitiveComponent;

namespace Chaos { class FImplicitObject; }

/// The physics shapes a ray-cast LiDAR trace can hit, read from the
/// game-thread scene query structure, for ray tracers that keep their own
/// copy of that geometry (the CPU / GPU ray backends).
namespace CarlaLidarQueryGeometry
{
  /// One unscaled, uninstanced leaf geometry placed in the world.
  struct FLeaf
  {
    const Chaos::FImplicitObject *Concrete = nullptr;
    FTransform LocalToWorld;
    TWeakObjectPtr<UPrimitiveComponent> Component;
  };

  struct FCollectResult
  {
    /// Shapes of movable bodies, read every Collect().
    TArray<FLeaf> Dynamic;
    /// Shapes of static bodies; only filled when bStaticChanged.
    TArray<FLeaf> Static;
    bool bStaticChanged = false;
    int32 NumStaticParticles = 0;
    int32 Skipped = 0;
    double EnumerateMs = 0.0;
    double CollectMs = 0.0;
  };

  /// Collects the shapes a single-hit, complex trace on the LiDAR trace
  /// channel would test (the same filter Chaos applies).
  ///
  /// Movable bodies are enumerated every call from the dynamic substructures
  /// of the acceleration collection; static bodies only every
  /// carla.Lidar.StaticCheckInterval calls, and their shapes are
  /// returned only when the static set changed. Game thread.
  class CARLA_API FCollector
  {
  public:
    void Collect(UWorld &World, FCollectResult &Out);

    /// Makes the next Collect() return the static shapes again.
    void InvalidateStatic() { bHasStatic = false; }

  private:
    uint64 StaticSignature = 0;
    int32 TicksSinceStaticCheck = 0;
    bool bHasStatic = false;
  };

  /// Triangles of an unscaled, uninstanced leaf geometry in its local frame.
  /// Capsules and spheres are tessellated (chord error 0.9% of the radius).
  CARLA_API bool Triangulate(const Chaos::FImplicitObject &Concrete, TArray<FVector3f> &V, TArray<uint32> &I);

  /// Whether Chaos ignores hits on the back faces of this geometry
  /// (single-sided triangle meshes): a hit is a back face when
  /// dot(RayDir, (B - A) x (C - A)) > 0 in the geometry's frame.
  CARLA_API bool CullsBackFaces(const Chaos::FImplicitObject &Concrete);
}
