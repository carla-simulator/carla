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

#ifndef USE_EMBREE
#define USE_EMBREE 0
#endif

#if USE_EMBREE
#include <embree4/rtcore.h>
#endif

#include "Carla/Sensor/LidarQueryGeometry.h"

class UWorld;
class UPrimitiveComponent;
class AActor;
struct FHitResult;

namespace Chaos { class FImplicitObject; }

/// Embree copy of the LiDAR query geometry; Update() on the game thread, then Raycast() from any thread.
class CARLA_API FCarlaEmbreeScene
{
public:

  FCarlaEmbreeScene();
  ~FCarlaEmbreeScene();

  FCarlaEmbreeScene(const FCarlaEmbreeScene &) = delete;
  FCarlaEmbreeScene &operator=(const FCarlaEmbreeScene &) = delete;

  static bool IsSupported();

  /// Re-reads the movable shapes, and the static ones if their set changed.
  void Update(UWorld &World);

  /// Closest hit between Start and End (cm), filling the FHitResult fields the LiDARs read.
  bool Raycast(const FVector &Start, const FVector &End, FHitResult &OutHit) const;

  /// Rays traced together by RaycastPacket.
  static constexpr uint32 PacketSize = 8u;

  /// Whether RaycastPacket traces natively in packets (else it loops).
  bool SupportsPackets() const { return bNativePackets; }

  /// Raycast for up to PacketSize rays from Start, skipping !Valid[i]; returns a bit per hit.
  uint32 RaycastPacket(const FVector &Start, const FVector *Ends, const bool *Valid, uint32 Count, FHitResult *OutHits) const;

  struct FStats
  {
    int32 StaticInstances = 0;
    int32 DynamicInstances = 0;
    int32 Blas = 0;
    int64 Triangles = 0;
    int32 SkippedShapes = 0;
    double LastUpdateMs = 0.0;
    double LastStaticBuildMs = 0.0;
    /// Updates that only moved the existing dynamic instances.
    int64 DynamicRefits = 0;
    int64 DynamicRebuilds = 0;
  };
  const FStats &GetStats() const { return Stats; }

private:

#if USE_EMBREE
  struct FInstance
  {
    TWeakObjectPtr<UPrimitiveComponent> Component;
    TWeakObjectPtr<AActor> Actor;
    FQuat4f Rotation;
    FVector3f InvScale;
  };

  struct FBlas
  {
    RTCScene Scene = nullptr;
    // Keeps the geometry alive while it is a key of BlasCache.
    TRefCountPtr<const Chaos::FImplicitObject> Keep;
  };

  RTCScene GetOrBuildBlas(const Chaos::FImplicitObject &Concrete);
  bool FillHit(const FVector &Start, const FVector &End, const FVector &Dir, float Distance,
               bool bDynamic, uint32 InstId, const FVector3f &LocalNormal, FHitResult &OutHit) const;
  void ReleaseScene(RTCScene &Scene);
  void ClearBlasCache();

  RTCDevice Device = nullptr;
  TMap<const Chaos::FImplicitObject *, FBlas> BlasCache;

  RTCScene StaticTop = nullptr;
  TArray<FInstance> StaticInstances;

  RTCScene DynamicTop = nullptr;
  TArray<FInstance> DynamicInstances;
  /// BVH of each dynamic instance; an unchanged list only moves the instances.
  TArray<RTCScene> DynamicBlas;

  CarlaLidarQueryGeometry::FCollector Collector;
#endif

  bool bNativePackets = false;

  FStats Stats;
};
