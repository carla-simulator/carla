#!/usr/bin/env bash
# Builds a copy of a CARLA level, in the same traffic rule, whose stop, yield and speed-limit signs come from its
# OpenDRIVE file: preconvert_signs.py writes them into the file and lists the sign actors, which the copy loses.
# Load the copy on a server and compare it with the source level (regression/diagnose.sh, live_boxes.py) to check
# that the signs the server builds stand and act where the hand-placed ones did.
#
#   bash signs_level.sh SOURCE_MAP TARGET_MAP [--force] [--work DIR] [--dump DUMP_DIR]
#
#   --dump    reuse a dump_level.py dump of SOURCE_MAP instead of dumping it again
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/env.sh" >/dev/null
usage() { sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 2 ] || usage
SOURCE="$1"; TARGET="$2"; shift 2
FORCE=false; WORK=""; DUMP=""
while [ $# -gt 0 ]; do
  case "$1" in
    --force) FORCE=true ;;
    --work) WORK="$2"; shift ;;
    --dump) DUMP="$2"; shift ;;
    *) usage ;;
  esac
  shift
done
ROOT="${CARLA_UE58_ROOT:?CARLA_UE58_ROOT is not set}"
MAPS="${ROOT}/Unreal/CarlaUnreal/Content/Carla/Maps"
EDITOR="${CARLA_UNREAL_ENGINE_PATH:?CARLA_UNREAL_ENGINE_PATH is not set}/Engine/Binaries/Linux/UnrealEditor"
PROJECT="${ROOT}/Unreal/CarlaUnreal/CarlaUnreal.uproject"
UMAP="$(find "${MAPS}" -name "${SOURCE}.umap")"
[ "$(echo "${UMAP}" | grep -c .)" -eq 1 ] || { echo "error: want one level ${SOURCE}.umap under ${MAPS}" >&2; exit 1; }
DIR="$(dirname "${UMAP}")"; REL_DIR="${DIR#"${MAPS}"}"
SOURCE_LEVEL="/Game/Carla/Maps${REL_DIR}/${SOURCE}"; TARGET_LEVEL="/Game/Carla/Maps${REL_DIR}/${TARGET}"
SRC_XODR="${MAPS}/OpenDrive/${SOURCE}.xodr"; [ -f "${SRC_XODR}" ] || SRC_XODR="${DIR}/OpenDrive/${SOURCE}.xodr"
DST_XODR="$(dirname "${SRC_XODR}")/${TARGET}.xodr"
SRC_NAV="${MAPS}/Nav/${SOURCE}.bin"; [ -f "${SRC_NAV}" ] || SRC_NAV="${DIR}/Nav/${SOURCE}.bin"
WORK="${WORK:-$(mktemp -d "${TMPDIR:-/tmp}/signs-level-XXXXXX")}"; mkdir -p "${WORK}"
if [ "${FORCE}" = false ] && { [ -e "${DIR}/${TARGET}.umap" ] || [ -e "${DST_XODR}" ]; }; then
  echo "error: ${TARGET} already exists; pass --force to overwrite it" >&2; exit 1
fi
run_editor() {
  local script="$1" job="$2" out="$3" log="$4"
  mkdir -p "${out}"; : > "${out}/error.txt"
  LHT_JOB="${job}" timeout 3600 "${EDITOR}" "${PROJECT}" -run=pythonscript -Script="${HERE}/editor/${script}" \
    -unattended -nullrhi -stdout >"${log}" 2>&1 || true
  if [ -s "${out}/error.txt" ]; then echo "error: ${script} failed:" >&2; cat "${out}/error.txt" >&2; exit 1; fi
}

if [ -z "${DUMP}" ]; then
  echo "== 1/4 dump ${SOURCE}"
  DUMP="${WORK}/source"
  printf '{"level": "%s", "out": "%s"}\n' "${SOURCE_LEVEL}" "${DUMP}" > "${WORK}/dump_source.json"
  run_editor dump_level.py "${WORK}/dump_source.json" "${DUMP}" "${WORK}/dump_source.log"
fi
[ -s "${DUMP}/level.json" ] || { echo "error: no dump in ${DUMP}" >&2; exit 1; }
echo "== 2/4 move the signs into the OpenDRIVE file"
"${PYTHON}" -B "${HERE}/preconvert_signs.py" --dump "${DUMP}" --xodr "${SRC_XODR}" --out "${WORK}/signs" \
  --target-level "${TARGET_LEVEL}" --carla-root "${ROOT}"
echo "== 3/4 copy the level without its sign actors (headless editor)"
cp "${WORK}/signs/signs.xodr" "${DST_XODR}"
[ -f "${SRC_NAV}" ] && cp "${SRC_NAV}" "$(dirname "${SRC_NAV}")/${TARGET}.bin"
printf '{"plan": "%s", "out": "%s", "force": %s}\n' "${WORK}/signs/plan.json" "${WORK}/apply" "${FORCE}" \
  > "${WORK}/apply.json"
run_editor apply_plan.py "${WORK}/apply.json" "${WORK}/apply" "${WORK}/apply.log"
[ -s "${WORK}/apply/apply.json" ] || { echo "error: apply wrote nothing; see ${WORK}/apply.log" >&2; exit 1; }
echo "== 4/4 verify ${TARGET}"
printf '{"level": "%s", "out": "%s"}\n' "${TARGET_LEVEL}" "${WORK}/target" > "${WORK}/dump_target.json"
run_editor dump_level.py "${WORK}/dump_target.json" "${WORK}/target" "${WORK}/dump_target.log"
"${PYTHON}" - "${WORK}/signs/plan.json" "${DUMP}/level.json" "${WORK}/target/level.json" <<'PY'
import json, sys
plan, source, target = (json.load(open(p, encoding='utf-8')) for p in sys.argv[1:])
doomed = set(plan['delete'])
left = sorted(a['name'] for a in target['actors'] if a['name'] in doomed)
kept = {a['name'] for a in source['actors']} - doomed
lost = sorted(kept - {a['name'] for a in target['actors']})
print(f"{'PASS' if not left else 'FAIL'}  {len(doomed) - len(left)} of {len(doomed)} sign actors deleted"
      + (f'; still there: {left[:10]}' if left else ''))
# Duplicating a level renames child actors and can drop its directional light; convert_level.sh's copies lose
# the same ones, so this only warns.
print(f"{'PASS' if not lost else 'WARN'}  every other actor kept" + (f'; not found: {lost[:10]}' if lost else ''))
sys.exit(1 if left else 0)
PY
echo "written ${DIR}/${TARGET}.umap, ${DST_XODR}; work files in ${WORK}"
