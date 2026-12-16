#!/usr/bin/env bash
# Builds the opposite-traffic copy of a CARLA level: dumps the level, adds the signals its signs lack to a copy
# of its OpenDRIVE file, converts that file, plans the edits, and (unless --dry-run) applies them in a headless
# editor and verifies the result.
#
#   bash convert_level.sh SOURCE_MAP TARGET_MAP [--dry-run] [--force] [--map-defaults] [--keep-signals]
#                         [--boxes auto|xodr|mirror] [--signs mirror|xodr] [--suffix S]
#                         [--xodr EDITED.xodr --ops OPS.json] [--work DIR] [--from STEP]
#
#   SOURCE_MAP / TARGET_MAP   map names under Content/Carla/Maps, e.g. Town10HD_Opt Town10HD_Opt_LHT; the new
#                             level goes next to the source one (World Partition maps sit in a folder of their own)
#   --dry-run                 stop after the plan: report.md and plan.json, nothing in the project changes
#   --force                   overwrite an existing TARGET_MAP and its marking meshes
#   --map-defaults            also copy the source map's entry in Config/Weather/MapDefaults.json
#   --keep-signals            convert the OpenDRIVE file as it is, without adding the signals its signs lack
#   --add-signals TYPES       kinds of missing signal to add, comma-separated: stop, yield, speed (default all)
#   --boxes MODE              trigger boxes of lights, stops, yields and speed limits: auto (default) lets the server
#                             build each actor's from its signal when that signal governs a driving lane, else mirrors
#                             the hand-placed ones; xodr builds them all; mirror mirrors them all and adds no signals
#   --signs MODE              stop, yield and speed-limit signs: mirror (default) moves the level's sign actors with
#                             the conversion; xodr first writes them into the OpenDRIVE file (preconvert_signs.py)
#                             and deletes the actors, so the server spawns the signs and builds their boxes from
#                             the converted file; --boxes and --add-signals then apply to the lights only
#   --suffix S                name suffix of the new marking meshes, which go to Static/RoadLine/TARGET_MAP/
#                             (default: the part of TARGET_MAP after SOURCE_MAP, without the leading underscore)
#   --from STEP               start at a step and reuse the earlier steps' files in --work: signals, convert,
#                             plan or apply (the dump is reused from signals on); LHT_CONVERTER in the environment
#                             points at another copy of convert_xodr_traffic_side.py
#   --xodr / --ops            use an already converted (and maybe hand-edited) OpenDRIVE file and its
#                             --ops file instead of converting again; its source is taken to be WORK/source.xodr
#                             when that exists, the map's own file otherwise
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "${SKIP_PREFLIGHT:-0}" != "1" ]; then
  out="$(bash "${HERE}/check_env.sh" 2>&1)" && prc=0 || prc=$?
  echo "${out}" | grep -E '^(WARN|FAIL)|prerequisites' || true
  [ "${prc}" -ne 0 ] && exit 7
fi
# shellcheck disable=SC1091
source "${HERE}/env.sh" >/dev/null

usage() { sed -n '2,31p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 2 ] || usage
SOURCE="$1"; TARGET="$2"; shift 2
FROM=dump; DRY=0; FORCE=0; DEFAULTS=0; KEEP_SIGNALS=0; ADD_SIGNALS=stop,yield,speed; BOXES=auto; SIGNS=mirror; SUFFIX=""; XODR=""; OPS=""; WORK=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --force) FORCE=1 ;;
    --map-defaults) DEFAULTS=1 ;;
    --keep-signals) KEEP_SIGNALS=1 ;;
    --boxes) BOXES="$2"; shift ;;
    --signs) SIGNS="$2"; shift ;;
    --add-signals) ADD_SIGNALS="$2"; shift ;;
    --suffix) SUFFIX="$2"; shift ;;
    --xodr) XODR="$2"; shift ;;
    --ops) OPS="$2"; shift ;;
    --work) WORK="$2"; shift ;;
    --from) FROM="$2"; shift ;;
    *) usage ;;
  esac
  shift
done
case "${BOXES}" in auto|xodr|mirror) ;; *) echo "error: --boxes takes auto, xodr or mirror" >&2; exit 2 ;; esac
case "${SIGNS}" in mirror|xodr) ;; *) echo "error: --signs takes mirror or xodr" >&2; exit 2 ;; esac
case "${FROM}" in dump) STEP=1 ;; signals) STEP=2 ;; convert) STEP=3 ;; plan) STEP=4 ;; apply) STEP=5 ;;
  *) echo "error: --from takes dump, signals, convert, plan or apply" >&2; exit 2 ;; esac
[ "${STEP}" -eq 1 ] || [ -n "${WORK}" ] || { echo "error: --from needs the --work of an earlier run" >&2; exit 2; }
[ -z "${SUFFIX}" ] && SUFFIX="${TARGET#"${SOURCE}"}" && SUFFIX="${SUFFIX#_}"
[ -n "${SUFFIX}" ] || { echo "error: pass --suffix; TARGET_MAP does not extend SOURCE_MAP" >&2; exit 2; }

ROOT="${CARLA_UE58_ROOT:?CARLA_UE58_ROOT is not set}"
CONVERTER="${LHT_CONVERTER:-${ROOT}/PythonAPI/util/convert_xodr_traffic_side.py}"
CONTENT="${ROOT}/Unreal/CarlaUnreal/Content/Carla"
MAPS="${CONTENT}/Maps"
EDITOR="${CARLA_UNREAL_ENGINE_PATH:?CARLA_UNREAL_ENGINE_PATH is not set}/Engine/Binaries/Linux/UnrealEditor"
PROJECT="${ROOT}/Unreal/CarlaUnreal/CarlaUnreal.uproject"
UMAPS="$(find "${MAPS}" -name "${SOURCE}.umap")"
[ -n "${UMAPS}" ] || { echo "error: no level ${SOURCE}.umap under ${MAPS}" >&2; exit 1; }
[ "$(echo "${UMAPS}" | wc -l)" -eq 1 ] || { echo "error: several levels named ${SOURCE}: ${UMAPS}" >&2; exit 1; }
DIR="$(dirname "${UMAPS}")"
REL_DIR="${DIR#"${MAPS}"}"
SOURCE_LEVEL="/Game/Carla/Maps${REL_DIR}/${SOURCE}"
TARGET_LEVEL="/Game/Carla/Maps${REL_DIR}/${TARGET}"
# The OpenDRIVE file and the pedestrian navigation live in Maps/ or in the level's own folder.
SRC_XODR="${MAPS}/OpenDrive/${SOURCE}.xodr"
[ -f "${SRC_XODR}" ] || SRC_XODR="${DIR}/OpenDrive/${SOURCE}.xodr"
DST_XODR="$(dirname "${SRC_XODR}")/${TARGET}.xodr"
SRC_NAV="${MAPS}/Nav/${SOURCE}.bin"
[ -f "${SRC_NAV}" ] || SRC_NAV="${DIR}/Nav/${SOURCE}.bin"
WORK="${WORK:-$(mktemp -d "${TMPDIR:-/tmp}/convert-level-XXXXXX")}"
mkdir -p "${WORK}"
[ -f "${SRC_XODR}" ] || { echo "error: no OpenDRIVE file ${SOURCE}.xodr in ${MAPS}/OpenDrive or ${DIR}/OpenDrive" >&2; exit 1; }
if [ "${DRY}" -eq 0 ] && [ "${FORCE}" -eq 0 ] && { [ -e "${DIR}/${TARGET}.umap" ] || [ -e "${DST_XODR}" ]; }; then
  echo "error: ${TARGET} already exists (level or OpenDRIVE file); pass --force to overwrite it" >&2; exit 1
fi
if pgrep -f "[U]nrealEditor.*CarlaUnreal.uproject" >/dev/null && [ "${DRY}" -eq 0 ]; then
  echo "warning: an editor or server of this project is running; it keeps its own copy of the level in memory" >&2
fi

# Runs a script of editor/ in a headless editor; the script reports through files in its out directory.
run_editor() {
  local script="$1" job="$2" out="$3" log="$4"
  mkdir -p "${out}"
  : > "${out}/error.txt"
  LHT_JOB="${job}" timeout 3600 "${EDITOR}" "${PROJECT}" -run=pythonscript -Script="${HERE}/editor/${script}" \
    -unattended -nullrhi -stdout >"${log}" 2>&1 || true
  if [ -s "${out}/error.txt" ]; then
    echo "error: ${script} failed:" >&2; cat "${out}/error.txt" >&2; exit 1
  fi
}

if [ "${STEP}" -le 1 ]; then
echo "== 1/6 dump ${SOURCE} (headless editor)"
printf '{"level": "%s", "out": "%s"}\n' "${SOURCE_LEVEL}" "${WORK}/source" > "${WORK}/dump_source.json"
run_editor dump_level.py "${WORK}/dump_source.json" "${WORK}/source" "${WORK}/dump_source.log"
fi
[ -s "${WORK}/source/level.json" ] || { echo "error: no dump in ${WORK}/source; see ${WORK}/dump_source.log" >&2; exit 1; }

if [ "${STEP}" -le 2 ]; then
echo "== 2/6 add the signals the level's signs lack"
rm -f "${WORK}/signals.json"
rm -rf "${WORK:?}/signs"
if [ -n "${XODR}" ]; then
  [ -f "${WORK}/source.xodr" ] || cp "${SRC_XODR}" "${WORK}/source.xodr"
  echo "kept: --xodr was converted from ${WORK}/source.xodr"
elif [ "${SIGNS}" = xodr ]; then
  "${PYTHON}" -B "${HERE}/preconvert_signs.py" --dump "${WORK}/source" --xodr "${SRC_XODR}" --out "${WORK}/signs" \
    --carla-root "${ROOT}"
  cp "${WORK}/signs/signs.xodr" "${WORK}/source.xodr"
  echo "signs moved into the OpenDRIVE file: ${WORK}/signs/report.md"
elif [ "${KEEP_SIGNALS}" -eq 1 ] || [ "${BOXES}" = mirror ]; then
  cp "${SRC_XODR}" "${WORK}/source.xodr"; echo "kept: $([ "${BOXES}" = mirror ] && echo '--boxes mirror' || echo '--keep-signals')"
else
  "${PYTHON}" -B "${HERE}/add_missing_signals.py" --dump "${WORK}/source" --xodr "${SRC_XODR}" \
    --out "${WORK}/source.xodr" --report "${WORK}/signals.md" --manifest "${WORK}/signals.json" \
    --types "${ADD_SIGNALS}" --carla-root "${ROOT}"
fi

fi

if [ "${STEP}" -le 3 ]; then
echo "== 3/6 convert the OpenDRIVE file"
if [ -n "${XODR}" ]; then
  [ -n "${OPS}" ] || { echo "error: --xodr needs the --ops file of its conversion" >&2; exit 2; }
  cp "${XODR}" "${WORK}/target.xodr"; cp "${OPS}" "${WORK}/ops.json"
else
  "${PYTHON}" "${CONVERTER}" "${WORK}/source.xodr" "${WORK}/target.xodr" --ops "${WORK}/ops.json"
fi
fi

if [ "${STEP}" -le 4 ]; then
echo "== 4/6 plan"
DELETIONS=()
if [ "${SIGNS}" = xodr ]; then
  [ -s "${WORK}/signs/deletions.json" ] || { echo "error: --signs xodr needs ${WORK}/signs/deletions.json; run from signals" >&2; exit 1; }
  DELETIONS=(--deletions "${WORK}/signs/deletions.json")
fi
"${PYTHON}" -B "${HERE}/plan_level.py" --dump "${WORK}/source" --source-xodr "${WORK}/source.xodr" \
  --target-xodr "${WORK}/target.xodr" --ops "${WORK}/ops.json" --target-level "${TARGET_LEVEL}" \
  --suffix "${SUFFIX}" --boxes "${BOXES}" --added-signals "${WORK}/signals.json" --out "${WORK}/plan" \
  --carla-root "${ROOT}" "${DELETIONS[@]}"
echo "report: ${WORK}/plan/report.md"
fi
if [ "${DRY}" -eq 1 ]; then
  echo "dry run: nothing in the project changed"; exit 0
fi

echo "== 5/6 apply (headless editor)"
cp "${WORK}/plan/target.xodr" "${DST_XODR}"
[ -f "${SRC_NAV}" ] && cp "${SRC_NAV}" "$(dirname "${SRC_NAV}")/${TARGET}.bin"
if "${PYTHON}" -c 'import json, sys; sys.exit(0 if json.load(open(sys.argv[1])).get("world_partition") else 1)' \
    "${WORK}/source/level.json"; then
  # A World Partition level keeps each actor in a package of its own; the engine's builder copies them
  # without loading the whole world, which a large map would not fit.
  rm -f "${DIR}/${TARGET}.umap" "${DIR}/${TARGET}_BuiltData.uasset"
  find "${ROOT}/Unreal/CarlaUnreal/Content" -type d -name "${TARGET}" -path "*/Maps${REL_DIR}/${TARGET}" \
    \( -path "*/__ExternalActors__/*" -o -path "*/__ExternalObjects__/*" \) -prune -exec rm -rf {} +
  timeout 7200 "${EDITOR}" "${PROJECT}" "${SOURCE_LEVEL}" -run=WorldPartitionBuilderCommandlet \
    -Builder=WorldPartitionRenameDuplicateBuilder -NewPackage="${TARGET_LEVEL}" -unattended -nullrhi -stdout \
    >"${WORK}/duplicate.log" 2>&1 || true
  [ -f "${DIR}/${TARGET}.umap" ] || { echo "error: the level copy failed; see ${WORK}/duplicate.log" >&2; exit 1; }
fi
printf '{"plan": "%s", "out": "%s", "force": %s}\n' "${WORK}/plan/plan.json" "${WORK}/apply" \
  "$([ "${FORCE}" -eq 1 ] && echo true || echo false)" > "${WORK}/apply.json"
run_editor apply_plan.py "${WORK}/apply.json" "${WORK}/apply" "${WORK}/apply.log"
[ -s "${WORK}/apply/apply.json" ] || { echo "error: apply wrote nothing; see ${WORK}/apply.log" >&2; exit 1; }
if [ "${DEFAULTS}" -eq 1 ]; then
  "${PYTHON}" - "${CONTENT}/Config/Weather/MapDefaults.json" "${SOURCE}" "${TARGET}" <<'EOF'
import re, sys
path, source, target = sys.argv[1:]
with open(path, encoding='utf-8') as f:
    text = f.read()
# Copy the source entry as text, so the rest of the file keeps its formatting.
block = re.search(r'\n( *)"%s": \{.*?\n\1\}' % re.escape(source), text, re.S)
if block and f'"{target}"' not in text:
    entry = block.group(0).replace(f'"{source}"', f'"{target}"', 1)
    end = text.rstrip().rfind('}')
    text = text[:end].rstrip() + ',' + entry + '\n' + text[end:]
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    print(f'MapDefaults.json: added {target}')
EOF
fi

echo "== 6/6 verify ${TARGET}"
printf '{"level": "%s", "out": "%s"}\n' "${TARGET_LEVEL}" "${WORK}/target" > "${WORK}/dump_target.json"
run_editor dump_level.py "${WORK}/dump_target.json" "${WORK}/target" "${WORK}/dump_target.log"
"${PYTHON}" -B "${HERE}/verify_level.py" --plan "${WORK}/plan/plan.json" --source-dump "${WORK}/source" \
  --dump "${WORK}/target"
echo "written ${DIR}/${TARGET}.umap, ${DST_XODR}; work files in ${WORK}"
