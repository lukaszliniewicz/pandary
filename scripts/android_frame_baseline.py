#!/usr/bin/env python3
"""Measure Android frame times for one app flow through `dumpsys gfxinfo`.

Read-only on the device: it resets and reads the app's frame statistics and sends
swipe or tap input, nothing else. Put the app on the screen to measure first, then:

    scripts/android_frame_baseline.py --serial SERIAL scroll --swipes 20
    scripts/android_frame_baseline.py --serial SERIAL taps --points 540,900 540,1300

`scroll` swipes up and then back down over the middle of the screen. `taps` taps each
point, waits, then presses Back, which measures opening a record from a list and
returning. Prefer `--back-point` with the on-screen Back button: an injected key gets
no input boost, so the return frames land on slow cores and look worse than a thumb.

The report counts frames over the stall threshold from the histogram, which covers
every frame since the reset (framestats keeps only the last 120). Its
buckets are a few milliseconds wide near 100 ms, so the count errs towards more
frames, not fewer. Emulators with software rendering give meaningless figures.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time

DEFAULT_PACKAGE = "io.github.lukaszliniewicz.pandary"


def adb(serial: str, *args: str) -> str:
    result = subprocess.run(
        ["adb", "-s", serial, *args], check=True, capture_output=True, text=True
    )
    return result.stdout


def screen_size(serial: str) -> tuple[int, int]:
    match = re.search(r"(\d+)x(\d+)", adb(serial, "shell", "wm", "size").splitlines()[-1])
    if match is None:
        raise SystemExit("could not read the screen size")
    return int(match.group(1)), int(match.group(2))


def parse_gfxinfo(text: str, threshold_ms: int) -> dict[str, object]:
    def number(label: str) -> int | None:
        match = re.search(rf"^{re.escape(label)}: (\d+)", text, re.MULTILINE)
        return int(match.group(1)) if match else None

    def percentile(label: str) -> int | None:
        match = re.search(rf"^{re.escape(label)}: (\d+)ms", text, re.MULTILINE)
        return int(match.group(1)) if match else None

    histogram_match = re.search(r"^HISTOGRAM: (.+)$", text, re.MULTILINE)
    if histogram_match is None:
        raise SystemExit("gfxinfo has no histogram: is the app on screen and rendering?")
    buckets = [
        (int(ms), int(count))
        for ms, count in re.findall(r"(\d+)ms=(\d+)", histogram_match.group(1))
    ]
    over = sum(count for ms, count in buckets if ms > threshold_ms)
    slowest = max((ms for ms, count in buckets if count), default=0)
    return {
        "frames": number("Total frames rendered"),
        "janky_frames": number("Janky frames"),
        "p50_ms": percentile("50th percentile"),
        "p90_ms": percentile("90th percentile"),
        "p95_ms": percentile("95th percentile"),
        "p99_ms": percentile("99th percentile"),
        "slow_ui_thread": number("Number Slow UI thread"),
        "missed_vsync": number("Number Missed Vsync"),
        f"frames_over_{threshold_ms}ms": over,
        "slowest_bucket_ms": slowest,
    }


def run_scroll(serial: str, swipes: int, pause: float) -> None:
    width, height = screen_size(serial)
    x = width // 2
    low, high = int(height * 0.75), int(height * 0.3)
    for direction in ("up", "down"):
        for _ in range(swipes):
            start, end = (low, high) if direction == "up" else (high, low)
            adb(serial, "shell", "input", "swipe", str(x), str(start), str(x), str(end), "250")
            time.sleep(pause)


def run_taps(
    serial: str, points: list[tuple[int, int]], settle: float, back: tuple[int, int] | None
) -> None:
    for x, y in points:
        adb(serial, "shell", "input", "tap", str(x), str(y))
        time.sleep(settle)
        if back is None:
            adb(serial, "shell", "input", "keyevent", "KEYCODE_BACK")
        else:
            adb(serial, "shell", "input", "tap", str(back[0]), str(back[1]))
        time.sleep(settle)


def point(value: str) -> tuple[int, int]:
    x, _, y = value.partition(",")
    return int(x), int(y)


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure Android frame times for one app flow.")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--package", default=DEFAULT_PACKAGE)
    parser.add_argument("--threshold-ms", type=int, default=100)
    sub = parser.add_subparsers(dest="flow", required=True)
    scroll = sub.add_parser("scroll")
    scroll.add_argument("--swipes", type=int, default=20)
    scroll.add_argument("--pause", type=float, default=0.6)
    taps = sub.add_parser("taps")
    taps.add_argument("--points", type=point, nargs="+", required=True)
    taps.add_argument("--settle", type=float, default=2.0)
    taps.add_argument(
        "--back-point",
        type=point,
        help="tap this point (the on-screen Back button) instead of sending a Back key; "
        "a touch gets the input boost a key event does not",
    )
    args = parser.parse_args()

    adb(args.serial, "shell", "dumpsys", "gfxinfo", args.package, "reset")
    if args.flow == "scroll":
        run_scroll(args.serial, args.swipes, args.pause)
    else:
        run_taps(args.serial, args.points, args.settle, args.back_point)
    time.sleep(1.0)
    report = parse_gfxinfo(
        adb(args.serial, "shell", "dumpsys", "gfxinfo", args.package), args.threshold_ms
    )
    report["flow"] = args.flow
    json.dump(report, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
