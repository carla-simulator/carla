// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/Rinex.h"

#include "carla/gnss/Time.h"

#include <cctype>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <limits>
#include <set>
#include <sstream>
#include <tuple>
#include <vector>

namespace carla {
namespace gnss {

  namespace {

    constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();

    std::string Field(const std::string &line, size_t begin, size_t width) {
      if (begin >= line.size()) {
        return {};
      }
      return line.substr(begin, width);
    }

    std::string Trim(const std::string &text) {
      size_t b = 0, e = text.size();
      while (b < e && std::isspace(static_cast<unsigned char>(text[b]))) ++b;
      while (e > b && std::isspace(static_cast<unsigned char>(text[e - 1]))) --e;
      return text.substr(b, e - b);
    }

    /// A Fortran D19.12 / D12.4 field; NaN when blank or unreadable.
    double RinexFloat(const std::string &field) {
      std::string text = Trim(field);
      if (text.empty()) {
        return kNaN;
      }
      for (char &c : text) {
        if (c == 'D' || c == 'd') {
          c = 'E';
        }
      }
      char *end = nullptr;
      const double value = std::strtod(text.c_str(), &end);
      return (end == text.c_str()) ? kNaN : value;
    }

    bool IsRecordStart(const std::string &line) {
      return line.size() >= 3 &&
          std::isupper(static_cast<unsigned char>(line[0])) &&
          (line[1] == ' ' || std::isdigit(static_cast<unsigned char>(line[1]))) &&
          std::isdigit(static_cast<unsigned char>(line[2]));
    }

    bool IsKeplerSystem(char system) {
      return system == 'G' || system == 'E' || system == 'J' || system == 'C';
    }

    /// RINEX 4 message types carrying the legacy Keplerian record layout.
    bool IsKeplerMessage(char system, const std::string &message) {
      switch (system) {
        case 'G':
        case 'J':
          return message == "LNAV";
        case 'E':
          return message == "INAV" || message == "FNAV";
        case 'C':
          return message == "D1" || message == "D2";
        default:
          return false;
      }
    }

    /// "yyyy mm dd hh mm ss" starting at @a begin.
    bool ParseEpoch(const std::string &line, size_t begin, double &seconds) {
      std::istringstream stream(Field(line, begin, 19));
      double y, mo, d, h, mi, s;
      if (!(stream >> y >> mo >> d >> h >> mi >> s)) {
        return false;
      }
      seconds = CalendarToGnssSeconds(
          static_cast<int>(y), static_cast<int>(mo), static_cast<int>(d),
          static_cast<int>(h), static_cast<int>(mi), s);
      return true;
    }

    bool ParseEphemeris(
        const std::string &first,
        const std::vector<std::string> &continuation,
        rpc::GnssEphemeris &eph) {
      if (continuation.size() < 6) {
        return false;
      }
      eph.sat = first.substr(0, 3);
      if (eph.sat[1] == ' ') {
        eph.sat[1] = '0';
      }
      if (!ParseEpoch(first, 4, eph.toc)) {
        return false;
      }
      eph.af0 = RinexFloat(Field(first, 23, 19));
      eph.af1 = RinexFloat(Field(first, 42, 19));
      eph.af2 = RinexFloat(Field(first, 61, 19));
      std::vector<double> orbit;
      for (size_t i = 0; i < 7; ++i) {
        for (size_t j = 0; j < 4; ++j) {
          orbit.push_back(i < continuation.size()
              ? RinexFloat(Field(continuation[i], 4 + 19 * j, 19))
              : kNaN);
        }
      }
      double *fields[] = {
          &eph.iode, &eph.crs, &eph.delta_n, &eph.m0,
          &eph.cuc, &eph.ecc, &eph.cus, &eph.sqrt_a,
          &eph.toe, &eph.cic, &eph.omega0, &eph.cis,
          &eph.i0, &eph.crc, &eph.omega, &eph.omega_dot,
          &eph.idot};
      for (size_t i = 0; i < 17; ++i) {
        *fields[i] = orbit[i];
      }
      auto value = [](double v) { return std::isnan(v) ? 0.0 : v; };
      // Line 5: IDOT, codes on L2 / data sources, week. Line 6: accuracy,
      // health, then GPS/QZSS TGD and IODC, Galileo BGD E5a/E1 and E5b/E1,
      // BeiDou TGD1 and TGD2. Line 7: transmission time, then the BeiDou
      // AODC.
      eph.codes = value(orbit[17]);
      eph.week = orbit[18];
      eph.accuracy = value(orbit[20]);
      eph.health = value(orbit[21]);
      eph.tgd = value(orbit[22]);
      const char system = eph.System();
      if (system == 'G' || system == 'J') {
        eph.iodc = value(orbit[23]);
      } else {
        eph.tgd2 = value(orbit[23]);
        if (system == 'C') {
          eph.iodc = value(orbit[25]);
        }
      }
      if (std::isnan(eph.af0)) eph.af0 = 0.0;
      if (std::isnan(eph.af1)) eph.af1 = 0.0;
      if (std::isnan(eph.af2)) eph.af2 = 0.0;
      for (size_t i = 0; i < 17; ++i) {
        if (std::isnan(*fields[i])) {
          return false;
        }
      }
      return !std::isnan(eph.week) && eph.sqrt_a > 0.0;
    }

    /// Klobuchar alpha/beta from a RINEX 4 "> ION G LNAV" record.
    bool ParseIonRecord(const std::vector<std::string> &lines, rpc::GnssNavigationData &out) {
      if (lines.size() < 3) {
        return false;
      }
      std::vector<double> values;
      for (size_t j = 0; j < 3; ++j) {
        values.push_back(RinexFloat(Field(lines[0], 23 + 19 * j, 19)));
      }
      for (size_t i = 1; i < 3; ++i) {
        for (size_t j = 0; j < 4; ++j) {
          values.push_back(RinexFloat(Field(lines[i], 4 + 19 * j, 19)));
        }
      }
      for (size_t i = 0; i < 8; ++i) {
        if (std::isnan(values[i])) {
          return false;
        }
      }
      for (size_t i = 0; i < 4; ++i) {
        out.klobuchar_alpha[i] = values[i];
        out.klobuchar_beta[i] = values[4 + i];
      }
      out.has_klobuchar = true;
      return true;
    }

    std::vector<std::string> SplitLines(const std::string &text) {
      std::vector<std::string> lines;
      std::string line;
      std::istringstream stream(text);
      while (std::getline(stream, line)) {
        if (!line.empty() && line.back() == '\r') {
          line.pop_back();
        }
        lines.push_back(line);
      }
      return lines;
    }

  } // namespace

  bool ParseRinexNavigation(
      const std::string &text,
      rpc::GnssNavigationData &out,
      std::string &error) {
    const std::vector<std::string> lines = SplitLines(text);

    // -- Header ---------------------------------------------------------------
    double version = 0.0;
    bool header_done = false;
    size_t body = 0;
    bool has_gps_alpha = false, has_gps_beta = false;
    bool has_qzs_alpha = false, has_qzs_beta = false;
    std::array<double, 4> gps_alpha{}, gps_beta{}, qzs_alpha{}, qzs_beta{};
    for (size_t index = 0; index < lines.size(); ++index) {
      const std::string &line = lines[index];
      const std::string label = Trim(Field(line, 60, 20));
      if (label == "RINEX VERSION / TYPE") {
        version = RinexFloat(Field(line, 0, 9));
        const std::string type = Trim(Field(line, 20, 1));
        if (type != "N") {
          error = "not a RINEX navigation file (file type '" + type + "')";
          return false;
        }
      } else if (label == "LEAP SECONDS") {
        std::istringstream stream(Field(line, 0, 6));
        int leap = 0;
        if (stream >> leap) {
          out.leap_seconds = leap;
        }
      } else if (label == "IONOSPHERIC CORR") {
        const std::string kind = Field(line, 0, 4);
        std::array<double, 4> values;
        bool ok = true;
        for (size_t i = 0; i < 4; ++i) {
          values[i] = RinexFloat(Field(line, 5 + 12 * i, 12));
          ok = ok && !std::isnan(values[i]);
        }
        if (!ok) {
          continue;
        }
        if (kind == "GPSA") { gps_alpha = values; has_gps_alpha = true; }
        else if (kind == "GPSB") { gps_beta = values; has_gps_beta = true; }
        else if (kind == "QZSA") { qzs_alpha = values; has_qzs_alpha = true; }
        else if (kind == "QZSB") { qzs_beta = values; has_qzs_beta = true; }
      } else if (label == "END OF HEADER") {
        header_done = true;
        body = index + 1;
        break;
      }
    }
    if (!header_done) {
      error = "no END OF HEADER: not a RINEX file";
      return false;
    }
    if (std::isnan(version) || version < 3.0) {
      error = "RINEX navigation files before version 3 are not supported; use RINEX 3 or 4";
      return false;
    }
    if (has_gps_alpha && has_gps_beta) {
      out.klobuchar_alpha = gps_alpha;
      out.klobuchar_beta = gps_beta;
      out.has_klobuchar = true;
    } else if (has_qzs_alpha && has_qzs_beta) {
      out.klobuchar_alpha = qzs_alpha;
      out.klobuchar_beta = qzs_beta;
      out.has_klobuchar = true;
    }

    // -- Body -----------------------------------------------------------------
    enum class Kind { None, Ephemeris, Ion, Skip };
    Kind kind = Kind::None;
    std::string message;
    std::string first;
    std::vector<std::string> continuation;
    std::vector<std::string> ion_lines;
    const bool rinex4 = version >= 4.0;

    auto flush = [&]() {
      if (kind == Kind::Ephemeris && !first.empty()) {
        const char system = first[0];
        if (IsKeplerSystem(system) && (!rinex4 || IsKeplerMessage(system, message))) {
          rpc::GnssEphemeris eph;
          if (ParseEphemeris(first, continuation, eph)) {
            out.ephemerides.push_back(std::move(eph));
          }
        }
      } else if (kind == Kind::Ion && !ion_lines.empty()) {
        ParseIonRecord(ion_lines, out);
      }
      first.clear();
      continuation.clear();
      ion_lines.clear();
    };

    for (size_t index = body; index < lines.size(); ++index) {
      const std::string &line = lines[index];
      if (Trim(line).empty()) {
        continue;
      }
      if (line[0] == '>') {
        flush();
        std::istringstream stream(line.substr(1));
        std::string record_type, sat;
        stream >> record_type >> sat >> message;
        if (record_type == "EPH") {
          kind = Kind::Ephemeris;
        } else if (record_type == "ION" && sat == "G" && message == "LNAV") {
          kind = Kind::Ion;
        } else {
          kind = Kind::Skip;
        }
        continue;
      }
      if (kind == Kind::Ion) {
        ion_lines.push_back(line);
        continue;
      }
      if (kind == Kind::Skip) {
        continue;
      }
      if (IsRecordStart(line)) {
        if (!rinex4) {
          flush();
          kind = Kind::Ephemeris;
        } else if (!first.empty()) {
          flush();
          kind = Kind::Skip;  // A second record under one '>' line.
          continue;
        }
        first = line;
      } else if (!first.empty() && line.compare(0, 4, "    ") == 0) {
        continuation.push_back(line);
      }
    }
    flush();
    return true;
  }

  bool ReadRinexNavigationFile(
      const std::string &path,
      rpc::GnssNavigationData &out,
      std::string &error) {
    std::ifstream file(path, std::ios::binary);
    if (!file) {
      error = "cannot open RINEX navigation file '" + path + "'";
      return false;
    }
    std::ostringstream content;
    content << file.rdbuf();
    if (!ParseRinexNavigation(content.str(), out, error)) {
      error = path + ": " + error;
      return false;
    }
    return true;
  }

  void MergeNavigationData(rpc::GnssNavigationData &into, const rpc::GnssNavigationData &from) {
    if (from.leap_seconds >= 0) {
      into.leap_seconds = from.leap_seconds;
    }
    if (from.has_klobuchar) {
      into.has_klobuchar = true;
      into.klobuchar_alpha = from.klobuchar_alpha;
      into.klobuchar_beta = from.klobuchar_beta;
    }
    std::set<std::tuple<std::string, double, double>> seen;
    for (const auto &eph : into.ephemerides) {
      seen.emplace(eph.sat, eph.ToeSeconds(), eph.iode);
    }
    for (const auto &eph : from.ephemerides) {
      if (seen.emplace(eph.sat, eph.ToeSeconds(), eph.iode).second) {
        into.ephemerides.push_back(eph);
      }
    }
  }

} // namespace gnss
} // namespace carla
