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
# DISPLAY is set under Wayland too, via XWayland, but x11grab then captures XWayland's
# root window -- which is empty. The result is a correctly-sized, correctly-timed video
# of pure black, with no error. Refuse instead of producing that.
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; then
  cat >&2 <<'MSG'
This is a Wayland session, and ffmpeg's x11grab cannot capture it: it would write a
video of pure black without reporting any error.

Two ways forward:

  1. OBS (installed): add a "Screen Capture (PipeWire)" source, start recording,
     then run `make demo` in a maximised terminal and stop when it ends.

  2. `make render-demo` — renders the real demo output to a video without capturing
     the screen at all. Works on any display server.
MSG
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
