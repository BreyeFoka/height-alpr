#!/usr/bin/env python3
"""Shared camera stream producer.

Produces rolling JPEG frames in LIVE_DIR using a single camera process.
Both the ALPR controller and dashboard consume these frames.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

LIVE_DIR = Path(os.getenv("LIVE_DIR", "/tmp/height-alpr/live"))
LIVE_WIDTH = int(os.getenv("LIVE_WIDTH", "1280"))
LIVE_HEIGHT = int(os.getenv("LIVE_HEIGHT", "720"))
LIVE_FPS = int(os.getenv("LIVE_FPS", "12"))
LIVE_SEGMENT_MS = int(os.getenv("LIVE_SEGMENT_MS", "120"))


def main() -> None:
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    output_pattern = str(LIVE_DIR / "frame-%06d.jpg")

    cmd = [
        "rpicam-vid",
        "--timeout",
        "0",
        "--nopreview",
        "--codec",
        "mjpeg",
        "--width",
        str(LIVE_WIDTH),
        "--height",
        str(LIVE_HEIGHT),
        "--framerate",
        str(LIVE_FPS),
        "--segment",
        str(LIVE_SEGMENT_MS),
        "--output",
        output_pattern,
    ]

    print("Starting shared camera stream...")
    print("Output:", output_pattern)
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
