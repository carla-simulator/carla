// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/Memory.h"
#include "carla/geom/GeoLocation.h"
#include "carla/rpc/ActorId.h"
#include "carla/sensor/RawData.h"
#include "carla/sensor/data/GnssData.h"

#include <cstdint>
#include <cstring>

namespace carla {
namespace sensor {

  class SensorData;

namespace s11n {

  class GnssSerializer {
  public:

    static data::GnssData DeserializeRawData(const RawData &message) {
      return MsgPack::UnPack<data::GnssData>(message.begin(), message.size());
    }

    template <typename SensorT>
    static Buffer Serialize(
        const SensorT &,
        const data::GnssData &gnss_data
        ) {
      return MsgPack::Pack(gnss_data);
    }

    /// A fix with no satellite information (the noise model).
    template <typename SensorT>
    static Buffer Serialize(
        const SensorT &sensor,
        const geom::GeoLocation &geo_location
        ) {
      data::GnssData gnss_data;
      gnss_data.geo_location = geo_location;
      return Serialize(sensor, gnss_data);
    }

    static SharedPtr<SensorData> Deserialize(RawData &&data);
  };

} // namespace s11n
} // namespace sensor
} // namespace carla
