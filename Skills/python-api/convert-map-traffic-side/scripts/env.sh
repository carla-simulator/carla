#!/usr/bin/env bash
# Environment for the convert-map-traffic-side skill. Source before its other scripts.
# The conversion needs only Python; the checks also import carla, and the live check needs a server.

# Sets no shell options: this file is sourced.

# Paths the install skills recorded, for keys with no value yet; an exported variable still wins.
. "$(dirname "${BASH_SOURCE[0]}")/../../../_common/env_common.sh"

export CARLA_HOST="${CARLA_HOST:-127.0.0.1}"
export CARLA_PORT="${CARLA_PORT:-2000}"
export PYTHON="${PYTHON:-python3}"

# Prefer the converter that ships with this skill, so both match; an exported CONVERTER wins.
_skill_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
if [ -z "${CONVERTER:-}" ]; then
  for _root in "${_skill_root}" "${CARLA_UE58_ROOT:-}" "${CARLA_ROOT:-}" "${PWD}"; do
    if [ -n "${_root}" ] && [ -f "${_root}/PythonAPI/util/convert_xodr_traffic_side.py" ]; then
      CONVERTER="${_root}/PythonAPI/util/convert_xodr_traffic_side.py"
      break
    fi
  done
fi
export CONVERTER="${CONVERTER:-${_skill_root}/PythonAPI/util/convert_xodr_traffic_side.py}"

echo "[env] CONVERTER       = ${CONVERTER}"
echo "[env] PYTHON          = ${PYTHON}"
echo "[env] CARLA_HOST:PORT = ${CARLA_HOST}:${CARLA_PORT} (live check only)"
