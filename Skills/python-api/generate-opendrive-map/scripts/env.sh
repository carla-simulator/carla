#!/usr/bin/env bash
# Environment for the generate-opendrive-map skill. Source before its other scripts.
# Compiling a map needs only Python; the CARLA parse check also imports carla.

# Sets no shell options: this file is sourced.

# Paths the install skills recorded, for keys with no value yet; an exported variable still wins.
. "$(dirname "${BASH_SOURCE[0]}")/../../../_common/env_common.sh"

export PYTHON="${PYTHON:-python3}"

# The compiler is the layout_dsl package in PythonAPI/util. Prefer the one that
# ships with this skill, so both match; an exported LAYOUT_DSL_DIR wins.
_skill_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
if [ -z "${LAYOUT_DSL_DIR:-}" ]; then
  for _root in "${_skill_root}" "${CARLA_UE58_ROOT:-}" "${CARLA_ROOT:-}" "${PWD}"; do
    if [ -n "${_root}" ] && [ -f "${_root}/PythonAPI/util/layout_dsl/__init__.py" ]; then
      LAYOUT_DSL_DIR="${_root}/PythonAPI/util/layout_dsl"
      break
    fi
  done
fi
export LAYOUT_DSL_DIR="${LAYOUT_DSL_DIR:-${_skill_root}/PythonAPI/util/layout_dsl}"

echo "[env] LAYOUT_DSL_DIR = ${LAYOUT_DSL_DIR}"
echo "[env] PYTHON         = ${PYTHON}"
