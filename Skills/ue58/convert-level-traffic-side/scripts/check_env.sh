#!/usr/bin/env bash
# Prerequisite checks for convert-level-traffic-side. Read-only, no sudo.
# Hard blockers: no checkout or content, no built editor, no converter, no Python with carla and numpy.
printf '\n\033[1;36m>> using skill: %s\033[0m\n' \
  "$(basename "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")"

set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/env.sh" >/dev/null
set +e

rc=0
ok()   { echo "PASS  $*"; }
warn() { echo "WARN  $*"; }
bad()  { echo "FAIL  $*"; rc=1; }

if [ -z "${CARLA_UE58_ROOT}" ] || ! carla_ue58_is_root "${CARLA_UE58_ROOT}"; then
  bad "no ue58-dev checkout — export CARLA_UE58_ROOT=/path/to/carla"
else
  ok "checkout at ${CARLA_UE58_ROOT} (branch $(carla_ue58_branch))"
  CONTENT="${CARLA_UE58_ROOT}/Unreal/CarlaUnreal/Content/Carla"
  [ -d "${CONTENT}/Maps/OpenDrive" ] && ok "content present ($(ls "${CONTENT}/Maps"/*.umap 2>/dev/null | wc -l) levels)" \
    || bad "Content/Carla missing — clone the content repository into Unreal/CarlaUnreal/Content/Carla"
  CONVERTER="${CARLA_UE58_ROOT}/PythonAPI/util/convert_xodr_traffic_side.py"
  if [ ! -f "${CONVERTER}" ]; then
    bad "no ${CONVERTER} — this ue58-dev is older than the traffic-side converter"
  elif ! grep -q -- "--ops" "${CONVERTER}"; then
    bad "the converter has no --ops option — update ue58-dev; the level plan needs it"
  else
    ok "converter with --ops: ${CONVERTER}"
  fi
fi

EB="${CARLA_UNREAL_ENGINE_PATH:-}/Engine/Binaries/Linux/UnrealEditor"
if [ -z "${CARLA_UNREAL_ENGINE_PATH:-}" ]; then
  bad "CARLA_UNREAL_ENGINE_PATH unset and no engine found"
elif [ -x "${EB}" ]; then
  ok "editor binary: ${EB} (engine $(carla_engine_version))"
else
  bad "no editor binary at ${EB} — build the engine and the carla-unreal-editor target"
fi

if "${PYTHON}" -c 'import carla, numpy, matplotlib' 2>/dev/null; then
  ok "${PYTHON} imports carla, numpy and matplotlib (the planner reads the maps offline)"
else
  bad "${PYTHON} cannot import carla, numpy and matplotlib — see install-python-api, then pip install numpy matplotlib"
fi

if pgrep -f "[U]nrealEditor.*CarlaUnreal.uproject" >/dev/null; then
  warn "an editor or server of this project is running — stop it before applying, or it keeps the old level in memory"
else
  ok "no editor or server of this project running"
fi

AV="$(df -Pm "${CARLA_UE58_ROOT:-/}" 2>/dev/null | awk 'NR==2{print $4}')"
[ "${AV:-0}" -ge 2048 ] && ok "$((AV / 1024)) GB free" || warn "only ${AV:-?} MB free; a converted level takes ~100 MB"

echo
[ "${rc}" -eq 0 ] && echo "prerequisites OK — hard blockers clear" || echo "prerequisites BLOCKED — resolve FAIL lines above"
exit "${rc}"
