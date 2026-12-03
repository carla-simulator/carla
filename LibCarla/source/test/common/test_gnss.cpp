// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "test.h"

#include <carla/MsgPack.h>
#include <carla/geom/GeoLocation.h>
#include <carla/geom/GeoProjection.h>
#include <carla/geom/Location.h>
#include <carla/gnss/Constellation.h>
#include <carla/gnss/Geodesy.h>
#include <carla/gnss/LocalFrame.h>
#include <carla/gnss/Ephemerides.h>
#include <carla/gnss/Receiver.h>
#include <carla/gnss/Reflection.h>
#include <carla/gnss/Rinex.h>
#include <carla/gnss/Time.h>
#include <carla/sensor/data/GnssData.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <random>
#include <set>
#include <string>

namespace cg = carla::gnss;
namespace csd = carla::sensor::data;

namespace {

  /// The one-hour multi-GNSS broadcast ephemeris bundled with the GNSS
  /// examples (IGS/BKG, CC BY 4.0).
  std::string SampleRinex() {
    std::string file = __FILE__;
    const auto slash = file.find_last_of("/\\");
    file = file.substr(0, slash);  // .../LibCarla/source/test/common
    return file + "/../../../../PythonAPI/examples/gnss/data/BRDC00WRD_S_20260901200_01H_MN.rnx";
  }

  /// POSIX seconds of a calendar date (UTC), or GPS seconds of a GPST date
  /// once kGpsEpochPosix is taken off.
  double Posix(int year, unsigned month, unsigned day, int hour, int minute) {
    using namespace std::chrono;
    const sys_days date = year_month_day{std::chrono::year{year}, std::chrono::month{month}, std::chrono::day{day}};
    return static_cast<double>(date.time_since_epoch() / seconds{1}) + hour * 3600.0 + minute * 60.0;
  }

  /// 2026-03-31T14:30:00Z.
  double SampleUtc() {
    return Posix(2026, 3, 31, 14, 30);
  }

  const cg::Geodetic kTokyo{35.681, 139.767, 40.0};

  /// A GPS CNAV record, which RTKLIB's RINEX reader skips.
  std::string CnavRecord() {
    std::string record =
        "G01 2026 03 31 13 00 00 1.000000000000e-04 1.000000000000e-12 0.000000000000e+00\n";
    for (int i = 0; i < 8; ++i) {
      record += "     1.000000000000e+00 2.000000000000e+00 3.000000000000e+00 4.000000000000e+00\n";
    }
    return record;
  }

  cg::Constellation SampleConstellation() {
    carla::rpc::GnssNavigationData data;
    std::string error;
    EXPECT_TRUE(cg::ReadRinexNavigationFile(SampleRinex(), data, error)) << error;
    cg::Constellation constellation;
    constellation.LoadNavigationData(data);
    constellation.SetEpoch(SampleUtc());
    return constellation;
  }

  void ExpectNear(const cg::Vec3 &a, const cg::Vec3 &b, double tolerance) {
    EXPECT_NEAR(a.x, b.x, tolerance);
    EXPECT_NEAR(a.y, b.y, tolerance);
    EXPECT_NEAR(a.z, b.z, tolerance);
  }

} // namespace

TEST(gnss, calendar_and_gps_time) {
  EXPECT_DOUBLE_EQ(Posix(1980, 1, 6, 0, 0), cg::kGpsEpochPosix);
  // 2026-03-31T14:30:00Z with 18 leap seconds, as the prototype computes it.
  EXPECT_DOUBLE_EQ(cg::UtcToGpst(SampleUtc(), 18), 1459002618.0);
}

TEST(gnss, geodetic_round_trip) {
  for (const cg::Geodetic geo : {cg::Geodetic{35.681, 139.767, 40.0},
                                 cg::Geodetic{-33.9, 18.4, 1200.0},
                                 cg::Geodetic{89.9, -45.0, 10.0},
                                 cg::Geodetic{0.0, 0.0, -50.0}}) {
    const cg::Geodetic back = cg::EcefToGeodetic(cg::GeodeticToEcef(geo));
    EXPECT_NEAR(back.latitude, geo.latitude, 1e-9);
    EXPECT_NEAR(back.longitude, geo.longitude, 1e-9);
    EXPECT_NEAR(back.height, geo.height, 1e-4);
  }
  double azimuth = 0.0, elevation = 0.0;
  cg::AzimuthElevation(cg::EnuUnit(123.0, 34.0), azimuth, elevation);
  EXPECT_NEAR(azimuth, 123.0, 1e-9);
  EXPECT_NEAR(elevation, 34.0, 1e-9);
}

TEST(gnss, rinex_navigation_file) {
  carla::rpc::GnssNavigationData data;
  std::string error;
  ASSERT_TRUE(cg::ReadRinexNavigationFile(SampleRinex(), data, error)) << error;
  EXPECT_EQ(data.leap_seconds, 18);
  EXPECT_FALSE(data.has_klobuchar);
  // GPS 32, Galileo 44, QZSS 5, BeiDou 49 Keplerian records; GLONASS and
  // SBAS are skipped.
  EXPECT_EQ(data.ephemerides.size(), 130u);
  for (const auto &eph : data.ephemerides) {
    EXPECT_NE(eph.System(), 'R');
    EXPECT_NE(eph.System(), 'S');
  }
  const auto g01 = std::find_if(data.ephemerides.begin(), data.ephemerides.end(),
      [](const auto &eph) { return eph.sat == "G01"; });
  ASSERT_NE(g01, data.ephemerides.end());
  EXPECT_DOUBLE_EQ(g01->toc, Posix(2026, 3, 31, 14, 0) - cg::kGpsEpochPosix);
  EXPECT_DOUBLE_EQ(g01->f0, 3.072498366237e-04);
  EXPECT_DOUBLE_EQ(g01->A, 5.153623828888e+03 * 5.153623828888e+03);
  EXPECT_DOUBLE_EQ(g01->toes, 2.232000000000e+05);
  EXPECT_DOUBLE_EQ(g01->toe, 2412.0 * 604800.0 + 2.232000000000e+05);
  EXPECT_EQ(g01->week, 2412);
  EXPECT_DOUBLE_EQ(g01->tgd[0], -9.313225746155e-09);
  EXPECT_EQ(g01->iodc, 205);
  EXPECT_EQ(g01->sva, 0);  // URA 2.0 m
  // BeiDou times are converted from BDT to GPST.
  const auto c01 = std::find_if(data.ephemerides.begin(), data.ephemerides.end(),
      [](const auto &eph) { return eph.sat == "C01"; });
  ASSERT_NE(c01, data.ephemerides.end());
  EXPECT_DOUBLE_EQ(std::fmod(c01->toc - 14.0, 300.0), 0.0);

  // Loading twice does not duplicate records.
  carla::rpc::GnssNavigationData merged = data;
  cg::MergeNavigationData(merged, data);
  EXPECT_EQ(merged.ephemerides.size(), data.ephemerides.size());

  carla::rpc::GnssNavigationData bad;
  EXPECT_FALSE(cg::ParseRinexNavigation("not a rinex file\n", bad, error));
  EXPECT_FALSE(error.empty());
}

TEST(gnss, rinex_klobuchar) {
  const std::string rinex3 =
      "     3.04           N: GNSS NAV DATA    G: GPS              RINEX VERSION / TYPE\n"
      "GPSA   1.1176E-08  1.4901E-08 -5.9605E-08 -1.1921E-07       IONOSPHERIC CORR\n"
      "GPSB   9.0112E+04  1.3107E+05 -6.5536E+04 -5.2429E+05       IONOSPHERIC CORR\n"
      "    18                                                      LEAP SECONDS\n"
      "                                                            END OF HEADER\n";
  carla::rpc::GnssNavigationData data;
  std::string error;
  ASSERT_TRUE(cg::ParseRinexNavigation(rinex3, data, error)) << error;
  ASSERT_TRUE(data.has_klobuchar);
  EXPECT_DOUBLE_EQ(data.klobuchar_alpha[0], 1.1176e-08);
  EXPECT_DOUBLE_EQ(data.klobuchar_beta[3], -5.2429e+05);

  const std::string rinex4 =
      "     4.01           N: GNSS NAV DATA    M: Mixed            RINEX VERSION / TYPE\n"
      "                                                            END OF HEADER\n"
      "> ION G21 LNAV\n"
      "    2026 03 31 00 00 00 2.142041921616e-08 7.450580596924e-09-1.192092895508e-07\n"
      "     1.192092895508e-07 1.269760000000e+05 0.000000000000e+00-2.621440000000e+05\n"
      "     1.966080000000e+05 0.000000000000e+00\n";
  carla::rpc::GnssNavigationData data4;
  ASSERT_TRUE(cg::ParseRinexNavigation(rinex4, data4, error)) << error;
  ASSERT_TRUE(data4.has_klobuchar);
  EXPECT_DOUBLE_EQ(data4.klobuchar_alpha[0], 2.142041921616e-08);
  EXPECT_DOUBLE_EQ(data4.klobuchar_alpha[3], 1.192092895508e-07);
  EXPECT_DOUBLE_EQ(data4.klobuchar_beta[0], 1.269760000000e+05);
  EXPECT_DOUBLE_EQ(data4.klobuchar_beta[3], 1.966080000000e+05);
}

TEST(gnss, rinex4_keeps_the_legacy_records) {
  // G01 LNAV from the sample file, as RINEX 3 writes it and as RINEX 4 does,
  // among records RTKLIB cannot read (CNAV, GLONASS FDMA, STO, EOP, ION).
  const std::string lnav =
      "G01 2026 03 31 14 00 00 3.072498366237e-04-7.503331289627e-12 0.000000000000e+00\n"
      "     2.050000000000e+02-5.525000000000e+01 4.372682139763e-09 8.690959316197e-02\n"
      "    -3.045424818993e-06 1.669668126851e-03 1.075677573681e-05 5.153623828888e+03\n"
      "     2.232000000000e+05 1.117587089539e-08 2.635597546234e+00 3.725290298462e-08\n"
      "     9.579367638999e-01 1.688125000000e+02 1.399748954762e-01-8.007119242942e-09\n"
      "    -4.668051585943e-10 1.000000000000e+00 2.412000000000e+03 0.000000000000e+00\n"
      "     2.000000000000e+00 0.000000000000e+00-9.313225746155e-09 2.050000000000e+02\n"
      "     9.999000000000e+08\n";
  const std::string rinex3 =
      "     3.04           N: GNSS NAV DATA    M: Mixed            RINEX VERSION / TYPE\n"
      "    18                                                      LEAP SECONDS\n"
      "                                                            END OF HEADER\n" + lnav;
  const std::string rinex4 =
      "     4.02           N: GNSS NAV DATA    M: Mixed            RINEX VERSION / TYPE\n"
      "    18                                                      LEAP SECONDS\n"
      "                                                            END OF HEADER\n"
      "> EPH G01 CNAV\n" + CnavRecord() +
      "> EPH R01 FDMA\n"
      "R01 2026 03 31 14 15 00 1.000000000000e-05 0.000000000000e+00 5.000000000000e+04\n"
      "     1.000000000000e+04 1.000000000000e+00 0.000000000000e+00 0.000000000000e+00\n"
      "     1.000000000000e+04 1.000000000000e+00 0.000000000000e+00 1.000000000000e+00\n"
      "     1.000000000000e+04 1.000000000000e+00 0.000000000000e+00 0.000000000000e+00\n"
      "> STO G21 LNAV\n"
      "    2026 03 31 14 00 00 GPUT\n"
      "     2.232000000000e+05 1.000000000000e-09 0.000000000000e+00 0.000000000000e+00\n"
      "> EOP G21 LNAV\n"
      "    2026 03 31 14 00 00 1.000000000000e-06 0.000000000000e+00 0.000000000000e+00\n"
      "                        1.000000000000e-06 0.000000000000e+00 0.000000000000e+00\n"
      "     2.232000000000e+05 1.000000000000e-01 0.000000000000e+00 0.000000000000e+00\n"
      "> EPH G01 LNAV\n" + lnav;
  carla::rpc::GnssNavigationData data3, data4;
  std::string error;
  ASSERT_TRUE(cg::ParseRinexNavigation(rinex3, data3, error)) << error;
  ASSERT_TRUE(cg::ParseRinexNavigation(rinex4, data4, error)) << error;
  ASSERT_EQ(data3.ephemerides.size(), 1u);
  ASSERT_EQ(data4.ephemerides.size(), 1u);
  EXPECT_EQ(data4.leap_seconds, 18);
  const auto &a = data3.ephemerides[0];
  const auto &b = data4.ephemerides[0];
  EXPECT_EQ(b.sat, "G01");
  EXPECT_EQ(a.sat, b.sat);
  EXPECT_EQ(a.iode, b.iode);
  EXPECT_DOUBLE_EQ(a.toc, b.toc);
  EXPECT_DOUBLE_EQ(a.toe, b.toe);
  EXPECT_DOUBLE_EQ(a.f0, b.f0);
  EXPECT_DOUBLE_EQ(a.A, b.A);
  EXPECT_DOUBLE_EQ(a.M0, b.M0);
  EXPECT_DOUBLE_EQ(a.tgd[0], b.tgd[0]);

  // An observation file is refused.
  carla::rpc::GnssNavigationData bad;
  EXPECT_FALSE(cg::ParseRinexNavigation(
      "     3.04           OBSERVATION DATA    M: Mixed            RINEX VERSION / TYPE\n"
      "                                                            END OF HEADER\n", bad, error));
}

TEST(gnss, orbits_match_the_prototype) {
  // Positions from RTKLIB (broadcast orbits sampled into precise tables and
  // interpolated). Reference: PythonAPI/examples/gnss/gnss_orbit.py, itself
  // checked against gnss_lib_py (GPS within 5 mm).
  const cg::Constellation constellation = SampleConstellation();
  const double gpst = constellation.GpsTime(0.0);
  EXPECT_DOUBLE_EQ(gpst, 1459002618.0);
  cg::Ephemerides ephemerides;
  ephemerides.Update(constellation, gpst);
  const auto states = ephemerides.At(gpst);
  auto position = [&](const std::string &id) {
    for (const auto &state : states) {
      if (state.id == id) {
        return state.position;
      }
    }
    ADD_FAILURE() << "no " << id;
    return cg::Vec3{};
  };
  ExpectNear(position("G01"), {15067966.558393426, -19253350.372502, 10270514.136830173}, 0.01);
  ExpectNear(position("E02"), {23907934.151788734, -10722447.118439533, 13774936.463588255}, 0.01);
  ExpectNear(position("J03"), {-25664823.414316185, 31512278.339608446, -6625928.931283596}, 0.01);
  // QZSS health: RTKLIB tolerates only the LSB (health 1 is routine), so
  // J04 (health 16) is left out.
  for (const auto &state : states) {
    EXPECT_NE(state.id, "J04");
  }
  // BeiDou GEO and MEO.
  ExpectNear(position("C59"), {-32245808.453570947, 27081024.03245648, 2110468.882794454}, 0.01);
  ExpectNear(position("C20"), {1387719.6518432219, -15623369.96120839, -23077619.720605362}, 0.01);

  cg::Receiver receiver;
  const auto sky = receiver.Sky(constellation, gpst, kTokyo);
  EXPECT_GE(sky.size(), 35u);
  for (const auto &sat : sky) {
    EXPECT_GE(sat.elevation, 5.0);
  }
}

TEST(gnss, direct_satellites) {
  cg::Constellation constellation;
  const cg::Geodetic reference{35.0, 139.0, 0.0};
  std::string error;
  ASSERT_TRUE(constellation.SetDirectSatellites({
      carla::rpc::GnssSatellite::FromDirection("X01", 90.0, 15.0),
      carla::rpc::GnssSatellite::FromEcef("G99", -14657587.6, 18534937.6, 11217467.7)},
      reference, error)) << error;
  const auto described = constellation.Describe(0.0, reference);
  ASSERT_EQ(described.size(), 2u);
  // In id order.
  EXPECT_EQ(described[0].id, "G99");
  EXPECT_NEAR(described[0].ecef_x, -14657587.6, 1e-3);
  EXPECT_EQ(described[1].id, "X01");
  EXPECT_NEAR(described[1].azimuth, 90.0, 1e-6);
  EXPECT_NEAR(described[1].elevation, 15.0, 1e-6);
  EXPECT_NEAR(described[1].range, 20200e3, 1e-2);

  // A direct satellite replaces the broadcast one with the same id.
  cg::Constellation mixed = SampleConstellation();
  ASSERT_TRUE(mixed.SetDirectSatellites(
      {carla::rpc::GnssSatellite::FromDirection("G01", 0.0, 90.0)}, kTokyo, error)) << error;
  size_t count = 0u;
  for (const auto &sat : mixed.Describe(mixed.GpsTime(0.0), kTokyo)) {
    if (sat.id == "G01") {
      ++count;
      EXPECT_NEAR(sat.elevation, 90.0, 1e-6);
    }
  }
  EXPECT_EQ(count, 1u);
}

TEST(gnss, epoch_defaults_to_the_ephemerides) {
  carla::rpc::GnssNavigationData data;
  std::string error;
  ASSERT_TRUE(cg::ReadRinexNavigationFile(SampleRinex(), data, error)) << error;
  cg::Constellation constellation;
  constellation.LoadNavigationData(data);
  // Not the first toc of the file (11:40 GPST), where RTKLIB rejects the GPS
  // records (toe 14:00, more than 2 hours away) and the Galileo ones not yet
  // issued: a time at which every constellation resolves.
  const double epoch = constellation.GetEpoch();
  EXPECT_GT(epoch, Posix(2026, 3, 31, 11, 40) - 18.0);
  std::set<char> systems;
  size_t count = 0u;
  for (const auto &sat : constellation.Describe(constellation.GpsTime(0.0), kTokyo)) {
    systems.insert(sat.id[0]);
    ++count;
  }
  EXPECT_EQ(systems, (std::set<char>{'C', 'E', 'G', 'J'}));
  // More satellites than at the first toc.
  cg::Constellation first = constellation;
  first.SetEpoch(Posix(2026, 3, 31, 11, 40) - 18.0);
  EXPECT_GT(count, first.Describe(first.GpsTime(0.0), kTokyo).size());
  // And they stay for ten minutes.
  EXPECT_EQ(constellation.Describe(constellation.GpsTime(600.0), kTokyo).size(), count);
  constellation.SetEpoch(SampleUtc());
  EXPECT_DOUBLE_EQ(constellation.GetEpoch(), SampleUtc());
}

TEST(gnss, specular_reflection_on_a_wall) {
  // A wall 10 m west of the antenna (x east, y north, z up), facing east.
  const cg::ReflectorPlane wall{{-10.0, 0.0, 0.0}, {1.0, 0.0, 0.0}};
  const cg::Vec3 antenna{0.0, 0.0, 1.5};
  // Satellite to the east at 30 degrees: in front of the wall.
  const cg::Vec3 to_satellite{std::cos(30.0 * cg::kDeg), 0.0, std::sin(30.0 * cg::kDeg)};
  const cg::SpecularPath path = cg::Specular(antenna, to_satellite, wall, 200.0);
  ASSERT_TRUE(path.valid);
  // Classic result: 2 d cos(el) for a satellite across from the wall.
  EXPECT_NEAR(path.excess_path, 2.0 * 10.0 * std::cos(30.0 * cg::kDeg), 1e-9);
  EXPECT_NEAR(path.point.x, -10.0, 1e-9);
  EXPECT_GT(path.point.z, antenna.z);

  // A satellite behind the wall cannot reflect on it.
  const cg::Vec3 behind{-std::cos(30.0 * cg::kDeg), 0.0, std::sin(30.0 * cg::kDeg)};
  EXPECT_FALSE(cg::Specular(antenna, behind, wall, 200.0).valid);
  // Too far.
  EXPECT_FALSE(cg::Specular(antenna, to_satellite, wall, 5.0).valid);

  const auto planes = cg::UniquePlanes(
      {wall, {{-10.2, 3.0, 0.0}, {1.0, 0.0, 0.0}}, {{0.0, 8.0, 0.0}, {0.0, -1.0, 0.0}}},
      antenna, 0.5, 16u);
  EXPECT_EQ(planes.size(), 2u);
}

TEST(gnss, local_frame_follows_the_projection) {
  // CARLA: x east, y south (left-handed) for a transverse Mercator map.
  const auto projection = carla::geom::GeoProjection::Make(carla::geom::TransverseMercatorParams(
      35.0, 139.0, 1.0, 0.0, 0.0, carla::geom::Ellipsoid(6378137.0, 298.257223563)));
  const cg::LocalFrame frame = cg::LocalFrame::At(projection, carla::geom::Location(0.0f, 0.0f, 0.0f));
  ExpectNear(frame.EnuToWorld({1.0, 0.0, 0.0}), {1.0, 0.0, 0.0}, 1e-3);
  ExpectNear(frame.EnuToWorld({0.0, 1.0, 0.0}), {0.0, -1.0, 0.0}, 1e-3);
  ExpectNear(frame.EnuToWorld({0.0, 0.0, 1.0}), {0.0, 0.0, 1.0}, 1e-9);
}

namespace {

  /// Satellites spread over the sky of @a reference, placed directly.
  cg::Constellation SpreadConstellation(const cg::Geodetic &reference) {
    std::vector<carla::rpc::GnssSatellite> sats;
    const double layout[][2] = {
        {0.0, 80.0}, {45.0, 30.0}, {135.0, 40.0}, {225.0, 25.0},
        {315.0, 50.0}, {90.0, 15.0}, {180.0, 60.0}, {270.0, 20.0}};
    int id = 1;
    for (const auto &entry : layout) {
      sats.push_back(carla::rpc::GnssSatellite::FromDirection(
          "X0" + std::to_string(id++), entry[0], entry[1]));
    }
    cg::Constellation constellation;
    std::string error;
    EXPECT_TRUE(constellation.SetDirectSatellites(sats, reference, error)) << error;
    constellation.SetEpoch(SampleUtc());
    return constellation;
  }

  cg::ReceiverSettings Noiseless() {
    cg::ReceiverSettings settings;
    settings.errors.pseudorange_noise = 0.0;
    settings.errors.sisre = 0.0;
    settings.errors.iono_residual = 0.0;
    settings.errors.tropo_residual = 0.0;
    return settings;
  }

} // namespace

TEST(gnss, receiver_solves_its_position_without_errors) {
  const cg::Constellation constellation = SampleConstellation();
  const double gpst = constellation.GpsTime(0.0);
  cg::Receiver receiver(Noiseless());
  const auto sky = receiver.Sky(constellation, gpst, kTokyo);
  std::vector<cg::SignalPath> paths(sky.size());
  std::mt19937 engine(42);
  std::normal_distribution<double> unit;
  const csd::GnssData data = receiver.Measure(
      constellation, gpst, 0.0, kTokyo, sky, paths, [&]() { return unit(engine); });
  ASSERT_EQ(data.fix_status, csd::GnssFixStatus::Fix);
  // Only the receiver clock is random here; the solver estimates it away.
  const cg::Vec3 error = cg::GeodeticToEcef(
      {data.geo_location.latitude, data.geo_location.longitude, data.geo_location.altitude}) -
      cg::GeodeticToEcef(kTokyo);
  EXPECT_LT(error.Length(), 0.01);
  EXPECT_EQ(data.satellites.size(), sky.size());
  for (const auto &sat : data.satellites) {
    EXPECT_TRUE(sat.used);
    EXPECT_GT(sat.pseudorange, 1.9e7);
    EXPECT_LT(sat.pseudorange, 4.5e7);
  }
  EXPECT_GT(data.hdop, 0.3f);
  EXPECT_LT(data.hdop, 2.0f);
  EXPECT_GT(data.position_covariance[0], 0.0);
}

namespace {

  /// Norm [m] of the mean east/north/up error of 300 fixes at 10 Hz over
  /// Tokyo.
  double MeanErrorNorm(const cg::ReceiverSettings &settings, unsigned seed) {
    const cg::Constellation constellation = SampleConstellation();
    std::mt19937 engine(seed);
    std::normal_distribution<double> unit;
    cg::Receiver receiver(settings);
    const cg::EnuRotation rotation(kTokyo);
    cg::Vec3 sum;
    const int steps = 300;
    for (int step = 0; step < steps; ++step) {
      const double gpst = constellation.GpsTime(step * 0.1);
      const auto sky = receiver.Sky(constellation, gpst, kTokyo);
      const auto data = receiver.Measure(constellation, gpst, step == 0 ? 0.0 : 0.1, kTokyo, sky,
          std::vector<cg::SignalPath>(sky.size()), [&]() { return unit(engine); });
      EXPECT_EQ(data.fix_status, csd::GnssFixStatus::Fix);
      const cg::Vec3 enu = rotation.ToEnu(cg::GeodeticToEcef(
          {data.geo_location.latitude, data.geo_location.longitude, data.geo_location.altitude}) -
          cg::GeodeticToEcef(kTokyo));
      EXPECT_LT(std::hypot(enu.x, enu.y), 10.0);
      sum = sum + enu;
    }
    return (sum * (1.0 / steps)).Length();
  }

} // namespace

TEST(gnss, receiver_errors_are_time_correlated) {
  // Defaults: 0.5 m code noise, 0.5 m orbit/clock, 30 % of the ionosphere
  // left, drifting with a 600 s correlation time: over 30 s the error keeps
  // a bias. With the same magnitudes white, it averages out.
  cg::ReceiverSettings white;
  white.correlation_time = 0.0;
  double correlated = 0.0, uncorrelated = 0.0;
  for (unsigned seed : {1u, 2u, 3u}) {
    correlated += MeanErrorNorm(cg::ReceiverSettings{}, seed);
    uncorrelated += MeanErrorNorm(white, seed);
  }
  EXPECT_GT(correlated, 5.0 * uncorrelated);
}

TEST(gnss, blocked_and_reflected_satellites) {
  const cg::Constellation constellation = SpreadConstellation(kTokyo);
  const double gpst = constellation.GpsTime(0.0);
  std::mt19937 engine(1);
  std::normal_distribution<double> unit;
  auto normal = [&]() { return unit(engine); };
  auto error_of = [](const csd::GnssData &data) {
    return (cg::GeodeticToEcef(
        {data.geo_location.latitude, data.geo_location.longitude, data.geo_location.altitude}) -
        cg::GeodeticToEcef(kTokyo)).Length();
  };
  cg::Receiver probe(Noiseless());
  const auto sky = probe.Sky(constellation, gpst, kTokyo);
  ASSERT_EQ(sky.size(), 8u);

  // Four blocked: four left, a fix without redundancy.
  {
    std::vector<cg::SignalPath> paths(sky.size());
    for (size_t i = 4; i < 8; ++i) {
      paths[i].status = csd::GnssSignalStatus::Blocked;
    }
    cg::Receiver receiver(Noiseless());
    const auto data = receiver.Measure(constellation, gpst, 0.0, kTokyo, sky, paths, normal);
    ASSERT_EQ(data.fix_status, csd::GnssFixStatus::Fix);
    EXPECT_LT(error_of(data), 0.05);
    for (size_t i = 4; i < 8; ++i) {
      EXPECT_TRUE(std::isnan(data.satellites[i].pseudorange));
      EXPECT_FALSE(data.satellites[i].used);
    }
  }
  // Five blocked: no fix, NaN position.
  {
    std::vector<cg::SignalPath> paths(sky.size());
    for (size_t i = 3; i < 8; ++i) {
      paths[i].status = csd::GnssSignalStatus::Blocked;
    }
    cg::Receiver receiver(Noiseless());
    const auto data = receiver.Measure(constellation, gpst, 0.0, kTokyo, sky, paths, normal);
    EXPECT_EQ(data.fix_status, csd::GnssFixStatus::NoFix);
    EXPECT_TRUE(std::isnan(data.geo_location.latitude));
    for (const auto &sat : data.satellites) {
      EXPECT_FALSE(sat.used);
    }
  }
  // Reflected signals stay in the solution and pull the fix away, as in a
  // real receiver: the urban canyon error.
  {
    std::vector<cg::SignalPath> paths(sky.size());
    for (size_t i : {2u, 5u}) {
      paths[i].status = csd::GnssSignalStatus::Reflected;
      paths[i].excess_path = 40.0;
    }
    cg::Receiver receiver(Noiseless());
    const auto data = receiver.Measure(constellation, gpst, 0.0, kTokyo, sky, paths, normal);
    ASSERT_EQ(data.fix_status, csd::GnssFixStatus::Fix);
    EXPECT_FLOAT_EQ(data.satellites[5].excess_path, 40.0f);
    EXPECT_GT(error_of(data), 5.0);
  }
}

TEST(gnss, measurement_serialization) {
  csd::GnssData data;
  data.geo_location = carla::geom::GeoLocation{35.0, 139.0, 40.0};
  data.fix_status = csd::GnssFixStatus::NoFix;
  data.position_covariance[4] = 2.5;
  data.hdop = 1.25f;
  csd::GnssSatelliteObservation sat;
  sat.id = "C59";
  sat.status = csd::GnssSignalStatus::Reflected;
  sat.pseudorange = 37123456.789;
  sat.excess_path = 12.5f;
  sat.used = true;
  data.satellites.push_back(sat);
  const carla::Buffer buffer = carla::MsgPack::Pack(data);
  const auto back = carla::MsgPack::UnPack<csd::GnssData>(buffer);
  EXPECT_EQ(back.geo_location, data.geo_location);
  EXPECT_EQ(back.fix_status, csd::GnssFixStatus::NoFix);
  EXPECT_DOUBLE_EQ(back.position_covariance[4], 2.5);
  EXPECT_FLOAT_EQ(back.hdop, 1.25f);
  ASSERT_EQ(back.satellites.size(), 1u);
  EXPECT_EQ(back.satellites[0].id, "C59");
  EXPECT_EQ(back.satellites[0].status, csd::GnssSignalStatus::Reflected);
  EXPECT_DOUBLE_EQ(back.satellites[0].pseudorange, 37123456.789);
  EXPECT_TRUE(back.satellites[0].used);
}

TEST(gnss, measurement_wire_format_is_backward_compatible) {
  // A server from before the satellite model sends a packed GeoLocation:
  // read as a fix, without covariance, DOPs or satellites.
  const carla::geom::GeoLocation legacy{35.0, 139.0, 40.0};
  const carla::Buffer old_stream = carla::MsgPack::Pack(legacy);
  const auto data = carla::MsgPack::UnPack<csd::GnssData>(old_stream);
  EXPECT_EQ(data.geo_location, legacy);
  EXPECT_EQ(data.fix_status, csd::GnssFixStatus::Fix);
  EXPECT_EQ(data.position_covariance, (std::array<double, 9>{}));
  EXPECT_TRUE(std::isnan(data.hdop));
  EXPECT_TRUE(data.satellites.empty());

  // A client from before reads the position of the new stream.
  csd::GnssData full;
  full.geo_location = carla::geom::GeoLocation{-33.9, 18.4, 1200.0};
  full.position_covariance[0] = 4.0;
  full.hdop = 0.9f;
  csd::GnssSatelliteObservation sat;
  sat.id = "G05";
  full.satellites.push_back(sat);
  const carla::Buffer new_stream = carla::MsgPack::Pack(full);
  EXPECT_EQ(carla::MsgPack::UnPack<carla::geom::GeoLocation>(new_stream), full.geo_location);
}

TEST(gnss, receiver_caps_the_observations_handed_to_rtklib) {
  // More satellites than pntpos() has room for (MAXOBS, 96): the highest
  // ones are used and the solution still holds.
  std::vector<carla::rpc::GnssSatellite> sats;
  for (int i = 0; i < 120; ++i) {
    const double azimuth = std::fmod(i * 137.508, 360.0);
    const double elevation = 10.0 + 75.0 * (i % 12) / 11.0;
    sats.push_back(carla::rpc::GnssSatellite::FromDirection(
        "X" + std::to_string(100 + i), azimuth, elevation));
  }
  cg::Constellation constellation;
  std::string error;
  ASSERT_TRUE(constellation.SetDirectSatellites(sats, kTokyo, error)) << error;
  constellation.SetEpoch(SampleUtc());
  const double gpst = constellation.GpsTime(0.0);
  cg::Receiver receiver(Noiseless());
  const auto sky = receiver.Sky(constellation, gpst, kTokyo);
  ASSERT_GT(sky.size(), 96u);
  std::mt19937 engine(7);
  std::normal_distribution<double> unit;
  const csd::GnssData data = receiver.Measure(constellation, gpst, 0.0, kTokyo, sky,
      std::vector<cg::SignalPath>(sky.size()), [&]() { return unit(engine); });
  ASSERT_EQ(data.fix_status, csd::GnssFixStatus::Fix);
  size_t used = 0u;
  float lowest_used = 90.0f;
  float highest_unused = 0.0f;
  for (const auto &sat : data.satellites) {
    if (sat.used) {
      ++used;
      lowest_used = std::min(lowest_used, sat.elevation);
    } else {
      highest_unused = std::max(highest_unused, sat.elevation);
    }
  }
  EXPECT_GT(used, 4u);
  EXPECT_LE(used, 96u);
  EXPECT_LE(highest_unused, lowest_used);
}

TEST(gnss, receiver_clamps_the_elevation_mask) {
  cg::ReceiverSettings settings = Noiseless();
  settings.elevation_mask_deg = -90.0;
  cg::Receiver receiver(settings);
  EXPECT_DOUBLE_EQ(receiver.GetSettings().elevation_mask_deg, 0.0);
  const cg::Constellation constellation = SampleConstellation();
  for (const auto &sat : receiver.Sky(constellation, constellation.GpsTime(0.0), kTokyo)) {
    EXPECT_GE(sat.elevation, 0.0);
  }
  settings.elevation_mask_deg = 120.0;
  receiver.SetSettings(settings);
  EXPECT_DOUBLE_EQ(receiver.GetSettings().elevation_mask_deg, 90.0);
}

TEST(gnss, direct_satellites_inside_the_earth_are_refused) {
  cg::Constellation constellation;
  std::string error;
  ASSERT_TRUE(constellation.SetDirectSatellites(
      {carla::rpc::GnssSatellite::FromDirection("X01", 90.0, 15.0)}, kTokyo, error)) << error;
  const uint64_t revision = constellation.GetRevision();
  // 5 km away from Tokyo is still inside the WGS-84 equatorial sphere.
  carla::rpc::GnssSatellite near = carla::rpc::GnssSatellite::FromDirection("X02", 0.0, 45.0);
  near.range = 5e3;
  EXPECT_FALSE(constellation.SetDirectSatellites(
      {carla::rpc::GnssSatellite::FromDirection("X03", 0.0, 60.0), near}, kTokyo, error));
  EXPECT_NE(error.find("X02"), std::string::npos);
  EXPECT_FALSE(constellation.SetDirectSatellites(
      {carla::rpc::GnssSatellite::FromEcef("X04", 1e6, 0.0, 0.0)}, kTokyo, error));
  // Nothing changed.
  EXPECT_EQ(constellation.GetRevision(), revision);
  ASSERT_EQ(constellation.GetDirectSatellites().size(), 1u);
  EXPECT_EQ(constellation.GetDirectSatellites()[0].first, "X01");
}

TEST(gnss, rinex_without_usable_records_is_refused) {
  // Only a record RTKLIB skips (GPS CNAV): nothing to load.
  const std::string rinex4 =
      "     4.02           N: GNSS NAV DATA    M: Mixed            RINEX VERSION / TYPE\n"
      "    18                                                      LEAP SECONDS\n"
      "                                                            END OF HEADER\n"
      "> EPH G01 CNAV\n" + CnavRecord();
  carla::rpc::GnssNavigationData data;
  std::string error;
  EXPECT_FALSE(cg::ParseRinexNavigation(rinex4, data, error));
  EXPECT_FALSE(error.empty());
  EXPECT_TRUE(data.ephemerides.empty());
}

TEST(gnss, merging_drops_a_record_received_twice) {
  carla::rpc::GnssNavigationData data;
  std::string error;
  ASSERT_TRUE(cg::ReadRinexNavigationFile(SampleRinex(), data, error)) << error;
  // The same records, received by another station a little later: RTKLIB's
  // uniqnav() sorts by reception time and would keep both copies.
  carla::rpc::GnssNavigationData later = data;
  for (auto &eph : later.ephemerides) {
    eph.ttr += 30.0;
  }
  carla::rpc::GnssNavigationData merged = data;
  cg::MergeNavigationData(merged, later);
  EXPECT_EQ(merged.ephemerides.size(), data.ephemerides.size());
  // The earliest reception is kept.
  for (const auto &eph : merged.ephemerides) {
    const auto original = std::find_if(data.ephemerides.begin(), data.ephemerides.end(),
        [&](const auto &e) { return e.sat == eph.sat && e.toe == eph.toe && e.iode == eph.iode &&
                                    e.code == eph.code; });
    ASSERT_NE(original, data.ephemerides.end());
    EXPECT_DOUBLE_EQ(eph.ttr, original->ttr);
  }
}
