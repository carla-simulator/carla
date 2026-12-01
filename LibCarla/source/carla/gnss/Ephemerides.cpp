// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/Ephemerides.h"

#include "carla/gnss/Constellation.h"
#include "carla/gnss/detail/Rtklib.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <set>

namespace carla {
namespace gnss {

  namespace {

    /// Spacing and count of the table epochs: 13 epochs, 5 minutes apart,
    /// enough for RTKLIB's 10th-order interpolation around the current time.
    constexpr double kTableStep = 300.0;
    constexpr int kTableHalf = 6;

    /// A precise clock of exactly zero means "no clock" to RTKLIB.
    constexpr double kTinyClock = 1e-15;

    // RINEX accuracy fields to RTKLIB's indices, as RTKLIB's RINEX reader
    // (rinex.c, BSD 2-clause, T. Takasu) converts them.
    constexpr double kUraEph[] = {
        2.4, 3.4, 4.85, 6.85, 9.65, 13.65, 24.0, 48.0, 96.0, 192.0, 384.0, 768.0, 1536.0,
        3072.0, 6144.0, 0.0};

    int UraIndex(double value) {
      int i = 0;
      for (; i < 15; ++i) {
        if (kUraEph[i] >= value) {
          break;
        }
      }
      return i;
    }

    int SisaIndex(double value) {
      if (value < 0.0 || value > 6.0) return 255;
      if (value <= 0.49) return static_cast<int>(std::round(value / 0.01));
      if (value <= 0.98) return static_cast<int>(std::round((value - 0.5) / 0.02)) + 50;
      if (value <= 1.96) return static_cast<int>(std::round((value - 1.0) / 0.04)) + 75;
      return static_cast<int>(std::round((value - 2.0) / 0.16)) + 100;
    }

    gtime_t AdjustWeek(gtime_t t, gtime_t t0) {
      const double tt = timediff(t, t0);
      if (tt < -302400.0) return timeadd(t, 604800.0);
      if (tt > 302400.0) return timeadd(t, -604800.0);
      return t;
    }

    bool IsEnabled(int sat) {
      return (satsys(sat, nullptr) & (SYS_GPS | SYS_GAL | SYS_QZS | SYS_CMP)) != 0;
    }

    /// A satellite number no other satellite uses, for a direct satellite
    /// whose id is not a real one ("X01").
    int FreeNumber(const std::set<int> &used) {
      const int ranges[][3] = {
          {SYS_GPS, MINPRNGPS, MAXPRNGPS},
          {SYS_GAL, MINPRNGAL, MAXPRNGAL},
          {SYS_QZS, MINPRNQZS, MAXPRNQZS},
          {SYS_CMP, MINPRNCMP, MAXPRNCMP}};
      for (const auto &range : ranges) {
        for (int prn = range[1]; prn <= range[2]; ++prn) {
          const int sat = satno(range[0], prn);
          if (sat > 0 && used.count(sat) == 0u) {
            return sat;
          }
        }
      }
      return 0;
    }

  } // namespace

namespace detail {

  gtime_t ToGtime(double gpst) {
    const double week = std::floor(gpst / 604800.0);
    return gpst2time(static_cast<int>(week), gpst - week * 604800.0);
  }

  double FromGtime(gtime_t time) {
    int week = 0;
    const double tow = time2gpst(time, &week);
    return static_cast<double>(week) * 604800.0 + tow;
  }

  bool ToRtklib(const rpc::GnssEphemeris &record, eph_t &eph) {
    const int sat = satid2no(record.sat.c_str());
    if (sat <= 0 || !IsEnabled(sat)) {
      return false;
    }
    const int sys = satsys(sat, nullptr);
    eph = eph_t{};
    eph.sat = sat;
    // record.toc counts the calendar date of the record in the system's own
    // time scale, as epoch2time() of the RINEX epoch does.
    const gtime_t toc = ToGtime(record.toc);
    eph.toc = toc;
    eph.f0 = record.af0;
    eph.f1 = record.af1;
    eph.f2 = record.af2;
    eph.A = record.sqrt_a * record.sqrt_a;
    eph.e = record.ecc;
    eph.i0 = record.i0;
    eph.OMG0 = record.omega0;
    eph.omg = record.omega;
    eph.M0 = record.m0;
    eph.deln = record.delta_n;
    eph.OMGd = record.omega_dot;
    eph.idot = record.idot;
    eph.crc = record.crc;
    eph.crs = record.crs;
    eph.cuc = record.cuc;
    eph.cus = record.cus;
    eph.cic = record.cic;
    eph.cis = record.cis;
    eph.iode = static_cast<int>(record.iode);
    eph.toes = record.toe;
    eph.week = static_cast<int>(record.week);
    eph.svh = static_cast<int>(record.health);
    eph.tgd[0] = record.tgd;
    if (sys == SYS_GPS || sys == SYS_QZS) {
      eph.iodc = static_cast<int>(record.iodc);
      eph.toe = AdjustWeek(gpst2time(eph.week, record.toe), toc);
      eph.code = static_cast<int>(record.codes);
      eph.sva = UraIndex(record.accuracy);
    } else if (sys == SYS_GAL) {
      eph.toe = AdjustWeek(gpst2time(eph.week, record.toe), toc);
      eph.code = static_cast<int>(record.codes);
      eph.sva = SisaIndex(record.accuracy);
      eph.tgd[1] = record.tgd2;
    } else {  // BeiDou: BDT -> GPST
      eph.toc = bdt2gpst(toc);
      eph.iodc = static_cast<int>(record.iodc);
      eph.toe = AdjustWeek(bdt2gpst(bdt2time(eph.week, record.toe)), toc);
      eph.sva = UraIndex(record.accuracy);
      eph.tgd[1] = record.tgd2;
    }
    eph.ttr = eph.toc;
    return true;
  }

  uint8_t TrackedCode(int sat) {
    return satsys(sat, nullptr) == SYS_CMP ? CODE_L2I : CODE_L1C;
  }

} // namespace detail

  Ephemerides::Ephemerides()
    : _impl(std::make_unique<Impl>()) {}

  Ephemerides::~Ephemerides() = default;

  void Ephemerides::Update(const Constellation &constellation, double gpst, double orbit_clock_sigma) {
    Impl &d = *_impl;
    const double center = std::floor(gpst / kTableStep) * kTableStep;
    if (d.built && d.revision == constellation.GetRevision() && d.center == center) {
      return;
    }
    d.built = true;
    d.revision = constellation.GetRevision();
    d.center = center;
    d.ids.clear();
    d.satellites.clear();
    d.tables.assign(2 * kTableHalf + 1, peph_t{});
    for (int k = 0; k < static_cast<int>(d.tables.size()); ++k) {
      d.tables[k].time = detail::ToGtime(center + (k - kTableHalf) * kTableStep);
    }
    const float position_std = static_cast<float>(orbit_clock_sigma / std::sqrt(3.0));
    auto store = [&](int sat, int k, const double *position, double clock) {
      peph_t &table = d.tables[k];
      for (int i = 0; i < 3; ++i) {
        table.pos[sat - 1][i] = position[i];
        table.std[sat - 1][i] = position_std;
      }
      table.pos[sat - 1][3] = clock != 0.0 ? clock : kTinyClock;
      table.std[sat - 1][3] = 1e-11f;
    };

    // Broadcast records, decoded as RTKLIB's RINEX reader does.
    std::vector<eph_t> records;
    std::set<int> broadcast;
    for (const auto &record : constellation.GetNavigationData().ephemerides) {
      eph_t eph;
      if (detail::ToRtklib(record, eph)) {
        records.push_back(eph);
        broadcast.insert(eph.sat);
      }
    }

    // Direct satellites: a real id replaces the broadcast satellite, any
    // other id takes a free satellite number.
    std::set<int> used;
    std::vector<std::pair<int, std::string>> direct_ids;
    std::vector<Vec3> direct_positions;
    for (const auto &entry : constellation.GetDirectSatellites()) {
      int sat = satid2no(entry.first.c_str());
      if (sat > 0 && IsEnabled(sat) && used.count(sat) == 0u) {
        broadcast.erase(sat);
      } else {
        std::set<int> taken = used;
        taken.insert(broadcast.begin(), broadcast.end());
        sat = FreeNumber(taken);
      }
      if (sat <= 0) {
        continue;  // No satellite number left.
      }
      used.insert(sat);
      direct_ids.emplace_back(sat, entry.first);
      direct_positions.push_back(entry.second);
    }

    nav_t broadcast_nav{};
    broadcast_nav.eph = records.data();
    broadcast_nav.n = broadcast_nav.nmax = static_cast<int>(records.size());
    // Select one record per satellite for the whole table: switching
    // records between epochs would put a step inside the interpolation.
    const gtime_t selection = detail::ToGtime(center);
    for (int sat : broadcast) {
      bool usable = true;
      std::vector<std::array<double, 4>> samples(d.tables.size());
      for (size_t k = 0; k < d.tables.size() && usable; ++k) {
        double rs[6] = {}, dts[2] = {}, var = 0.0;
        int svh = 0;
        usable = satpos(d.tables[k].time, selection, sat, EPHOPT_BRDC, &broadcast_nav, rs, dts, &var, &svh) &&
            !satexclude(sat, var, svh, nullptr);
        // Precise clocks leave out the relativistic term, which peph2pos()
        // adds back from the position and velocity.
        samples[k] = {rs[0], rs[1], rs[2], dts[0] + 2.0 * dot3(rs, rs + 3) / (CLIGHT * CLIGHT)};
      }
      if (!usable) {
        continue;
      }
      char id[8];
      satno2id(sat, id);
      d.ids[sat] = id;
      for (size_t k = 0; k < d.tables.size(); ++k) {
        store(sat, static_cast<int>(k), samples[k].data(), samples[k][3]);
      }
    }
    for (size_t i = 0; i < direct_ids.size(); ++i) {
      const int sat = direct_ids[i].first;
      d.ids[sat] = direct_ids[i].second;
      const double position[3] = {direct_positions[i].x, direct_positions[i].y, direct_positions[i].z};
      for (size_t k = 0; k < d.tables.size(); ++k) {
        store(sat, static_cast<int>(k), position, kTinyClock);
      }
    }
    for (const auto &entry : d.ids) {
      d.satellites.push_back(entry.first);
    }
    std::sort(d.satellites.begin(), d.satellites.end(),
        [&](int a, int b) { return d.ids.at(a) < d.ids.at(b); });

    d.nav = nav_t{};
    d.nav.peph = d.tables.data();
    d.nav.ne = d.nav.nemax = static_cast<int>(d.tables.size());
    const auto &navigation = constellation.GetNavigationData();
    if (navigation.has_klobuchar) {
      for (int i = 0; i < 4; ++i) {
        d.nav.ion_gps[i] = navigation.klobuchar_alpha[i];
        d.nav.ion_gps[4 + i] = navigation.klobuchar_beta[i];
      }
    }
  }

  std::vector<SatelliteState> Ephemerides::At(double gpst) const {
    const Impl &d = *_impl;
    std::vector<SatelliteState> states;
    const gtime_t time = detail::ToGtime(gpst);
    for (int sat : d.satellites) {
      double rs[6] = {}, dts[2] = {}, var = 0.0;
      if (!peph2pos(time, sat, &d.nav, 0, rs, dts, &var)) {
        continue;
      }
      SatelliteState state;
      state.id = d.ids.at(sat);
      state.number = sat;
      state.position = {rs[0], rs[1], rs[2]};
      state.clock = dts[0];
      states.push_back(std::move(state));
    }
    return states;
  }

} // namespace gnss
} // namespace carla
