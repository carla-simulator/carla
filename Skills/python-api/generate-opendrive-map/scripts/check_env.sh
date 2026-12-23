#!/usr/bin/env bash
# Prerequisite checks for generate-opendrive-map. Read-only, no sudo.
# Exits non-zero only when the layout_dsl package, Python 3 or shapely is missing.
printf '\n\033[1;36m>> using skill: %s\033[0m\n' \
  "$(basename "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")"

set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/env.sh" >/dev/null

rc=0
if [ -f "${LAYOUT_DSL_DIR}/__init__.py" ]; then
  echo "PASS  layout_dsl package found: ${LAYOUT_DSL_DIR}"
else
  echo "FAIL  no layout_dsl package at ${LAYOUT_DSL_DIR} — export LAYOUT_DSL_DIR, or run from a ue58-dev checkout that has PythonAPI/util/layout_dsl"
  rc=1
fi

if "${PYTHON}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
  echo "PASS  ${PYTHON} is Python 3.9 or newer"
else
  echo "FAIL  ${PYTHON} is missing or older than Python 3.9 — set PYTHON"
  rc=1
fi

if "${PYTHON}" -c 'import shapely' 2>/dev/null; then
  echo "PASS  shapely importable (overlap and clearance checks available)"
else
  echo "FAIL  cannot import shapely — without it overlapping roads go unreported: ${PYTHON} -m pip install shapely"
  rc=1
fi

if "${PYTHON}" -c 'import matplotlib' 2>/dev/null; then
  echo "PASS  matplotlib importable (--png pictures available)"
else
  echo "WARN  cannot import matplotlib — maps still compile, but --png is skipped: ${PYTHON} -m pip install matplotlib"
fi

if "${PYTHON}" -c 'import carla' 2>/dev/null; then
  echo "PASS  carla module importable (each map is also loaded by CARLA's parser)"
else
  echo "WARN  cannot import carla — maps still compile, but CARLA's parser does not check them; see install-python-api"
fi

if [ "${rc}" -eq 0 ]; then
  echo; echo "prerequisites OK — hard blockers clear"
else
  echo; echo "prerequisites BLOCKED — resolve FAIL lines above"
fi
exit "${rc}"
