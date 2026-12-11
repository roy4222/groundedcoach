#!/usr/bin/env bash
# 下載 MediaPipe Pose Landmarker 模型檔到 <GC_MODEL_DIR>/mediapipe/（ROY-670）。模型檔不進 repo。
#
#   scripts/fetch_pose_models.sh              下載 full、heavy（預設 full；heavy 給 Mac 比對用）
#   scripts/fetch_pose_models.sh lite full    只下載指定的大小（heavy｜full｜lite）
#
# 來源：Hugging Face litert-community/MediaPipe-PoseLandmarker-{Lite,Full,Heavy}（Apache-2.0），
# 釘在固定 commit，下載後比對 sha256；已存在且 sha256 相同就跳過。
# 目標資料夾照 groundedcoach.config 算（GC_MODEL_DIR，或 GC_DATA_DIR/models/models；.env 也算）。
# 結束碼：0 全部就緒；1 下載或比對失敗；2 用法錯誤。
set -euo pipefail
cd "$(dirname "$0")/.."

sizes=("$@")
[ ${#sizes[@]} -eq 0 ] && sizes=(full heavy)

# 大小 → Hugging Face repo 名、commit、sha256、位元組數（2026-12-11 查 HF API）
spec() {
  case "$1" in
    lite)  echo "Lite 105f65fd3484e46a25fe517a3722932d4392083c 59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a 5777746" ;;
    full)  echo "Full e356612f3ba14ec42a14f14d0d7d0a14d450de59 4eaa5eb7a98365221087693fcc286334cf0858e2eb6e15b506aa4a7ecdcec4ad 9398198" ;;
    heavy) echo "Heavy 8a9deee6a176119dbaf22006b4a1db71fd889d82 64437af838a65d18e5ba7a0d39b465540069bc8aae8308de3e318aad31fcbc7b 30664242" ;;
    *) return 1 ;;
  esac
}

for s in "${sizes[@]}"; do
  spec "$s" >/dev/null || { echo "fetch_pose_models: unknown size: $s (known: heavy full lite)" >&2; exit 2; }
done

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

if command -v uv >/dev/null 2>&1; then
  model_dir=$(uv run --no-sync python -c 'from groundedcoach.config import load_settings; print(load_settings().resolved_model_dir)')
else
  model_dir=$(PYTHONPATH=src python3 -c 'from groundedcoach.config import load_settings; print(load_settings().resolved_model_dir)')
fi
dest="$model_dir/mediapipe"
mkdir -p "$dest"

rc=0
for s in "${sizes[@]}"; do
  read -r repo commit want bytes <<<"$(spec "$s")"
  out="$dest/pose_landmarker_$s.task"
  if [ -f "$out" ] && [ "$(sha256 "$out")" = "$want" ]; then
    echo "ok (already there): $out"
    continue
  fi
  url="https://huggingface.co/litert-community/MediaPipe-PoseLandmarker-$repo/resolve/$commit/pose_landmarker_$s.task"
  tmp="$out.part.$$"
  trap 'rm -f "$tmp"' EXIT INT TERM  # 中斷時不留半個檔
  echo "downloading $s ($bytes bytes) -> $out"
  if ! curl -fsSL --retry 3 --connect-timeout 15 --max-time 600 -o "$tmp" "$url"; then
    rm -f "$tmp"; echo "fetch_pose_models: download failed: $url" >&2; rc=1; continue
  fi
  got=$(sha256 "$tmp")
  if [ "$got" != "$want" ]; then
    rm -f "$tmp"; echo "fetch_pose_models: sha256 mismatch for $s: got $got, want $want" >&2; rc=1; continue
  fi
  mv "$tmp" "$out"
  echo "ok: $out"
done
exit $rc
