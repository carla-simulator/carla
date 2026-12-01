// Copyright (c) 2019 Intel Labs.
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/geom/GeoLocation.h"
#include "carla/sensor/SensorData.h"
#include "carla/sensor/data/GnssData.h"

#include <array>
#include <vector>

#include "carla/sensor/s11n/GnssSerializer.h"

namespace carla {
namespace sensor {
namespace data {

  /// A change of GNSS Measurement.
  class GnssMeasurement : public SensorData {

    using Super = SensorData;

  protected:

    using Serializer = s11n::GnssSerializer;

    friend Serializer;

    explicit GnssMeasurement(const RawData &&data)
      : Super(data){

      _data = Serializer::DeserializeRawData(data);
    }

  public:

    geom::GeoLocation GetGeoLocation() const {
      return _data.geo_location;
    }

    double GetLongitude() const {
      return _data.geo_location.longitude;
    }

    double GetLatitude() const {
      return _data.geo_location.latitude;
    }

    double GetAltitude() const {
      return _data.geo_location.altitude;
    }

    /// Whether the position is a fix. Without one (too few satellites, or a
    /// solution failing its checks) latitude, longitude and altitude are NaN.
    GnssFixStatus GetFixStatus() const {
      return _data.fix_status;
    }

    /// Position covariance [m^2] in east/north/up, row major.
    const std::array<double, 9> &GetPositionCovariance() const {
      return _data.position_covariance;
    }

    float GetHorizontalDilution() const {
      return _data.hdop;
    }

    float GetVerticalDilution() const {
      return _data.vdop;
    }

    float GetPositionDilution() const {
      return _data.pdop;
    }

    /// The satellites above the elevation mask; empty for the noise model.
    const std::vector<GnssSatelliteObservation> &GetSatellites() const {
      return _data.satellites;
    }

    const GnssData &GetData() const {
      return _data;
    }

  private:

    GnssData _data;

  };

} // namespace data
} // namespace sensor
} // namespace carla
