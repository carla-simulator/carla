#!/usr/bin/env bash
# Regression run of the level conversion: converts each town and records what the result looks like, so that a
# later run can be compared against a baseline with compare.py.
#
#   bash regression.sh OUT [--stages offline,apply,live] [--towns "Town01_Opt Town04_Opt"] [--seeds "1 2 3"]
#                          [--suffix LHTREG] [--port 2000] [-- EXTRA convert_level.sh options]
#
#   OUT        directory for the results; one folder per town. Capture a baseline once with the commit to
#              compare against checked out, then run again into another folder and compare.py BASE OUT.
#   offline    the converter alone on the map's own OpenDRIVE file (raw/), then convert_level.sh --dry-run
#              (dry/: the dump, the signals added, the converted file, plan.json and report.md), and
#              signal_objects.py on the dry run's files (signal_objects.md). Minutes.
#   apply      convert_level.sh with --force into <town>_<suffix> and its verify step (apply/, verify.txt).
#              Writes the level into Content/Carla/Maps, untracked; about 3 min a town.
#   live       for the source and the converted level: a -game server, live_boxes.py and traffic.py for each
#              seed (live/<level>/). About 6 min a level.
# Default towns: Town01_Opt to Town07_Opt and Town10HD_Opt. Exits non-zero if a step of any town failed; the
# others still run. Every server it starts is stopped on exit.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS="$(dirname "${HERE}")"
# shellcheck disable=SC1091
source "${SCRIPTS}/env.sh" >/dev/null
ROOT="${CARLA_UE58_ROOT:?CARLA_UE58_ROOT is not set}"
SERVER="${ROOT}/Skills/ue58/run-carla-ue58-server/scripts/run_server.sh"

usage() { sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] || usage
OUT="$(mkdir -p "$1" && cd "$1" && pwd)"; shift
STAGES="offline,apply,live"
TOWNS="Town01_Opt Town02_Opt Town03_Opt Town04_Opt Town05_Opt Town06_Opt Town07_Opt Town10HD_Opt"
SEEDS="1 2 3"
SUFFIX="LHTREG"
PORT="${PORT:-2000}"
EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --stages) STAGES="$2"; shift ;;
    --towns) TOWNS="$2"; shift ;;
    --seeds) SEEDS="$2"; shift ;;
    --suffix) SUFFIX="$2"; shift ;;
    --port) PORT="$2"; shift ;;
    --) shift; EXTRA=("$@"); break ;;
    *) usage ;;
  esac
  shift
done
has() { [[ ",${STAGES}," == *",$1,"* ]]; }
export PORT TM_PORT="${TM_PORT:-8000}" CARLA_PORT="${PORT}"

# One block per call, so the stages of a run captured in several calls each keep their commit.
{
  echo "---"
  echo "commit $(git -C "${ROOT}" rev-parse HEAD)"
  echo "dirty $(git -C "${ROOT}" status --porcelain --untracked-files=no | wc -l)"
  echo "content $(git -C "${ROOT}/Unreal/CarlaUnreal/Content/Carla" rev-parse HEAD 2>/dev/null || echo unknown)"
  echo "date $(date -Iseconds)"
  echo "stages ${STAGES}"
  echo "options ${EXTRA[*]:-}"
} >> "${OUT}/meta.txt"

FAILED=()
fail() { echo "FAIL  $*"; FAILED+=("$*"); }
stop_server() { PORT="${PORT}" bash "${SERVER}" stop >/dev/null 2>&1 || true; }
trap stop_server EXIT

# Waits until the server on PORT has the level loaded and answers.
wait_level() {
  "${PYTHON}" - "${PORT}" "$1" <<'PY'
import sys, time
import carla
port, level = int(sys.argv[1]), sys.argv[2]
deadline = time.time() + 600
while time.time() < deadline:
    try:
        client = carla.Client('127.0.0.1', port)
        client.set_timeout(20.0)
        name = client.get_world().get_map().name
        if name.split('/')[-1] == level:
            sys.exit(0)
        print(f'loaded {name}, waiting for {level}', file=sys.stderr)
    except RuntimeError:
        pass
    time.sleep(5)
sys.exit(1)
PY
}

live_level() {
  local level="$1" dir="$2"
  mkdir -p "${dir}"
  stop_server
  if ! DETACH=1 PORT="${PORT}" TMPDIR="${dir}" bash "${SERVER}" game "${level}" > "${dir}/server.txt" 2>&1 \
      || ! wait_level "${level}" 2>>"${dir}/server.txt"; then
    fail "${level}: server did not come up with the level (${dir}/server.txt)"; stop_server; return
  fi
  "${PYTHON}" -B "${HERE}/live_boxes.py" --port "${PORT}" --out "${dir}/boxes.json" > "${dir}/boxes.txt" 2>&1 \
    || fail "${level}: live_boxes.py (${dir}/boxes.txt)"
  for seed in ${SEEDS}; do
    timeout 900 "${PYTHON}" -B "${HERE}/traffic.py" --port "${PORT}" --seed "${seed}" \
      --out "${dir}/traffic_seed${seed}.json" > "${dir}/traffic_seed${seed}.txt" 2>&1 \
      || fail "${level}: traffic.py seed ${seed} (${dir}/traffic_seed${seed}.txt)"
  done
  stop_server
}

for town in ${TOWNS}; do
  T="${OUT}/${town}"; target="${town}_${SUFFIX}"
  mkdir -p "${T}"
  echo "== ${town}"
  if has offline; then
    src="$(find "${ROOT}/Unreal/CarlaUnreal/Content/Carla/Maps" -path '*/OpenDrive/*' -name "${town}.xodr" | head -1)"
    mkdir -p "${T}/raw"
    "${PYTHON}" "${ROOT}/PythonAPI/util/convert_xodr_traffic_side.py" "${src}" "${T}/raw/target.xodr" \
      --ops "${T}/raw/ops.json" > "${T}/raw/convert.txt" 2>&1 || fail "${town}: converter (${T}/raw/convert.txt)"
    SKIP_PREFLIGHT=1 bash "${SCRIPTS}/convert_level.sh" "${town}" "${target}" --dry-run --work "${T}/dry" \
      "${EXTRA[@]}" > "${T}/dry.txt" 2>&1 || fail "${town}: dry run (${T}/dry.txt)"
    "${PYTHON}" "${HERE}/signal_objects.py" "${T}/dry/source.xodr" "${T}/dry/target.xodr" \
      --report "${T}/signal_objects.md" > /dev/null || fail "${town}: objects read as signals lost their lanes (${T}/signal_objects.md)"
  fi
  if has apply; then
    stop_server
    SKIP_PREFLIGHT=1 bash "${SCRIPTS}/convert_level.sh" "${town}" "${target}" --force --work "${T}/apply" \
      "${EXTRA[@]}" > "${T}/apply.txt" 2>&1 || fail "${town}: apply (${T}/apply.txt)"
    grep -E '^(PASS|FAIL|WARN) ' "${T}/apply.txt" > "${T}/verify.txt" || true
    grep -q '^FAIL ' "${T}/verify.txt" && fail "${town}: verify (${T}/verify.txt)"
  fi
  if has live; then
    live_level "${town}" "${T}/live/source"
    live_level "${target}" "${T}/live/target"
  fi
done

echo
if [ "${#FAILED[@]}" -eq 0 ]; then echo "regression run complete: ${OUT}"; exit 0; fi
echo "regression run finished with ${#FAILED[@]} failure(s):"; printf '  %s\n' "${FAILED[@]}"; exit 1
