// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/Receiver.h"

#include "carla/gnss/detail/Rtklib.h"

#include <algorithm>
#include <cmath>
#include <limits>

namespace carla {
namespace gnss {

  namespace {

    namespace csd = carla::sensor::data;

    // Receiver clock (TCXO-like): initial offset and drift, their random
    // walks, and the 1 ms steps receivers take to keep the offset bounded.
    constexpr double kClockInitialBias = 1e3;     // m
    constexpr double kClockInitialDrift = 30.0;   // m/s
    constexpr double kClockBiasWalk = 0.1;        // m/sqrt(s)
    constexpr double kClockDriftWalk = 0.01;      // m/s/sqrt(s)
    constexpr double kClockStep = kSpeedOfLight * 1e-3;

    /// Relative humidity of RTKLIB's Saastamoinen model in pntpos().
    constexpr double kHumidity = 0.7;

    /// C/N0 [dB-Hz] written in the observations (no SNR mask is set).
    constexpr float kSignalStrength = 45.0f;

    void ToRadians(const Geodetic &geo, double pos[3]) {
      pos[0] = geo.latitude * kDeg;
      pos[1] = geo.longitude * kDeg;
      pos[2] = geo.height;
    }

    /// pntpos() options: single frequency, GPS + Galileo + QZSS + BeiDou,
    /// broadcast ionosphere, Saastamoinen troposphere, RAIM FDE, satellites
    /// from the precise tables of Ephemerides.
    prcopt_t SolverOptions(const ReceiverSettings &settings) {
      prcopt_t opt = prcopt_default;
      opt.mode = PMODE_SINGLE;
      opt.nf = 1;
      opt.navsys = SYS_GPS | SYS_GAL | SYS_QZS | SYS_CMP;
      opt.elmin = settings.elevation_mask_deg * D2R;
      opt.sateph = EPHOPT_PREC;
      opt.ionoopt = IONOOPT_BRDC;
      opt.tropopt = TROPOPT_SAAS;
      opt.posopt[4] = 1;  // RAIM FDE
      // Code error model: var = err[1]^2 + err[2]^2 / sin(el), times
      // eratio^2; the same as the noise the pseudoranges get.
      const double half = settings.errors.pseudorange_noise / std::sqrt(2.0);
      opt.eratio[0] = 1.0;
      opt.err[1] = half;
      opt.err[2] = half;
      opt.err[6] = 0.0;  // no C/N0 term
      return opt;
    }

    /// Masks below the horizon would hand pntpos() more observations than
    /// its stack arrays hold; above 90 degrees nothing is tracked.
    ReceiverSettings Sanitized(ReceiverSettings settings) {
      if (!std::isfinite(settings.elevation_mask_deg)) {
        settings.elevation_mask_deg = 5.0;
      }
      settings.elevation_mask_deg = std::clamp(settings.elevation_mask_deg, 0.0, 90.0);
      return settings;
    }

  } // namespace

  double ErrorBudget::Noise(double elevation_deg) const {
    const double s = std::sin(std::max(elevation_deg, 5.0) * kDeg);
    return std::sqrt(pseudorange_noise * pseudorange_noise * 0.5 * (1.0 + 1.0 / s));
  }

  Receiver::Receiver(ReceiverSettings settings)
    : _settings(Sanitized(settings)) {}

  void Receiver::SetSettings(const ReceiverSettings &settings) {
    _settings = Sanitized(settings);
  }

  void Receiver::Reset() {
    _errors.clear();
    _initialized = false;
    _has_fix = false;
  }

  double Receiver::GaussMarkov(
      double value, double sigma, double dt, const NormalSampler &normal) const {
    const double tau = _settings.correlation_time;
    if (!(tau > 0.0)) {
      return sigma * normal();  // white
    }
    const double phi = std::exp(-dt / tau);
    return phi * value + sigma * std::sqrt(std::max(0.0, 1.0 - phi * phi)) * normal();
  }

  void Receiver::Propagate(
      double dt, const std::vector<SkySatellite> &sky, const NormalSampler &normal) {
    const ErrorBudget &e = _settings.errors;
    if (!_initialized) {
      _tropo_zenith = e.tropo_residual * normal();
      _clock_bias = kClockInitialBias * normal();
      _clock_drift = kClockInitialDrift * normal();
      _initialized = true;
    } else if (dt > 0.0) {
      _tropo_zenith = GaussMarkov(_tropo_zenith, e.tropo_residual, dt, normal);
      _clock_bias += _clock_drift * dt + kClockBiasWalk * std::sqrt(dt) * normal();
      _clock_drift += kClockDriftWalk * std::sqrt(dt) * normal();
      while (_clock_bias > kClockStep) _clock_bias -= kClockStep;
      while (_clock_bias < -kClockStep) _clock_bias += kClockStep;
    }
    for (auto &entry : _errors) {
      entry.second.touched = false;
    }
    for (const auto &sat : sky) {
      auto found = _errors.find(sat.id);
      if (found == _errors.end()) {
        SatelliteErrors errors;
        errors.sisre = e.sisre * normal();
        errors.iono_scale = e.iono_residual * normal();
        errors.touched = true;
        _errors.emplace(sat.id, errors);
      } else {
        if (dt > 0.0) {
          found->second.sisre = GaussMarkov(found->second.sisre, e.sisre, dt, normal);
          found->second.iono_scale = GaussMarkov(found->second.iono_scale, e.iono_residual, dt, normal);
        }
        found->second.touched = true;
      }
    }
    // Satellites that set start afresh when they rise again.
    for (auto it = _errors.begin(); it != _errors.end();) {
      it = it->second.touched ? std::next(it) : _errors.erase(it);
    }
  }

  std::vector<SkySatellite> Receiver::Sky(
      const Constellation &constellation,
      double gpst,
      const Geodetic &antenna) {
    _ephemerides.Update(constellation, gpst, _settings.errors.sisre);
    double pos[3], rr[3];
    ToRadians(antenna, pos);
    pos2ecef(pos, rr);
    std::vector<SkySatellite> sky;
    for (const auto &state : _ephemerides.At(gpst)) {
      const double rs[3] = {state.position.x, state.position.y, state.position.z};
      double e[3], azel[2], enu[3];
      if (geodist(rs, rr, e) <= 0.0) {
        continue;
      }
      satazel(pos, e, azel);
      const double elevation = azel[1] / kDeg;
      if (elevation < _settings.elevation_mask_deg) {
        continue;
      }
      ecef2enu(pos, e, enu);
      SkySatellite sat;
      sat.id = state.id;
      sat.number = state.number;
      sat.position = state.position;
      sat.azimuth = azel[0] / kDeg;
      sat.elevation = elevation;
      sat.enu = Vec3{enu[0], enu[1], enu[2]}.Normalized();
      sky.push_back(std::move(sat));
    }
    return sky;
  }

  csd::GnssData Receiver::Measure(
      const Constellation &constellation,
      double gpst,
      double dt,
      const Geodetic &antenna,
      const std::vector<SkySatellite> &sky,
      const std::vector<SignalPath> &paths,
      const NormalSampler &normal) {
    _ephemerides.Update(constellation, gpst, _settings.errors.sisre);
    Propagate(dt, sky, normal);

    const ErrorBudget &e = _settings.errors;
    const nav_t &nav = *_ephemerides.GetImpl().nav;
    double pos[3], rr[3];
    ToRadians(antenna, pos);
    pos2ecef(pos, rr);
    // The receiver time-tags with its own clock.
    const gtime_t receiver_time = detail::ToGtime(gpst + _clock_bias / kSpeedOfLight);

    csd::GnssData data;
    data.satellites.reserve(sky.size());
    // Observations with the elevation they were received at.
    std::vector<std::pair<double, obsd_t>> received;
    for (size_t i = 0; i < sky.size(); ++i) {
      const SkySatellite &sat = sky[i];
      const SignalPath path = i < paths.size() ? paths[i] : SignalPath{};
      csd::GnssSatelliteObservation out;
      out.id = sat.id;
      out.azimuth = static_cast<float>(sat.azimuth);
      out.elevation = static_cast<float>(sat.elevation);
      out.status = path.status;
      data.satellites.push_back(out);
      if (path.status == csd::GnssSignalStatus::Blocked) {
        continue;
      }
      const SatelliteErrors &errors = _errors.at(sat.id);
      const uint8_t code = detail::TrackedCode(sat.number);
      const double frequency = sat2freq(sat.number, code, &nav);
      const double excess = path.status == csd::GnssSignalStatus::Reflected ? path.excess_path : 0.0;
      const double scale = path.status == csd::GnssSignalStatus::Attenuated
          ? _settings.attenuation_noise_scale : 1.0;

      // Flight time: the satellite where it was at transmission (RTKLIB's
      // geodist() adds the Earth rotation during the flight), the delays the
      // receiver models plus what it does not.
      double tau = 0.075, rs[6] = {}, dts[2] = {}, var = 0.0, azel[2] = {}, e_los[3];
      bool positioned = false;
      for (int iteration = 0; iteration < 3; ++iteration) {
        const gtime_t transmission = detail::ToGtime(gpst - tau);
        if (!peph2pos(transmission, sat.number, &nav, 1, rs, dts, &var)) {
          break;
        }
        positioned = true;
        const double range = geodist(rs, rr, e_los);
        satazel(pos, e_los, azel);
        const double iono = ionmodel(receiver_time, nav.ion_gps, pos, azel) *
            (FREQL1 / frequency) * (FREQL1 / frequency) * std::max(0.0, 1.0 + errors.iono_scale);
        const double tropo = tropmodel(receiver_time, pos, azel, kHumidity) +
            _tropo_zenith / std::max(std::sin(azel[1]), 0.05);
        tau = (range + iono + tropo + excess) / kSpeedOfLight;
      }
      if (!positioned) {
        data.satellites.back().status = csd::GnssSignalStatus::Blocked;
        continue;
      }
      const double pseudorange = kSpeedOfLight * tau + _clock_bias - kSpeedOfLight * dts[0] +
          errors.sisre + e.Noise(sat.elevation) * scale * normal();
      data.satellites.back().pseudorange = pseudorange;
      data.satellites.back().excess_path = static_cast<float>(excess);

      obsd_t obs{};
      obs.time = receiver_time;
      obs.sat = static_cast<uint8_t>(sat.number);
      obs.rcv = 1;
      obs.code[0] = code;
      obs.P[0] = pseudorange;
      obs.SNR[0] = kSignalStrength;
      received.emplace_back(sat.elevation, obs);
    }
    // pntpos() keeps per-observation arrays of MAXOBS entries on its stack:
    // hand it the highest satellites only.
    if (received.size() > static_cast<size_t>(MAXOBS)) {
      std::partial_sort(received.begin(), received.begin() + MAXOBS, received.end(),
          [](const auto &a, const auto &b) { return a.first > b.first; });
      received.resize(MAXOBS);
    }
    std::vector<obsd_t> observations;
    observations.reserve(received.size());
    for (const auto &entry : received) {
      observations.push_back(entry.second);
    }
    std::sort(observations.begin(), observations.end(),
        [](const obsd_t &a, const obsd_t &b) { return a.sat < b.sat; });

    const double nan = std::numeric_limits<double>::quiet_NaN();
    data.fix_status = csd::GnssFixStatus::NoFix;
    data.geo_location = geom::GeoLocation{nan, nan, nan};
    if (observations.empty()) {
      return data;
    }

    // RTKLIB's single point positioning.
    const prcopt_t opt = SolverOptions(_settings);
    sol_t sol{};
    if (_has_fix) {
      sol.rr[0] = _last_fix.x;
      sol.rr[1] = _last_fix.y;
      sol.rr[2] = _last_fix.z;
    }
    std::vector<ssat_t> ssat(MAXSAT);
    std::vector<double> azel(2 * observations.size());
    char message[256] = {};
    const int solved = pntpos(
        observations.data(), static_cast<int>(observations.size()), &nav, &opt,
        &sol, azel.data(), ssat.data(), message);

    std::vector<double> used_azel;
    for (auto &out : data.satellites) {
      for (const auto &sat : sky) {
        if (sat.id == out.id) {
          out.used = solved != 0 && ssat[sat.number - 1].vs != 0;
          if (out.used) {
            used_azel.push_back(ssat[sat.number - 1].azel[0]);
            used_azel.push_back(ssat[sat.number - 1].azel[1]);
          }
          break;
        }
      }
    }
    if (!solved || sol.stat == SOLQ_NONE) {
      return data;
    }

    _has_fix = true;
    _last_fix = {sol.rr[0], sol.rr[1], sol.rr[2]};
    double solved_pos[3];
    ecef2pos(sol.rr, solved_pos);
    data.fix_status = csd::GnssFixStatus::Fix;
    data.geo_location = geom::GeoLocation{
        solved_pos[0] / kDeg, solved_pos[1] / kDeg, solved_pos[2]};
    // ECEF covariance (xx, yy, zz, xy, yz, zx) to east/north/up.
    const double p[9] = {
        sol.qr[0], sol.qr[3], sol.qr[5],
        sol.qr[3], sol.qr[1], sol.qr[4],
        sol.qr[5], sol.qr[4], sol.qr[2]};
    double q[9];
    covenu(solved_pos, p, q);
    for (int k = 0; k < 9; ++k) {
      data.position_covariance[k] = q[k];
    }
    double dop[4] = {};
    dops(static_cast<int>(used_azel.size() / 2), used_azel.data(), opt.elmin, dop);
    data.pdop = static_cast<float>(dop[1]);
    data.hdop = static_cast<float>(dop[2]);
    data.vdop = static_cast<float>(dop[3]);
    return data;
  }

} // namespace gnss
} // namespace carla
