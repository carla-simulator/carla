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

/// The physics shapes a LiDAR trace can hit, for ray backends that keep their own copy.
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

  /// Collects the shapes the LiDAR trace would test, on the game thread; static ones only when they change.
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

  /// Triangles of a leaf geometry in its local frame (capsules and spheres tessellated).
  CARLA_API bool Triangulate(const Chaos::FImplicitObject &Concrete, TArray<FVector3f> &V, TArray<uint32> &I);

  /// Whether Chaos ignores back-face hits on this geometry (single-sided triangle meshes).
  CARLA_API bool CullsBackFaces(const Chaos::FImplicitObject &Concrete);
}
