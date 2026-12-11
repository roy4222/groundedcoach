#!/usr/bin/env bash
# X6b（ROY-630 步驟 2）：Mac mini 當送端，把矩陣每一格跑一次，每格一個 JSON 放 raw/，最後印結果表。
#
#   GC_BASE=https://<pi>.<tailnet>.ts.net GC_DEMO_CODE=<示範碼> \
#     bash experiments/X6b_live_loopback/run_matrix.sh matrix nopose
#   （Pi 的後端改開 GC_PROBE_POSE=1 之後）... run_matrix.sh matrix pose
#   ... run_matrix.sh soak pose webrtc h264 640x480 15      # 連跑 10 分鐘（GC_SOAK_SECONDS，預設 600）
#
# 矩陣：傳輸（ws＝WebSocket 傳 JPEG、webrtc 分 h264／vp8）× 解析度（640x480、1280x720）× 幀率（15、30），共 12 格。
# Pi 的後端要用探針引擎（GC_LIVE_ENGINE=groundedcoach.stream.probe.engine）；有沒有同時跑姿勢模型由後端的
# GC_PROBE_POSE 決定，第二個參數只是寫進檔名的標籤。
# 每格有時間上限（秒數＋90），整個矩陣跑完就結束，不留背景程序。
# 結束碼：0 每一格都成功；1 有格子失敗（表上是 TBD，原因看 raw/<標籤>_<格>.log）；2 參數錯。
set -u
cd "$(dirname "$0")/../.."
RAW=experiments/X6b_live_loopback/raw
CELL_SECONDS=${GC_CELL_SECONDS:-60}
SOAK_SECONDS=${GC_SOAK_SECONDS:-600}
MODE=${1:-}
LABEL=${2:-}

usage() { sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ -n "${GC_BASE:-}" ] || { echo "run_matrix: set GC_BASE (the Pi's tailnet HTTPS URL)"; exit 2; }
[ -n "${GC_DEMO_CODE:-}" ] || echo "run_matrix: GC_DEMO_CODE is empty (only works if the backend runs with GC_API_OPEN=1)"
[[ "$LABEL" =~ ^[a-z0-9_-]+$ ]] || usage
mkdir -p "$RAW"

failed=0
cell() {  # cell <名> <秒數> <live_replay 參數…>
  local name=$1 secs=$2
  shift 2
  echo "== $LABEL $name (${secs}s)"
  timeout --kill-after=10 $((${secs%.*} + 90)) \
    uv run --extra live python scripts/live_replay.py --url "$GC_BASE" --seconds "$secs" \
    --out "$RAW/${LABEL}_${name}.json" "$@" >"$RAW/${LABEL}_${name}.log" 2>&1
  local rc=$?
  tail -n 2 "$RAW/${LABEL}_${name}.log"
  if [ "$rc" != 0 ]; then
    echo "   FAILED rc=$rc (see $RAW/${LABEL}_${name}.log)"
    failed=1
  fi
  sleep 3  # 讓上一場收乾淨（新場次本來就會把舊的關掉）
}

case "$MODE" in
  matrix)
    for size in 640x480 1280x720; do
      w=${size%x*} h=${size#*x}
      for fps in 15 30; do
        cell "ws_${size}_${fps}" "$CELL_SECONDS" --transport ws --width "$w" --height "$h" --fps "$fps" --clock
        for codec in h264 vp8; do
          cell "webrtc-${codec}_${size}_${fps}" "$CELL_SECONDS" --transport webrtc --codec "$codec" \
            --width "$w" --height "$h" --fps "$fps" --clock
        done
      done
    done
    ;;
  soak)
    transport=${3:-webrtc} codec=${4:-h264} size=${5:-640x480} fps=${6:-15}
    extra=()
    [ "$transport" = webrtc ] && extra=(--codec "$codec")
    tag=$transport
    [ "$transport" = webrtc ] && tag="webrtc-$codec"
    cell "soak_${tag}_${size}_${fps}" "$SOAK_SECONDS" --transport "$transport" "${extra[@]}" \
      --width "${size%x*}" --height "${size#*x}" --fps "$fps" --clock
    ;;
  *) usage ;;
esac

shopt -s nullglob
files=("$RAW/${LABEL}"_*.json)
[ ${#files[@]} -gt 0 ] && uv run python scripts/live_replay.py --table "${files[@]}"
exit $failed
