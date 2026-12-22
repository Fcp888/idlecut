"""Deterministic motion, a three-second pause, motion and a two-second EOF pause."""

import subprocess
from pathlib import Path


def recording(path: Path, audio: bool = True):
    graph = (
        "testsrc2=size=480x270:rate=20:duration=1.5,tpad=stop_mode=clone:stop_duration=3[a];"
        "testsrc2=size=480x270:rate=20:duration=1.5,hflip,tpad=stop_mode=clone:stop_duration=2[b];"
        "[a][b]concat=n=2:v=1:a=0,pad=520:310:20:20:black"
    )
    cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i", graph]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=8", "-c:a", "aac"]
    subprocess.run(cmd + ["-c:v", "libx264", "-crf", "16", "-threads", "1",
                          "-pix_fmt", "yuv420p", str(path)], check=True)
