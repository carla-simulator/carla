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

/// A copy of the physics scene's query geometry in Embree, so ray-cast
/// sensors can trace it with Embree instead of Chaos scene queries.
///
/// It holds the shapes a single-hit, complex trace on the sensor trace channel
/// would test (the same filter Chaos applies), as instances of per-geometry
/// BVHs: static shapes in one top-level scene built when the static set
/// changes, and movable shapes in a second one rebuilt every Update().
///
/// Update() runs on the game thread; Raycast() may then run on any number of
/// threads until the next Update().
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

  /// Single closest hit between Start and End (cm). Fills ImpactPoint,
  /// ImpactNormal, Location, Normal, Distance, Component and the hit actor.
  bool Raycast(const FVector &Start, const FVector &End, FHitResult &OutHit) const;

  /// Rays traced together by RaycastPacket.
  static constexpr uint32 PacketSize = 8u;

  /// Whether RaycastPacket traces natively in packets (else it loops).
  bool SupportsPackets() const { return bNativePackets; }

  /// Closest hits of up to PacketSize rays sharing Start, as Raycast would
  /// find them one by one. Rays with Valid[i] false are skipped. Returns a
  /// bit per ray that hit, filling OutHits for those.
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
  /// The BVH of each dynamic instance, by geometry id: when a tick yields the
  /// same list the instances are only moved instead of recreated.
  TArray<RTCScene> DynamicBlas;

  CarlaLidarQueryGeometry::FCollector Collector;
#endif

  bool bNativePackets = false;

  FStats Stats;
};
