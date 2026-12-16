#!/usr/bin/env bash
# Loads each level on a -game server and records what is wrong with its sign and light boxes (diagnose.py) and
# where seeded traffic drives the wrong way or gets stuck (traffic.py --trace).
#
#   bash diagnose.sh OUT LEVEL... [--seeds "1 2 3"] [--port 2000]
#
# One folder per level under OUT with diagnose.json/.md, boxes.json (live_boxes.py), traffic_seedN.json and the
# server log. Compare a converted level with its source: flags only on the converted level are conversion errors.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$(dirname "${HERE}")/env.sh" >/dev/null
ROOT="${CARLA_UE58_ROOT:?CARLA_UE58_ROOT is not set}"
SERVER="${ROOT}/Skills/ue58/run-carla-ue58-server/scripts/run_server.sh"

[ $# -ge 2 ] || { sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; }
OUT="$(mkdir -p "$1" && cd "$1" && pwd)"; shift
LEVELS=(); SEEDS="1 2 3"; PORT="${PORT:-2000}"
while [ $# -gt 0 ]; do
  case "$1" in
    --seeds) SEEDS="$2"; shift ;;
    --port) PORT="$2"; shift ;;
    *) LEVELS+=("$1") ;;
  esac
  shift
done
export PORT TM_PORT="${TM_PORT:-8000}" CARLA_PORT="${PORT}"
stop_server() { PORT="${PORT}" bash "${SERVER}" stop >/dev/null 2>&1 || true; }
trap stop_server EXIT
FAILED=0

for level in "${LEVELS[@]}"; do
  dir="${OUT}/${level}"; mkdir -p "${dir}"
  echo "== ${level}"
  stop_server
  if ! DETACH=1 PORT="${PORT}" TMPDIR="${dir}" bash "${SERVER}" game "${level}" > "${dir}/server.txt" 2>&1; then
    echo "FAIL  ${level}: server (${dir}/server.txt)"; FAILED=1; continue
  fi
  "${PYTHON}" - "${PORT}" "${level}" <<'PY' 2>>"${dir}/server.txt" || { echo "FAIL  ${level}: level did not load"; FAILED=1; continue; }
import sys, time
import carla
port, level = int(sys.argv[1]), sys.argv[2]
deadline = time.time() + 600
while time.time() < deadline:
    try:
        client = carla.Client('127.0.0.1', port)
        client.set_timeout(20.0)
        if client.get_world().get_map().name.split('/')[-1] == level:
            sys.exit(0)
    except RuntimeError:
        pass
    time.sleep(5)
sys.exit(1)
PY
  "${PYTHON}" -B "${HERE}/diagnose.py" --port "${PORT}" --out "${dir}/diagnose.json" --md "${dir}/diagnose.md" \
    || { echo "FAIL  ${level}: diagnose.py"; FAILED=1; }
  "${PYTHON}" -B "${HERE}/live_boxes.py" --port "${PORT}" --out "${dir}/boxes.json" > "${dir}/boxes.txt" 2>&1 \
    || { echo "FAIL  ${level}: live_boxes.py"; FAILED=1; }
  for seed in ${SEEDS}; do
    timeout 900 "${PYTHON}" -B "${HERE}/traffic.py" --port "${PORT}" --seed "${seed}" --trace \
      --out "${dir}/traffic_seed${seed}.json" > "${dir}/traffic_seed${seed}.txt" 2>&1 \
      || { echo "FAIL  ${level}: traffic.py seed ${seed}"; FAILED=1; }
  done
  stop_server
done
exit "${FAILED}"
