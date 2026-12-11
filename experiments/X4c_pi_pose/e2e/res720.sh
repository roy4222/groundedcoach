#!/usr/bin/env bash
# X4c step 2 (ROY-668), PM 12/11 option 1: does a 720p copy of the upload count the same reps as
# the original, and how long does a 60 s clip take at 720p?
#   ssh $GC_PI_SSH 'cd <deploy root>/app && bash experiments/X4c_pi_pose/e2e/res720.sh'
#   bash experiments/X4c_pi_pose/e2e/res720.sh --dry-run
#
# 1. ffmpeg makes a copy whose short side is 720 (same fps, no audio, libx264 crf 18, bicubic) in
#    GC_RES720_OUT (default <deploy root>/private/x4c-res720/; never in the repo). Next to it,
#    <label>_720p.mp4.src.txt records the source sha256 and the filter/encode settings. An existing
#    copy is reused only when that record matches; otherwise the old copy is renamed .old-<stamp>
#    and a new one is made (nothing is deleted). ffmpeg is needed only to make it; without ffmpeg on
#    the Pi, make it elsewhere with the --dry-run settings, put it there and write the record line
#    the refusal prints. A clip whose short side is already <= 720 is refused (exit 2).
# 2. scripts/pi_bench.sh runs `gc analyze` on the original and the copy, per model in
#    GC_RES720_MODELS (default mediapipe:full), with GC_RES720_CORES (default 4) cores.
# 3. Prints one line per model: reps at both sizes, the difference, e2e fps, the 60 s estimate at
#    720p and the verdict from PM's rule 7 (|difference| <= 1 rep and 60 s clip <= 90 s at 720p ->
#    adopt 720p, else report).
# Video: GC_RES720_LABEL (default fixed_clip) from GC_BENCH_VIDEOS / GC_BENCH_VIDEO / the private
#   bench.env, as in run_e2e.sh. Only the label and sha256 are written.
# Output: GC_RES720_RAW (default experiments/X4c_pi_pose/e2e/raw)/<stamp>.res720.{csv,proc.jsonl,
#   vcgencmd.txt,videos.txt,env.txt,log}.
# Exit: 0 both sizes ran (whatever the verdict); 1 a run failed; 2 setup.
set -u
cd "$(dirname "$0")/../../.." || exit 2
APP="$(pwd)"
ROOT="$(cd .. && pwd)"
DRY=0
case "${1:-}" in
  --dry-run) DRY=1 ;;
  "") ;;
  *) echo "res720: unknown argument $1" >&2; exit 2 ;;
esac

if [ -n "${GC_RES720_OUT:-}" ]; then OUT="$GC_RES720_OUT"
else
  case "$ROOT" in
    "$HOME"/fitness_coach/*) ;;
    *) echo "res720: refuse: the deploy root must be under ~/fitness_coach (or set GC_RES720_OUT)" >&2; exit 2 ;;
  esac
  OUT="$ROOT/private/x4c-res720"
fi
ENV_FILE="${GC_BENCH_ENV:-$HOME/fitness_coach/gc-final/private/bench.env}"
if [ -z "${GC_BENCH_VIDEOS:-}${GC_BENCH_VIDEO:-}" ] && [ -f "$ENV_FILE" ]; then
  # shellcheck disable=SC1090
  . "$ENV_FILE"
fi
VIDEOS="${GC_BENCH_VIDEOS:-}"
[ -z "$VIDEOS" ] && [ -n "${GC_BENCH_VIDEO:-}" ] && VIDEOS="${GC_BENCH_LABEL:+$GC_BENCH_LABEL=}$GC_BENCH_VIDEO"
LABEL="${GC_RES720_LABEL:-fixed_clip}"
SRC=""
IFS=',' read -r -a LIST <<< "$VIDEOS"
for v in "${LIST[@]}"; do
  [ "${v%%=*}" = "$LABEL" ] && [ "$v" != "${v#*=}" ] && SRC="${v#*=}"
done
[ -n "$SRC" ] || { echo "res720: no video labelled $LABEL (GC_BENCH_VIDEOS / GC_BENCH_VIDEO / $ENV_FILE)" >&2; exit 2; }
case "$SRC" in /*) ;; *) [ -n "${GC_VIDEO_DIR:-}" ] && SRC="$GC_VIDEO_DIR/$SRC" ;; esac  # as pi_bench
MODELS="${GC_RES720_MODELS:-mediapipe:full}"
CORES="${GC_RES720_CORES:-4}"
EXERCISE="${GC_RES720_EXERCISE:-bicep_curl}"
RAW_DIR="${GC_RES720_RAW:-experiments/X4c_pi_pose/e2e/raw}"
DST="$OUT/${LABEL}_720p.mp4"
# short side -> 720, the other side keeps the aspect ratio (even number)
VF="scale='if(lt(iw,ih),720,-2)':'if(lt(iw,ih),-2,720)':flags=bicubic"
ENC=(-c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p -an -fps_mode passthrough)

if [ "$DRY" = 1 ]; then
  echo "# dry-run: print the plan only"
  echo "ffmpeg -nostdin -v error -i <$LABEL> -vf \"$VF\" ${ENC[*]} <${LABEL}_720p> (skipped if a copy with the same source sha256 and settings exists)"
  echo "bash scripts/pi_bench.sh --videos $LABEL=<…>,${LABEL}_720p=<…> --exercise $EXERCISE --backends $MODELS --cores $CORES"
  echo "→ $RAW_DIR/<stamp>.res720.*"
  exit 0
fi

[ -f "$SRC" ] || { echo "res720: video for $LABEL not found" >&2; exit 2; }
# size through the product venv (the same probe pi_bench uses), so ffprobe is not needed
if [ -n "${GC_PYTHON:-}" ]; then PYX="$GC_PYTHON"; elif [ -x ../.venv/bin/python ]; then PYX=../.venv/bin/python
else PYX=python3; fi
short="$("$PYX" -m groundedcoach.eval.pi_probe video-info "$SRC" --label x 2>/dev/null \
  | sed -n 's/.* width=\([0-9]*\) height=\([0-9]*\) .*/\1 \2/p' | awk '{ print ($1 < $2 ? $1 : $2) }')"
case "$short" in ''|*[!0-9]*) echo "res720: cannot read the size of $LABEL" >&2; exit 2 ;; esac
[ "$short" -gt 720 ] || { echo "res720: $LABEL short side is $short (<= 720): nothing to compare" >&2; exit 2; }

mkdir -p "$OUT" "$RAW_DIR" || exit 2
STAMP="$(date +%Y-%m-%d_%H%M%S)"
LOG="$RAW_DIR/$STAMP.res720.log"
# the copy is reused only if it was made from this clip with these settings
REC="$DST.src.txt"
src_sha="$(sha256sum "$SRC" | cut -d' ' -f1)"
WANT="src_sha256=$src_sha filter=$VF encode=${ENC[*]}"
if [ -f "$DST" ] && [ "$(cat "$REC" 2>/dev/null)" = "$WANT" ]; then
  echo "res720: reusing the existing 720p copy (same source sha256 and settings)" | tee -a "$LOG"
  MADE="earlier run (same source sha256 and settings)"
else
  command -v ffmpeg >/dev/null 2>&1 || {
    echo "res720: ffmpeg not found and no matching 720p copy; make it elsewhere with the settings in --dry-run, put it at <root>/private/x4c-res720/${LABEL}_720p.mp4 and write this one line to ${LABEL}_720p.mp4.src.txt next to it:" >&2
    echo "$WANT" >&2
    exit 2
  }
  if [ -f "$DST" ]; then  # made from another clip, with other settings, or with no record
    mv "$DST" "$DST.old-$STAMP" || exit 2
    [ -f "$REC" ] && { mv "$REC" "$REC.old-$STAMP" || exit 2; }
    echo "res720: the existing 720p copy does not match this clip or these settings; kept it as ${DST##*/}.old-$STAMP and made a new one" | tee -a "$LOG"
  fi
  MADE="this run"
  # a part file per run: an interrupted earlier run cannot block this one, and nothing is deleted
  part="$DST.part-$STAMP.mp4"
  ffmpeg -nostdin -v error -i "$SRC" -vf "$VF" "${ENC[@]}" "$part" \
    && mv "$part" "$DST" && printf '%s\n' "$WANT" > "$REC" \
    || { echo "res720: ffmpeg failed (partial output left as ${part##*/})" | tee -a "$LOG" >&2; exit 1; }
fi
{
  echo "date_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "commit=$(cat "$APP/.gc_commit" 2>/dev/null || git -C "$APP" rev-parse --short HEAD 2>/dev/null || echo TBD)"
  echo "copy_made=$MADE"
  echo "ffmpeg=$(ffmpeg -version 2>/dev/null | head -n 1 | awk '{ print $3 }')"
  echo "filter=$VF"
  echo "encode=${ENC[*]}"
  echo "models=$MODELS cores=$CORES exercise=$EXERCISE"
} > "$RAW_DIR/$STAMP.res720.env.txt"

RUNS="$OUT/runs"
# only the `run:` summary lines go to the log (pi_bench also prints file paths, which hold $HOME)
GC_RUNS_DIR="$RUNS" bash scripts/pi_bench.sh --videos "$LABEL=$SRC,${LABEL}_720p=$DST" \
  --exercise "$EXERCISE" --backends "$MODELS" --cores "$CORES" > "$OUT/$STAMP.stdout.txt" \
  2>"$OUT/$STAMP.stderr.txt"
rc=$?
grep '^run: ' "$OUT/$STAMP.stdout.txt" >> "$LOG"
csv="$(ls -t "$RUNS"/pi_bench/*.csv 2>/dev/null | head -n 1)"
if [ "$rc" != 0 ] || [ -z "$csv" ]; then
  echo "res720: pi_bench rc=$rc (stdout/stderr kept outside the repo, next to the 720p copy)" | tee -a "$LOG" >&2
  exit 1
fi
base="${csv%.csv}"
cp "$csv" "$RAW_DIR/$STAMP.res720.csv"
for ext in proc.jsonl vcgencmd.txt videos.txt; do cp "$base.$ext" "$RAW_DIR/$STAMP.res720.$ext"; done

python3 - "$RAW_DIR/$STAMP.res720.csv" "$RAW_DIR/$STAMP.res720.proc.jsonl" "$LABEL" <<'PYEOF' | tee -a "$LOG"
import csv, json, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8")))
procs = [json.loads(line) for line in open(sys.argv[2], encoding="utf-8") if line.strip()]
label = sys.argv[3]
bad = not procs
by = {}
for row, proc in zip(rows, procs):
    by[(proc["backend"], row["video"])] = (row, proc)
for backend in dict.fromkeys(p["backend"] for p in procs):
    big, small = by.get((backend, label)), by.get((backend, label + "_720p"))
    if not big or not small:
        print(f"res720: backend={backend} missing a row: TBD")
        bad = True
        continue
    try:
        r_big, r_small = int(big[1]["reps"]), int(small[1]["reps"])
        fps_small = float(small[0]["e2e_fps"])
        est = 1800 / fps_small
    except (KeyError, ValueError, ZeroDivisionError):
        print(f"res720: backend={backend} reps or e2e fps unreadable: TBD")
        bad = True
        continue
    diff = r_small - r_big
    # rule 7 (RESULT.md, summarize.res720_verdicts): both the count and the 90 s budget must hold
    verdict = "adopt_720p" if abs(diff) <= 1 and est <= 90 else "report_to_pm"
    print(f"res720: backend={backend} reps_orig={r_big} reps_720p={r_small} diff={diff:+d} "
          f"e2e_fps_orig={big[0]['e2e_fps']} e2e_fps_720p={small[0]['e2e_fps']} "
          f"est_60s_720p_s={est:.1f} verdict={verdict}")
sys.exit(1 if bad else 0)
PYEOF
[ "${PIPESTATUS[0]}" = 0 ] || { echo "res720: a comparison is TBD (see above)" | tee -a "$LOG" >&2; exit 1; }
echo "res720: done rc=0 raw=$STAMP.res720.*" | tee -a "$LOG"
# every raw file with its sha256: the whole output can be pasted on the ticket and rebuilt exactly
for f in "$RAW_DIR/$STAMP".res720.*; do
  echo "===== $(basename "$f") sha256=$(sha256sum "$f" | cut -d' ' -f1)"
  cat "$f"
done
