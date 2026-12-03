// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/Rinex.h"

#include "carla/gnss/detail/Rtklib.h"

#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <random>
#include <set>
#include <sstream>
#include <tuple>
#include <vector>

namespace carla {
namespace gnss {

  namespace {

    /// Constellations kept: the ones with Keplerian broadcast orbits.
    constexpr const char *kSystems = "-SYS=GEJC";

    /// Frees the records RTKLIB's reader allocated in a nav_t.
    class RecordsOf {
    public:

      explicit RecordsOf(nav_t &nav) : _nav(nav) {}

      ~RecordsOf() {
        freenav(&_nav, 0xFF);
      }

      RecordsOf(const RecordsOf &) = delete;
      RecordsOf &operator=(const RecordsOf &) = delete;

    private:

      nav_t &_nav;
    };

    std::vector<std::string> Lines(const std::string &text) {
      std::vector<std::string> lines;
      std::istringstream stream(text);
      std::string line;
      while (std::getline(stream, line)) {
        if (!line.empty() && line.back() == '\r') {
          line.pop_back();
        }
        lines.push_back(std::move(line));
      }
      return lines;
    }

    bool HasLabel(const std::string &line, const char *label) {
      return line.size() > 60u && line.compare(60u, std::strlen(label), label) == 0;
    }

    /// A Fortran D19.12 field; false when blank or unreadable.
    bool Number(const std::string &line, size_t begin, double &value) {
      if (begin >= line.size()) {
        return false;
      }
      std::string field = line.substr(begin, 19u);
      for (char &c : field) {
        if (c == 'D' || c == 'd') {
          c = 'E';
        }
      }
      char *end = nullptr;
      value = std::strtod(field.c_str(), &end);
      return end != field.c_str();
    }

    /// Whether a RINEX 4 message type has the legacy record layout.
    bool IsLegacyMessage(char system, const std::string &message) {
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

    /// RINEX 4 wraps every record of a navigation file in a "> EPH", "> STO",
    /// "> ION" or "> EOP" line, which RTKLIB's reader (2.5.1, and its master
    /// so far) does not know. The legacy messages keep the record lines of
    /// RINEX 3, so the text RTKLIB reads keeps those (GPS/QZSS LNAV, Galileo
    /// I/NAV and F/NAV, BeiDou D1/D2) untouched and drops every other record.
    /// The GPS Klobuchar coefficients, in "> ION G<nn> LNAV" records (the
    /// field after ION is the transmitting satellite) RTKLIB cannot see, are
    /// read into @a out.
    std::string LegacyRecords(
        const std::vector<std::string> &lines,
        size_t body,
        rpc::GnssNavigationData &out) {
      std::string text;
      for (size_t i = 0; i < body; ++i) {
        text += lines[i];
        text += '\n';
      }
      bool keep = false;
      for (size_t i = body; i < lines.size(); ++i) {
        const std::string &line = lines[i];
        if (line.empty() || line[0] != '>') {
          if (keep) {
            text += line;
            text += '\n';
          }
          continue;
        }
        std::istringstream fields(line.substr(1u));
        std::string record, id, message;
        fields >> record >> id >> message;
        keep = record == "EPH" && !id.empty() && IsLegacyMessage(id[0], message);
        if (record == "ION" && !id.empty() && id[0] == 'G' && message == "LNAV" &&
            i + 3u < lines.size()) {
          // alpha0-2 after the epoch; alpha3, beta0-2; beta3.
          double v[8];
          const bool ok =
              Number(lines[i + 1], 23u, v[0]) && Number(lines[i + 1], 42u, v[1]) &&
              Number(lines[i + 1], 61u, v[2]) && Number(lines[i + 2], 4u, v[3]) &&
              Number(lines[i + 2], 23u, v[4]) && Number(lines[i + 2], 42u, v[5]) &&
              Number(lines[i + 2], 61u, v[6]) && Number(lines[i + 3], 4u, v[7]);
          if (ok) {
            out.has_klobuchar = true;
            for (size_t k = 0; k < 4u; ++k) {
              out.klobuchar_alpha[k] = v[k];
              out.klobuchar_beta[k] = v[4u + k];
            }
          }
        }
      }
      return text;
    }

    /// A file in the temporary directory, removed with the object: RTKLIB
    /// reads files only.
    class TemporaryFile {
    public:

      explicit TemporaryFile(const std::string &content) {
        std::error_code ec;
        const auto directory = std::filesystem::temp_directory_path(ec);
        if (ec) {
          return;
        }
        std::random_device random;
        std::ostringstream name;
        name << "carla-rinex-" << std::hex << random() << random() << ".rnx";
        _path = directory / name.str();
        std::ofstream file(_path, std::ios::binary);
        file << content;
        file.close();
        _ok = !file.fail();
      }

      ~TemporaryFile() {
        if (!_path.empty()) {
          std::error_code ec;
          std::filesystem::remove(_path, ec);
        }
      }

      TemporaryFile(const TemporaryFile &) = delete;
      TemporaryFile &operator=(const TemporaryFile &) = delete;

      bool Ok() const {
        return _ok;
      }

      std::string Path() const {
        return _path.string();
      }

    private:

      std::filesystem::path _path;

      bool _ok = false;
    };

  } // namespace

  bool ParseRinexNavigation(
      const std::string &text,
      rpc::GnssNavigationData &out,
      std::string &error) {
    const std::vector<std::string> lines = Lines(text);
    double version = 0.0;
    char type = ' ';
    size_t body = 0u;
    for (size_t i = 0; i < lines.size(); ++i) {
      if (HasLabel(lines[i], "RINEX VERSION / TYPE")) {
        version = std::atof(lines[i].substr(0u, 9u).c_str());
        type = lines[i].size() > 20u ? lines[i][20] : ' ';
      } else if (HasLabel(lines[i], "END OF HEADER")) {
        body = i + 1u;
        break;
      }
    }
    if (body == 0u || version <= 0.0) {
      error = "not a RINEX file (no RINEX VERSION / TYPE or END OF HEADER)";
      return false;
    }
    if (type != 'N') {
      error = "not a RINEX navigation file (file type '" + std::string(1u, type) + "')";
      return false;
    }

    rpc::GnssNavigationData data;
    const TemporaryFile file(version >= 4.0 ? LegacyRecords(lines, body, data) : text);
    if (!file.Ok()) {
      error = "cannot write a temporary file for RTKLIB's RINEX reader";
      return false;
    }
    const detail::NavPtr nav = detail::NewNav();
    const RecordsOf records(*nav);
    // readrnx() returns -1 only when out of memory, and 0 both when it cannot
    // open or read the file and when the body holds no record it kept: the
    // contents decide below.
    if (readrnx(file.Path().c_str(), 0, kSystems, nullptr, nav.get(), nullptr) < 0) {
      error = "RTKLIB could not read the RINEX navigation file";
      return false;
    }

    // utc_gps = {A0, A1, tot, WNt, dt_LS, ...}.
    if (nav->utc_gps[4] != 0.0) {
      data.leap_seconds = static_cast<int32_t>(nav->utc_gps[4]);
    }
    if (!data.has_klobuchar && (nav->ion_gps[0] != 0.0 || nav->ion_gps[4] != 0.0)) {
      data.has_klobuchar = true;
      for (size_t k = 0; k < 4u; ++k) {
        data.klobuchar_alpha[k] = nav->ion_gps[k];
        data.klobuchar_beta[k] = nav->ion_gps[4u + k];
      }
    }
    for (int i = 0; i < nav->n; ++i) {
      rpc::GnssEphemeris record;
      if (detail::FromRtklib(nav->eph[i], record)) {
        data.ephemerides.push_back(std::move(record));
      }
    }
    // A file with only its ionosphere header is still worth reading;
    // nothing at all means RTKLIB failed or every record was skipped.
    if (data.ephemerides.empty() && !data.has_klobuchar) {
      error = "RTKLIB read no GPS (LNAV), Galileo (I/NAV, F/NAV), QZSS (LNAV) or "
          "BeiDou (D1/D2) ephemeris from the RINEX navigation file";
      return false;
    }
    MergeNavigationData(out, data);
    return true;
  }

  bool ReadRinexNavigationFile(
      const std::string &path,
      rpc::GnssNavigationData &out,
      std::string &error) {
    std::ifstream file(path, std::ios::binary);
    if (!file) {
      error = "cannot open RINEX navigation file: " + path;
      return false;
    }
    std::ostringstream text;
    text << file.rdbuf();
    if (!ParseRinexNavigation(text.str(), out, error)) {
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
    // One record per satellite, toe and IODE (for Galileo, one per I/NAV and
    // F/NAV clock), as RTKLIB's uniqnav() intends. uniqnav() itself sorts by
    // transmission time first and compares neighbours only, so the same
    // record received at another time (overlapping or multi-station files)
    // would be kept twice: compare every pair of keys instead, keeping the
    // earliest transmission.
    std::vector<rpc::GnssEphemeris> records;
    records.reserve(into.ephemerides.size() + from.ephemerides.size());
    const std::vector<rpc::GnssEphemeris> *sources[] = {&into.ephemerides, &from.ephemerides};
    for (const auto *source : sources) {
      for (const auto &record : *source) {
        eph_t eph;
        if (detail::ToRtklib(record, eph)) {
          records.push_back(record);
        }
      }
    }
    // Galileo F/NAV (bit 8) or E5a (bit 1) data source, as uniqeph() tells
    // the two clocks apart.
    const auto clock_set = [](const rpc::GnssEphemeris &eph) {
      return eph.System() == 'E' && (eph.code & ((1 << 8) | (1 << 1))) != 0 ? 1 : 0;
    };
    std::stable_sort(records.begin(), records.end(),
        [&](const rpc::GnssEphemeris &a, const rpc::GnssEphemeris &b) {
          if (a.ttr != b.ttr) return a.ttr < b.ttr;
          if (a.toe != b.toe) return a.toe < b.toe;
          if (a.sat != b.sat) return a.sat < b.sat;
          return clock_set(a) < clock_set(b);
        });
    std::set<std::tuple<std::string, double, int32_t, int>> seen;
    into.ephemerides.clear();
    for (auto &record : records) {
      if (seen.emplace(record.sat, record.toe, record.iode, clock_set(record)).second) {
        into.ephemerides.push_back(std::move(record));
      }
    }
  }

} // namespace gnss
} // namespace carla
