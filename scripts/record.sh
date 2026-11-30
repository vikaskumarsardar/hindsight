#!/usr/bin/env bash
# Records the demo to a video file. One command, no second terminal, no manual stop.
#
#   ./scripts/record.sh [output.mp4]
#
# Starts a screen capture, plays scripts/demo.sh, then stops the capture when the demo
# ends. Maximise this terminal first and make the font large -- judges watch on phones.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="${1:-$HOME/Videos/hindsight-demo.mp4}"
SIZE="${SIZE:-1920x1080}"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ffmpeg not found. Install it, or record with OBS and run: make demo" >&2
  exit 1
fi
if [ -z "${DISPLAY:-}" ]; then
  echo "No DISPLAY set — this needs a desktop session. Record with OBS instead." >&2
  exit 1
fi

mkdir -p "$(dirname "$OUT")"

echo "Recording the whole screen to $OUT"
echo "Maximise this terminal now. Starting in 5 seconds…"
sleep 5

ffmpeg -loglevel error -y \
  -video_size "$SIZE" -framerate 30 -f x11grab -i "$DISPLAY" \
  -c:v libx264 -preset ultrafast -pix_fmt yuv420p \
  "$OUT" &
FFMPEG_PID=$!

# Stop the capture however the demo ends, including Ctrl-C.
cleanup() {
  kill -INT "$FFMPEG_PID" 2>/dev/null || true
  wait "$FFMPEG_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

sleep 1
"$HERE/demo.sh"
sleep 2

cleanup
trap - EXIT INT TERM

echo
echo "Saved: $OUT"
echo "Size : $(du -h "$OUT" 2>/dev/null | cut -f1)"
echo
echo "Next: upload to YouTube as UNLISTED, then paste the link into Devpost."
