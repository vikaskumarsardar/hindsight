#!/usr/bin/env python3
"""Render the demo to a video without capturing the screen.

    python3 -I scripts/render-demo.py [output.mp4]

Runs scripts/demo.sh for real, records every output line with the moment it
appeared, then draws those frames as a terminal and encodes them. Nothing is mocked:
every number on screen came from the same commands `make demo` runs.

This exists because screen capture is not always available. `ffmpeg -f x11grab` produces
pure black under a Wayland session even though DISPLAY is set (XWayland's root window is
empty), and a headless shell has no window to film at all. This path works regardless of
display server, and gives a larger, cleaner frame than a typical terminal would.

For an actual screen recording on Wayland, use OBS with its PipeWire source.
"""
import json, os, re, shutil, subprocess, sys, time
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H, PAD, FONT_SIZE = 1920, 1080, 48, 30
TAIL_HOLD = 3.0

BG, FG = (13, 17, 23), (201, 209, 217)
COLORS = {"1;36": (57, 197, 207), "2": (139, 148, 158), "1;32": (63, 185, 80), "0": FG}
ANSI = re.compile(r"\033\[([0-9;]*)m")


def find_font():
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"):
        if os.path.exists(p):
            return p
    return subprocess.run(["fc-match", "-f", "%{file}", "monospace"],
                          capture_output=True, text=True).stdout.strip()


def capture():
    """Run the demo, returning (elapsed_seconds, line) for every line it prints."""
    proc = subprocess.Popen(
        [os.path.join(ROOT, "scripts", "demo.sh")], cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        # Inherit the environment: a stripped PATH picks up a different node and the
        # recorded gate ends on a FAIL that does not happen in a normal shell.
        env={**os.environ, "PACE": os.environ.get("PACE", "1"), "TERM": "xterm-256color"},
        text=True, bufsize=1)
    start, rows = time.time(), []
    for line in proc.stdout:
        rows.append((round(time.time() - start, 3), line.rstrip("\n")))
        print(f"\r  capturing… {rows[-1][0]:5.1f}s, {len(rows)} lines", end="", file=sys.stderr)
    proc.wait()
    print(file=sys.stderr)
    return rows


def segments(line):
    out, pos, colour = [], 0, FG
    for m in ANSI.finditer(line):
        if m.start() > pos:
            out.append((line[pos:m.start()], colour))
        colour = COLORS.get(m.group(1), FG if m.group(1) in ("", "0") else colour)
        pos = m.end()
    if pos < len(line):
        out.append((line[pos:], colour))
    return out


def render(rows, frames_dir):
    font = ImageFont.truetype(find_font(), FONT_SIZE)
    cw = font.getbbox("M")[2] - font.getbbox("M")[0]
    lh = int(FONT_SIZE * 1.34)
    visible = (H - 2 * PAD) // lh

    shutil.rmtree(frames_dir, ignore_errors=True)
    os.makedirs(frames_dir)

    screen, durations = [], []
    for i, (t, line) in enumerate(rows):
        screen.append(line)
        nxt = rows[i + 1][0] if i + 1 < len(rows) else t + TAIL_HOLD
        durations.append(max(0.04, round(nxt - t, 3)))
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        for j, text in enumerate(screen[-visible:]):
            x, y = PAD, PAD + j * lh
            for chunk, colour in segments(text):
                d.text((x, y), chunk, font=font, fill=colour)
                x += len(chunk) * cw
        img.save(f"{frames_dir}/f{i:05d}.png")

    with open(f"{frames_dir}/list.txt", "w", encoding="utf-8") as fh:
        for i, dur in enumerate(durations):
            fh.write(f"file 'f{i:05d}.png'\nduration {dur}\n")
        fh.write(f"file 'f{len(durations) - 1:05d}.png'\n")
    return sum(durations), visible, (W - 2 * PAD) // cw


def main():
    out = os.path.abspath(sys.argv[1] if len(sys.argv) > 1
                          else os.path.expanduser("~/Videos/hindsight-demo.mp4"))
    frames = os.path.join(ROOT, ".demo-frames")

    rows = capture()
    if not rows:
        sys.exit("the demo produced no output")
    gate = [l for _, l in rows if l.startswith("PASS") or l.startswith("BLOCKED")]
    if any(l.startswith("BLOCKED") for l in gate):
        sys.exit("refusing to render: the demo ended on a failing gate. Fix it first —\n"
                 "a video closing on BLOCKED is worse than no video.")

    secs, visible, cols = render(rows, frames)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                    "-i", "list.txt", "-vsync", "vfr", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-r", "15", out],
                   cwd=frames, check=True)
    shutil.rmtree(frames, ignore_errors=True)

    size = os.path.getsize(out)
    print(f"\n  {len(rows)} frames · {secs:.1f}s · {cols} cols × {visible} rows")
    print(f"  wrote {out}  ({size / 1e6:.1f} MB)")
    if size < 500_000:
        print("  WARNING: suspiciously small — check it actually has content.")


if __name__ == "__main__":
    main()
