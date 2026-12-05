// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/client/Actor.h"
#include "carla/client/Waypoint.h"
#include "carla/road/RoadTypes.h"

namespace carla {
namespace client {

  class TrafficSign : public Actor {
  public:

    explicit TrafficSign(ActorInitializer init) : Actor(std::move(init)) {}

    /// Deprecated, use GetTriggerVolumes(): this is only the first box, in the
    /// sign's frame, read once when the sign was registered.
    const geom::BoundingBox &GetTriggerVolume() const {
      return ActorState::GetBoundingBox();
    }

    /// Every trigger box of the sign, in world space, read from the simulator.
    std::vector<geom::BoundingBox> GetTriggerVolumes() const;

    /// The check boxes of a stop or yield, on the lanes it watches for traffic, in world space.
    std::vector<geom::BoundingBox> GetCheckVolumes() const;

    carla::road::SignId GetSignId() const;

    std::vector<SharedPtr<Waypoint>> GetAffectedLaneWaypoints() const;

    std::vector<SharedPtr<Waypoint>> GetStopWaypoints() const;

  };

} // namespace client
} // namespace carla
