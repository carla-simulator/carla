// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/gnss/Constellation.h"
#include "carla/gnss/Ephemerides.h"
#include "carla/gnss/Geodesy.h"
#include "carla/sensor/data/GnssData.h"

#include <cstdint>
#include <functional>
#include <string>
#include <unordered_map>
#include <vector>

namespace carla {
namespace gnss {

  /// Error magnitudes of the simulated pseudoranges.
  struct ErrorBudget {
    /// Code noise [m] at zenith. Its variance grows towards the horizon as
    /// RTKLIB's measurement model has it: n^2 / 2 * (1 + 1 / sin(el)).
    double pseudorange_noise = 0.5;
    /// Broadcast orbit and clock error [m].
    double sisre = 0.5;
    /// Fraction of the Klobuchar delay left uncorrected.
    double iono_residual = 0.3;
    /// Zenith tropospheric error left after the Saastamoinen model [m].
    double tropo_residual = 0.05;

    /// Code noise standard deviation [m] at @a elevation_deg.
    double Noise(double elevation_deg) const;
  };

  struct ReceiverSettings {
    /// Degrees, clamped to [0, 90] by the receiver.
    double elevation_mask_deg = 5.0;
    /// Correlation time [s] of the slowly drifting errors (orbit and clock,
    /// ionosphere and troposphere residuals), first-order Gauss-Markov.
    double correlation_time = 600.0;
    /// Code noise scale of an attenuated (vegetation, pole) signal.
    double attenuation_noise_scale = 3.0;
    ErrorBudget errors;
  };

  /// A satellite above the elevation mask seen from the antenna.
  struct SkySatellite {
    std::string id;
    /// RTKLIB satellite number.
    int number = 0;
    /// ECEF [m] at the reception time.
    Vec3 position;
    /// Degrees.
    double azimuth = 0.0;
    double elevation = 0.0;
    /// Unit vector to the satellite, east/north/up.
    Vec3 enu;
  };

  /// How one satellite's signal reaches the antenna, from the scene.
  struct SignalPath {
    sensor::data::GnssSignalStatus status = sensor::data::GnssSignalStatus::LineOfSight;
    /// Extra path length of a reflected signal [m].
    double excess_path = 0.0;
  };

  /// A single-frequency GNSS receiver at the measurement level. Satellite
  /// positions and clocks, the broadcast ionosphere (Klobuchar), the
  /// troposphere (Saastamoinen) and the position solution (single point
  /// positioning with RAIM fault exclusion, pntpos()) are RTKLIB's. On top of
  /// the models it corrects, each pseudorange carries what it cannot: a
  /// receiver clock, orbit and clock errors, ionosphere and troposphere
  /// residuals (drifting, first-order Gauss-Markov), code noise and the extra
  /// path of a reflected signal.
  class Receiver {
  public:

    /// Standard normal samples.
    using NormalSampler = std::function<double()>;

    explicit Receiver(ReceiverSettings settings = {});

    const ReceiverSettings &GetSettings() const {
      return _settings;
    }

    /// The elevation mask is clamped to [0, 90] degrees.
    void SetSettings(const ReceiverSettings &settings);

    /// The satellites above the elevation mask seen from @a antenna at
    /// @a gpst (continuous GPS seconds), in id order.
    std::vector<SkySatellite> Sky(
        const Constellation &constellation,
        double gpst,
        const Geodetic &antenna);

    /// One measurement at @a gpst, @a dt seconds after the previous one, for
    /// an antenna truly at @a antenna. @a sky comes from Sky() at the same
    /// time; @a paths gives, per entry of @a sky, how its signal arrives.
    sensor::data::GnssData Measure(
        const Constellation &constellation,
        double gpst,
        double dt,
        const Geodetic &antenna,
        const std::vector<SkySatellite> &sky,
        const std::vector<SignalPath> &paths,
        const NormalSampler &normal);

    /// Forget the error states and the last fix.
    void Reset();

  private:

    struct SatelliteErrors {
      double sisre = 0.0;       // m
      double iono_scale = 0.0;  // fraction of the ionospheric delay
      bool touched = false;
    };

    double GaussMarkov(double value, double sigma, double dt, const NormalSampler &normal) const;

    void Propagate(double dt, const std::vector<SkySatellite> &sky, const NormalSampler &normal);

    ReceiverSettings _settings;

    Ephemerides _ephemerides;

    std::unordered_map<std::string, SatelliteErrors> _errors;

    bool _initialized = false;

    double _tropo_zenith = 0.0;  // m

    double _clock_bias = 0.0;    // m

    double _clock_drift = 0.0;   // m/s

    bool _has_fix = false;

    Vec3 _last_fix;
  };

} // namespace gnss
} // namespace carla
