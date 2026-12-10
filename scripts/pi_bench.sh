#!/usr/bin/env bash
# Pi FPS／溫度量測（AC-47／48）。每支影片 `gc analyze --max-fps 30`，前後各量溫度與節流旗標。
#   bash scripts/pi_bench.sh --dry-run
#   bash scripts/pi_bench.sh --videos a.mp4,b.mp4 [--exercise squat]
# --videos 逗號分隔；相對路徑相對 GC_VIDEO_DIR。動作順序：--exercise → 上一層資料夾名 → 檔名第一個 _ 前的字
# （後兩者要 src/groundedcoach/exercises/<名>/rules.json 存在才採用）→ 都推不出用 squat（只量 FPS，stderr 提示）。
# 輸出 $GC_RUNS_DIR/pi_bench/<ts>.csv；沒有 vcgencmd 溫度欄寫 TBD；spinning 欄固定 0
# （make_session_options 固定關 spinning，可用 `gc analyze --print-ort-config` 對）。
set -u
cd "$(dirname "$0")/.."

VIDEOS=""; DRY=0; EXERCISE=""; MAXFPS=30
while [ $# -gt 0 ]; do
  case "$1" in
    --videos) VIDEOS="${2:-}"; shift 2 ;;
    --exercise) EXERCISE="${2:-}"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    *) echo "pi_bench: 未知參數 $1" >&2; exit 2 ;;
  esac
done

if [ -n "${GC_PYTHON:-}" ]; then PY="$GC_PYTHON"
elif command -v uv >/dev/null 2>&1; then PY="uv run --no-sync python"
else PY="python3"; fi
VIDEO_DIR="${GC_VIDEO_DIR:-}"
RUNS="${GC_RUNS_DIR:-runs}"
EX_DIR="${GC_EXERCISES_DIR:-src/groundedcoach/exercises}"
[ -z "$VIDEOS" ] && VIDEOS="bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4,squat/squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4"

if [ "$DRY" = 1 ]; then
  echo "# dry-run：只印指令"
  echo "$PY -m groundedcoach.eval.pi_probe temp   # 前後各一次（無 vcgencmd 印 TBD）"
  echo "$PY -m groundedcoach.eval.pi_probe throttled   # 跑前也讀；raw 輸出附加到 <ts>.vcgencmd.txt"
  IFS=',' read -r -a LIST <<< "$VIDEOS"
  for v in "${LIST[@]}"; do
    echo "$PY -m groundedcoach.cli analyze ${v} --exercise <動作> --max-fps $MAXFPS --print-ort-config"
  done
  echo "→ $RUNS/pi_bench/<ts>.csv"
  exit 0
fi

OUT_DIR="$RUNS/pi_bench"; mkdir -p "$OUT_DIR" || exit 1
TS="$(date +%Y%m%dT%H%M%S)"
OUT="$OUT_DIR/$TS.csv"; RAW="$OUT_DIR/$TS.vcgencmd.txt"; : > "$RAW"
$PY -m groundedcoach.eval.pi_probe header > "$OUT" || exit 1

IFS=',' read -r -a LIST <<< "$VIDEOS"
for v in "${LIST[@]}"; do
  path="$v"
  case "$v" in /*) ;; *) [ -n "$VIDEO_DIR" ] && path="$VIDEO_DIR/$v" ;; esac
  ex="$EXERCISE"
  if [ -z "$ex" ]; then
    d="$(basename "$(dirname "$v")")"
    f="$(basename "$v")"; f="${f%%_*}"
    if [ -f "$EX_DIR/$d/rules.json" ]; then ex="$d"
    elif [ -f "$EX_DIR/$f/rules.json" ]; then ex="$f"
    else ex="squat"; echo "pi_bench: 推不出動作，用 squat（只量 FPS）" >&2; fi
  fi

  t0="$($PY -m groundedcoach.eval.pi_probe temp)"
  th0="$($PY -m groundedcoach.eval.pi_probe throttled)"
  r_t0="$($PY -m groundedcoach.eval.pi_probe raw temp)"
  r_th0="$($PY -m groundedcoach.eval.pi_probe raw throttled)"
  out="$($PY -m groundedcoach.cli analyze "$path" --exercise "$ex" --max-fps "$MAXFPS" --print-ort-config)" \
    || { echo "pi_bench: analyze 失敗：$path" >&2; echo "$out" >&2; exit 1; }
  t1="$($PY -m groundedcoach.eval.pi_probe temp)"
  th="$($PY -m groundedcoach.eval.pi_probe throttled)"
  r_t1="$($PY -m groundedcoach.eval.pi_probe raw temp)"
  r_th1="$($PY -m groundedcoach.eval.pi_probe raw throttled)"
  {
    echo "== $(basename "$v")"
    echo "before measure_temp: $r_t0"; echo "before get_throttled: $r_th0"
    echo "after measure_temp: $r_t1"; echo "after get_throttled: $r_th1"
  } >> "$RAW"
  session="$(printf '%s\n' "$out" | sed -n 's/^json: //p' | head -1)"
  echo "$out" | grep '^ort:' >&2
  $PY -m groundedcoach.eval.pi_probe row --video "$(basename "$v")" --session "$session" \
    --temp-before "$t0" --temp-after "$t1" --throttled "$th" --spinning 0 >> "$OUT" || exit 1
done
echo "csv: $OUT"
echo "vcgencmd raw: $RAW"
cat "$OUT"
