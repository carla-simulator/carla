#!/usr/bin/env bash
# Converts an OpenDRIVE file to the opposite traffic side, then verifies the output.
# Usage: convert.sh INPUT.xodr [OUTPUT.xodr]   (default output: INPUT_LHT.xodr or INPUT_RHT.xodr)
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ $# -lt 1 ] || [ ! -f "$1" ]; then
  echo "usage: convert.sh INPUT.xodr [OUTPUT.xodr]  (input not found: ${1:-<none>})" >&2
  exit 2
fi
INPUT="$1"

if [ "${SKIP_PREFLIGHT:-0}" != "1" ]; then
  out="$(bash "${HERE}/check_env.sh" 2>&1)"; prc=$?
  echo "${out}" | grep -E '^(WARN|FAIL)|prerequisites' || true
  [ "${prc}" -ne 0 ] && exit 7
fi
# shellcheck disable=SC1091
source "${HERE}/env.sh" >/dev/null

# Name the output after the rule the input does not have.
if [ $# -ge 2 ]; then
  OUTPUT="$2"
elif grep -q 'rule="LHT"' "${INPUT}"; then
  OUTPUT="${INPUT%.xodr}_RHT.xodr"
else
  OUTPUT="${INPUT%.xodr}_LHT.xodr"
fi

"${PYTHON}" "${CONVERTER}" "${INPUT}" "${OUTPUT}" || exit 1
echo
"${PYTHON}" "${HERE}/verify.py" "${INPUT}" "${OUTPUT}"
