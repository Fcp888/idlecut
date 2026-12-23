"""Local media probing, FFmpeg capability checks and streaming analysis."""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from typing import Iterable


@contextmanager
def scratch(parent: Path):
    if os.name != "nt":
        with tempfile.TemporaryDirectory(prefix=".idlecut-", dir=parent) as name:
            yield Path(name)
        return

    # Windows restricted tokens can lose access to Python 3.13's mode-0700
    # directories. Inherit the destination ACL and require exclusive creation.
    directory = parent / f".idlecut-{uuid.uuid4().hex}"
    directory.mkdir()
    try:
        yield directory
    finally:
        shutil.rmtree(directory)


def _ffmpeg_install_hint() -> str:
    return (
        "Install FFmpeg (both ffmpeg and ffprobe must be on PATH):\n"
        "  Windows: winget install Gyan.FFmpeg\n"
        "  macOS:   brew install ffmpeg\n"
        "  Linux:   sudo apt install ffmpeg"
    )


def run(args: list[str]) -> str:
    try:
        result = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace")
    except FileNotFoundError as exc:
        raise ValueError(f"{args[0]} missing. {_ffmpeg_install_hint()}") from exc
    if result.returncode:
        raise ValueError(f"{args[0]} failed: {result.stderr.strip()[-2000:]}")
    return result.stdout


def require_tools() -> None:
    missing = [exe for exe in ("ffprobe", "ffmpeg") if not shutil.which(exe)]
    if missing:
        lead = (f"{missing[0]} missing."
                if len(missing) == 1
                else f"{missing[0]} missing (also missing {', '.join(missing[1:])}).")
        raise ValueError(f"{lead} {_ffmpeg_install_hint()}")


def capabilities(fmt: str, audio: bool) -> tuple[str, str]:
    version = run(["ffmpeg", "-version"]).splitlines()[0]
    match = re.search(r"version n?(\d+)\.", version)
    script = "-/filter_complex" if match and int(match[1]) >= 7 else "-filter_complex_script"
    encoders = {parts[1] for line in run(["ffmpeg", "-hide_banner", "-encoders"]).splitlines()
                if len(parts := line.split()) > 1}
    codec = {"gif": "gif", "mp4": "libx264", "webp": "libwebp_anim"}[fmt]
    if fmt == "webp" and codec not in encoders:
        codec = "libwebp"
    needed = {codec}
    if fmt == "gif":
        needed.add("png")
    if audio:
        needed.add("aac")
    missing = needed - encoders
    if missing:
        raise ValueError(
            "Install a full FFmpeg build with encoder support for "
            + ", ".join(sorted(missing)) + ".\n" + _ffmpeg_install_hint()
        )
    return codec, script


def _rate(stream: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            rate = float(Fraction(stream.get(key, "0")))
            if rate > 0:
                return rate
        except (ValueError, ZeroDivisionError):
            pass
    return 0.0


def _opt_float(value) -> float | None:
    if value in (None, "", "N/A"):
        return None
    try:
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    except (TypeError, ValueError):
        return None


def probe(source: Path) -> dict:
    info = json.loads(run(["ffprobe", "-v", "error", "-of", "json", "-show_format",
                           "-show_streams", str(source)]))
    streams = info.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise ValueError("no video stream found")
    audio = next((s for s in streams if s["codec_type"] == "audio"), {})
    duration = _opt_float(video.get("duration")) or _opt_float(info.get("format", {}).get("duration")) or 0.0
    if duration <= 0 or not math.isfinite(duration):
        raise ValueError("cannot determine video duration")
    width, height = video["width"], video["height"]
    if any(abs(side.get("rotation", 0)) % 180 == 90 for side in video.get("side_data_list", [])):
        width, height = height, width
    a_start = _opt_float(audio.get("start_time")) or 0.0
    v_start = _opt_float(video.get("start_time")) or 0.0
    return dict(width=width, height=height, duration=duration, fps=_rate(video),
                video_codec=video["codec_name"], audio_codec=audio.get("codec_name"),
                has_audio=bool(audio), pixel_format=video.get("pix_fmt"), bytes=source.stat().st_size,
                video_index=video["index"],
                audio_offset=a_start - v_start if audio else 0.0)


def parse_metadata(lines: Iterable[str], duration: float, width: int, height: int, margin: int):
    freezes = []
    start = None
    edges = {}
    for line in lines:
        key, _, value = line.strip().partition("=")
        if key == "lavfi.freezedetect.freeze_start":
            start = float(value)
        elif key == "lavfi.freezedetect.freeze_end" and start is not None:
            freezes.append((start, float(value)))
            start = None
        elif key.startswith("lavfi.cropdetect."):
            side = key.rsplit(".", 1)[1]
            if side in {"x1", "x2", "y1", "y2"}:
                # Keep the union across frames. x2 and y2 are inclusive.
                merge = min if side.endswith("1") else max
                edges[side] = merge(int(value), edges.get(side, int(value)))
    if start is not None:
        freezes.append((start, duration))

    crop = None
    if len(edges) == 4:
        x = max(0, (edges["x1"] - margin) // 2 * 2)
        y = max(0, (edges["y1"] - margin) // 2 * 2)
        w = min(width, edges["x2"] + margin + 2) // 2 * 2 - x
        h = min(height, edges["y2"] + margin + 2) // 2 * 2 - y
        if w >= width / 2 and h >= height / 2 and (w < width - 1 or h < height - 1):
            crop = dict(width=w, height=h, x=x, y=y)
    return freezes, crop


def analyze(source: Path, info: dict, noise: float, minimum: float, crop: bool, margin: int,
            ignore_regions: list[tuple[int, int, int, int]] | None = None):
    filters = ["setpts=PTS-STARTPTS"]
    if crop:
        filters.append("cropdetect=limit=0.094118:round=2:skip=0")
    for x, y, w, h in (ignore_regions or ()):
        # Mask noisy areas (e.g. clocks/spinners) during analysis only; exported pixels stay intact.
        filters.append(f"drawbox=x={x}:y={y}:w={w}:h={h}:color=black@1:t=fill")
    filters.append(f"freezedetect=n={noise:.12f}:d={minimum:.6f}")
    filters.append("metadata=mode=print:file=-")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-map",
           f"0:{info['video_index']}", "-vf", ",".join(filters), "-f", "null", "-"]
    # Keep per-frame metadata out of memory even for long recordings.
    try:
        with tempfile.TemporaryFile() as log:
            with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log,
                                  encoding="utf-8", errors="replace") as proc:
                result = parse_metadata(proc.stdout, info["duration"], info["width"], info["height"], margin)
                if proc.wait():
                    log.seek(0)
                    raise ValueError("analysis failed: " + log.read().decode(errors="replace")[-2000:])
    except FileNotFoundError as exc:
        raise ValueError(f"ffmpeg missing. {_ffmpeg_install_hint()}") from exc
    return result


def webp_duration(path: Path) -> float | None:
    """Sum ANMF delays when ffprobe has no WebP animation duration."""
    millis = 0
    with path.open("rb") as stream:
        header = stream.read(12)
        if header[:4] != b"RIFF" or header[8:] != b"WEBP":
            raise ValueError("invalid WebP file")
        while chunk := stream.read(8):
            size = int.from_bytes(chunk[4:], "little")
            end = stream.tell() + size + size % 2
            if chunk[:4] == b"ANMF":
                millis += int.from_bytes(stream.read(16)[12:15], "little")
            stream.seek(end)
    return millis / 1000 if millis else None
