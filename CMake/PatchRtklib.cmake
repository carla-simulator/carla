#[[

  Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
  de Barcelona (UAB).

  This work is licensed under the terms of the MIT license.
  For a copy, see <https://opensource.org/licenses/MIT>.

]]

# RTKLIB 2.5.1 numbers BeiDou satellites up to PRN 50. BDS-3 broadcasts up to
# PRN 63 (the GEO satellites C59-C62 among them), so raise the limit; the
# satellite tables are sized from it. Idempotent.
set (RTKLIB_HEADER "${RTKLIB_SOURCE_DIR}/src/rtklib.h")
file (READ "${RTKLIB_HEADER}" RTKLIB_HEADER_CONTENT)
string (REGEX REPLACE
  "#define MAXPRNCMP[ \t]+50[ \t]"
  "#define MAXPRNCMP   63 "
  PATCHED_RTKLIB_HEADER_CONTENT "${RTKLIB_HEADER_CONTENT}")

if (NOT PATCHED_RTKLIB_HEADER_CONTENT MATCHES "#define MAXPRNCMP[ \t]+63[ \t]")
  message (FATAL_ERROR "Unable to raise RTKLIB's BeiDou PRN limit (MAXPRNCMP)")
endif ()

if (NOT PATCHED_RTKLIB_HEADER_CONTENT STREQUAL RTKLIB_HEADER_CONTENT)
  file (WRITE "${RTKLIB_HEADER}" "${PATCHED_RTKLIB_HEADER_CONTENT}")
endif ()
