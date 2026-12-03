// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <util/ue-header-guard-begin.h>
#include "CoreMinimal.h"
#include <util/ue-header-guard-end.h>

class FActorRegistry;

class FCarlaActor;

class UCarlaEpisode;

namespace carla { class Buffer; namespace rpc { struct StaticActor; } }

/// Builds the whole world snapshot of an episode, the message every delta is made from.
class FWholeSnapshotBuilder
{
public:

  /// An actor that cannot move: active, of type Other, TrafficSign or
  /// TrafficLight, not attached to another actor, with a Static root that
  /// simulates no physics (a static.prop.mesh spawned without mass, a traffic
  /// sign or light). Static actors are left out of the per-tick episode state;
  /// clients get them through the "get_static_actors" call, again only when
  /// the episode state says they changed. A static traffic light still sends
  /// its state, elapsed time and frozen flag on every tick.
  static bool IsStaticActor(const FCarlaActor &View);

  /// An AI walker controller attached to the root of its walker with no
  /// offset: it is where the walker is, so it is left out of the episode
  /// state too, and clients take the walker's transform. Sets @a WalkerId.
  static bool FollowsItsWalker(const FCarlaActor &View, const FActorRegistry &Registry, uint32 &WalkerId);

  /// Sets the sign id, phase times and pole index of a traffic light, as the
  /// episode state would carry them.
  static void GetTrafficLightConstants(
      const FCarlaActor &View,
      const FActorRegistry &Registry,
      carla::rpc::StaticActor &Item);

  /// Call wherever a registry entry is added or freed, an actor may start or stop being static, or a static actor moves.
  static void MarkStaticActorsChanged()
  {
    FStaticActors::bChanged = true;
  }

  /// Writes into @a buffer the episode header, the static traffic lights' changing state and the other actors' records.
  carla::Buffer Build(
      carla::Buffer &&buffer,
      const UCarlaEpisode &Episode,
      float DeltaSeconds,
      bool MapChange,
      bool PendingLightUpdates);

private:

  /// Order-independent hash and count of the static actors and followers
  /// (ids, transforms, what a traffic light does not send on every tick, the
  /// walker of a follower), and the version sent in the episode state, which
  /// changes when they do; the cached ones below count as of the last rebuild.
  struct FStaticActors
  {
    uint64 Hash = 0u;
    int32 Count = -1;
    uint32 Version = 0u;
    /// Set by MarkStaticActorsChanged(); the next tick rebuilds the cache below.
    static bool bChanged;
    uint64 EpisodeId = 0u;
    /// Hash and count of the cached static actors that are not traffic lights.
    uint64 CachedHash = 0u;
    int32 CachedCount = 0;
    /// The static traffic lights, in registry order, each with the hash of its id and transform.
    TArray<TPair<const FCarlaActor *, uint64>> Lights;
    /// Every other registry entry, walked on every tick.
    TArray<const FCarlaActor *> Rest;
  };

  FStaticActors StaticActors;
};
