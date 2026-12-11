#!/usr/bin/env bash
# Adds to a level's OpenDRIVE file the stop, yield and speed-limit signals its sign actors stand for but the file
# lacks, so that CARLA ties the actors to them and builds their trigger boxes. convert_level.sh runs the same step
# on a copy; this runs it alone.
#
#   bash add_missing_signals.sh MAP (--out FILE | --in-place) [--work DIR]
#
#   MAP          map name under Content/Carla/Maps, e.g. Town04_Opt
#   --out FILE   write the completed OpenDRIVE file there
#   --in-place   replace the map's own OpenDRIVE file; the original is kept in the work directory
#   --work DIR   where the level dump, the report (signals.md) and the backup go (default: a new temp directory)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/env.sh" >/dev/null

usage() { sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] || usage
MAP="$1"; shift
OUT=""; IN_PLACE=0; WORK=""
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift ;;
    --in-place) IN_PLACE=1 ;;
    --work) WORK="$2"; shift ;;
    *) usage ;;
  esac
  shift
done
{ [ -n "${OUT}" ] && [ "${IN_PLACE}" -eq 0 ]; } || { [ -z "${OUT}" ] && [ "${IN_PLACE}" -eq 1 ]; } || usage

ROOT="${CARLA_UE58_ROOT:?CARLA_UE58_ROOT is not set}"
MAPS="${ROOT}/Unreal/CarlaUnreal/Content/Carla/Maps"
EDITOR="${CARLA_UNREAL_ENGINE_PATH:?CARLA_UNREAL_ENGINE_PATH is not set}/Engine/Binaries/Linux/UnrealEditor"
PROJECT="${ROOT}/Unreal/CarlaUnreal/CarlaUnreal.uproject"
UMAP="$(find "${MAPS}" -name "${MAP}.umap")"
[ "$(echo "${UMAP}" | grep -c .)" -eq 1 ] || { echo "error: expected one level ${MAP}.umap under ${MAPS}" >&2; exit 1; }
DIR="$(dirname "${UMAP}")"
LEVEL="/Game/Carla/Maps${DIR#"${MAPS}"}/${MAP}"
XODR="${MAPS}/OpenDrive/${MAP}.xodr"
[ -f "${XODR}" ] || XODR="${DIR}/OpenDrive/${MAP}.xodr"
[ -f "${XODR}" ] || { echo "error: no OpenDRIVE file ${MAP}.xodr" >&2; exit 1; }
WORK="${WORK:-$(mktemp -d "${TMPDIR:-/tmp}/add-signals-XXXXXX")}"
mkdir -p "${WORK}/source"

echo "== 1/2 dump ${MAP} (headless editor)"
printf '{"level": "%s", "out": "%s"}\n' "${LEVEL}" "${WORK}/source" > "${WORK}/dump_source.json"
: > "${WORK}/source/error.txt"
LHT_JOB="${WORK}/dump_source.json" timeout 3600 "${EDITOR}" "${PROJECT}" -run=pythonscript \
  -Script="${HERE}/editor/dump_level.py" -unattended -nullrhi -stdout > "${WORK}/dump_source.log" 2>&1 || true
if [ -s "${WORK}/source/error.txt" ] || [ ! -s "${WORK}/source/level.json" ]; then
  echo "error: the dump failed; see ${WORK}/dump_source.log" >&2; cat "${WORK}/source/error.txt" >&2; exit 1
fi

echo "== 2/2 add the missing signals"
if [ "${IN_PLACE}" -eq 1 ]; then
  cp "${XODR}" "${WORK}/${MAP}.orig.xodr"
  OUT="${XODR}"
  echo "original kept in ${WORK}/${MAP}.orig.xodr"
fi
"${PYTHON}" -B "${HERE}/add_missing_signals.py" --dump "${WORK}/source" --xodr "${XODR}" --out "${OUT}" \
  --report "${WORK}/signals.md" --carla-root "${ROOT}"
echo "report: ${WORK}/signals.md"
