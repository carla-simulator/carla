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
#include <cstring>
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

  bool IsModelled(const std::string &id) {
    const int sat = satid2no(id.c_str());
    return sat > 0 && IsEnabled(sat);
  }

  int GalileoClockSet(const rpc::GnssEphemeris &record) {
    return record.System() == 'E' && (record.code & ((1 << 8) | (1 << 1))) != 0 ? 1 : 0;
  }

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
    eph = eph_t{};
    eph.sat = sat;
    eph.iode = record.iode;
    eph.iodc = record.iodc;
    eph.sva = record.sva;
    eph.svh = record.svh;
    eph.week = record.week;
    eph.code = record.code;
    eph.flag = record.flag;
    eph.toe = ToGtime(record.toe);
    eph.toc = ToGtime(record.toc);
    eph.ttr = ToGtime(record.ttr);
    eph.A = record.A;
    eph.e = record.e;
    eph.i0 = record.i0;
    eph.OMG0 = record.OMG0;
    eph.omg = record.omg;
    eph.M0 = record.M0;
    eph.deln = record.deln;
    eph.OMGd = record.OMGd;
    eph.idot = record.idot;
    eph.crc = record.crc;
    eph.crs = record.crs;
    eph.cuc = record.cuc;
    eph.cus = record.cus;
    eph.cic = record.cic;
    eph.cis = record.cis;
    eph.toes = record.toes;
    eph.fit = record.fit;
    eph.f0 = record.f0;
    eph.f1 = record.f1;
    eph.f2 = record.f2;
    for (size_t i = 0; i < record.tgd.size(); ++i) {
      eph.tgd[i] = record.tgd[i];
    }
    return true;
  }

  bool FromRtklib(const eph_t &eph, rpc::GnssEphemeris &record) {
    if (!IsEnabled(eph.sat)) {
      return false;
    }
    char id[8] = {};
    satno2id(eph.sat, id);
    record = rpc::GnssEphemeris{};
    record.sat = id;
    record.iode = eph.iode;
    record.iodc = eph.iodc;
    record.sva = eph.sva;
    record.svh = eph.svh;
    record.week = eph.week;
    record.code = eph.code;
    record.flag = eph.flag;
    record.toe = FromGtime(eph.toe);
    record.toc = FromGtime(eph.toc);
    record.ttr = FromGtime(eph.ttr);
    record.A = eph.A;
    record.e = eph.e;
    record.i0 = eph.i0;
    record.OMG0 = eph.OMG0;
    record.omg = eph.omg;
    record.M0 = eph.M0;
    record.deln = eph.deln;
    record.OMGd = eph.OMGd;
    record.idot = eph.idot;
    record.crc = eph.crc;
    record.crs = eph.crs;
    record.cuc = eph.cuc;
    record.cus = eph.cus;
    record.cic = eph.cic;
    record.cis = eph.cis;
    record.toes = eph.toes;
    record.fit = eph.fit;
    record.f0 = eph.f0;
    record.f1 = eph.f1;
    record.f2 = eph.f2;
    for (size_t i = 0; i < record.tgd.size(); ++i) {
      record.tgd[i] = eph.tgd[i];
    }
    return true;
  }

  uint8_t TrackedCode(int sat) {
    return satsys(sat, nullptr) == SYS_CMP ? CODE_L2I : CODE_L1C;
  }

} // namespace detail

  double BestCoveredTime(
      const std::vector<rpc::GnssEphemeris> &ephemerides, double span) {
    // Each record is usable, as seleph() and satexclude() decide, over one
    // interval of time; it covers [t, t + span] for t in [first, last].
    struct Event {
      double time;
      int sat;
      bool start;
    };
    std::vector<Event> events;
    events.reserve(2u * ephemerides.size());
    for (const auto &record : ephemerides) {
      const int sat = satid2no(record.sat.c_str());
      if (sat <= 0 || !IsEnabled(sat) || satexclude(sat, 0.0, record.svh, nullptr)) {
        continue;
      }
      double first = 0.0, last = 0.0;
      switch (satsys(sat, nullptr)) {
        case SYS_GAL:  // only once issued (age of data > 0)
          first = record.toe + 1.0;
          last = record.toe + MAXDTOE_GAL;
          break;
        case SYS_QZS:
          first = record.toe - MAXDTOE_QZS - 1.0;
          last = record.toe + MAXDTOE_QZS + 1.0;
          break;
        case SYS_CMP:
          first = record.toe - MAXDTOE_CMP - 1.0;
          last = record.toe + MAXDTOE_CMP + 1.0;
          break;
        default:
          first = record.toe - MAXDTOE - 1.0;
          last = record.toe + MAXDTOE + 1.0;
          break;
      }
      last -= span;
      if (first <= last) {
        events.push_back({first, sat, true});
        events.push_back({last, sat, false});
      }
    }
    if (events.empty()) {
      return 0.0;
    }
    // Sweep in time, starts before ends at the same instant (closed
    // intervals), counting satellites with at least one usable record. The
    // middle of the first stretch with the most of them keeps clear of its
    // edges, where the tables around the epoch would leave the intervals.
    std::sort(events.begin(), events.end(), [](const Event &a, const Event &b) {
      return a.time != b.time ? a.time < b.time : a.start > b.start;
    });
    std::vector<int> records(MAXSAT + 1, 0);
    int covered = 0, best_covered = 0;
    double best_begin = events.front().time, best_end = best_begin;
    bool open = false;
    for (const Event &event : events) {
      if (event.start) {
        covered += records[event.sat]++ == 0 ? 1 : 0;
        if (covered > best_covered) {
          best_covered = covered;
          best_begin = best_end = event.time;
          open = true;
        }
      } else {
        if (open && covered == best_covered) {
          best_end = event.time;
          open = false;
        }
        covered -= --records[event.sat] == 0 ? 1 : 0;
      }
    }
    return 0.5 * (best_begin + best_end);
  }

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

    // Broadcast records.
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

    const detail::NavPtr broadcast_nav = detail::NewNav();
    broadcast_nav->eph = records.data();
    broadcast_nav->n = broadcast_nav->nmax = static_cast<int>(records.size());
    // Select one record per satellite for the whole table: switching
    // records between epochs would put a step inside the interpolation.
    const gtime_t selection = detail::ToGtime(center);
    for (int sat : broadcast) {
      bool usable = true;
      std::vector<std::array<double, 4>> samples(d.tables.size());
      for (size_t k = 0; k < d.tables.size() && usable; ++k) {
        double rs[6] = {}, dts[2] = {}, var = 0.0;
        int svh = 0;
        usable = satpos(d.tables[k].time, selection, sat, EPHOPT_BRDC, broadcast_nav.get(), rs, dts, &var, &svh) &&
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

    std::memset(d.nav.get(), 0, sizeof(nav_t));
    d.nav->peph = d.tables.data();
    d.nav->ne = d.nav->nemax = static_cast<int>(d.tables.size());
    const auto &navigation = constellation.GetNavigationData();
    if (navigation.has_klobuchar) {
      for (int i = 0; i < 4; ++i) {
        d.nav->ion_gps[i] = navigation.klobuchar_alpha[i];
        d.nav->ion_gps[4 + i] = navigation.klobuchar_beta[i];
      }
    }
  }

  std::vector<SatelliteState> Ephemerides::At(double gpst) const {
    const Impl &d = *_impl;
    std::vector<SatelliteState> states;
    const gtime_t time = detail::ToGtime(gpst);
    for (int sat : d.satellites) {
      double rs[6] = {}, dts[2] = {}, var = 0.0;
      if (!peph2pos(time, sat, d.nav.get(), 0, rs, dts, &var)) {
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
