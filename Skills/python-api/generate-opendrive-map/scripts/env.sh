#!/usr/bin/env bash
# Environment for the generate-opendrive-map skill. Source before its other scripts.
# Compiling a map needs only Python; the CARLA parse check also imports carla.

# Sets no shell options: this file is sourced.

# Paths the install skills recorded, for keys with no value yet; an exported variable still wins.
. "$(dirname "${BASH_SOURCE[0]}")/../../../_common/env_common.sh"

export PYTHON="${PYTHON:-python3}"

echo "[env] PYTHON = ${PYTHON}"
