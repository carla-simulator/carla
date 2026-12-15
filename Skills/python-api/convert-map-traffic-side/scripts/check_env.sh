#!/usr/bin/env bash
# Prerequisite checks for convert-map-traffic-side. Read-only, no sudo.
# Exits non-zero only when the converter or a Python 3 interpreter is missing.
printf '\n\033[1;36m>> using skill: %s\033[0m\n' \
  "$(basename "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")"

set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/env.sh" >/dev/null

rc=0
if [ -f "${CONVERTER}" ]; then
  echo "PASS  converter found: ${CONVERTER}"
else
  echo "FAIL  no converter at ${CONVERTER} — export CONVERTER, or run from a ue58-dev checkout that has PythonAPI/util/convert_xodr_traffic_side.py"
  rc=1
fi

if "${PYTHON}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' 2>/dev/null; then
  echo "PASS  ${PYTHON} is Python 3.6 or newer"
else
  echo "FAIL  ${PYTHON} is missing or older than Python 3.6 — set PYTHON"
  rc=1
fi

if "${PYTHON}" -c 'import carla' 2>/dev/null; then
  echo "PASS  carla module importable (signal check and live check available)"
else
  echo "WARN  cannot import carla — the conversion still runs, but the signal check is skipped; see install-python-api"
fi

if [ "${rc}" -eq 0 ]; then
  echo; echo "prerequisites OK — hard blockers clear"
else
  echo; echo "prerequisites BLOCKED — resolve FAIL lines above"
fi
exit "${rc}"
