"""A bounded, deterministic search. No assumptions about monotonic file sizes."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    width: int
    fps: float
    colors: int | None = None
    crf: int | None = None
    quality: int | None = None


def candidates(fmt: str, width: int, fps: float, colors: int = 256) -> Iterator[Settings]:
    """Prefer readable text. Exhaust the ladder, skipping duplicate floor settings."""
    seen = set()
    # Relative width, fps, palette size, H.264 CRF, WebP quality.
    for scale, rate, palette, crf, quality in [
        (1, 1, 256, 20, 85),
        (1, 1, 128, 25, 70),
        (1, .8, 64, 29, 55),
        (.8, .75, 64, 32, 48),
        (.65, .6, 64, 35, 40),
        (.5, .5, 64, 38, 35),
        (.35, .35, 64, 41, 30),
        (0, 0, 64, 45, 25),
    ]:
        w = max(min(width, 320), int(width * scale)) // 2 * 2
        f = max(min(fps, 6), round(fps * rate, 4))
        setting = Settings(
            w, f,
            colors=min(colors, palette) if fmt == "gif" else None,
            crf=crf if fmt == "mp4" else None,
            quality=quality if fmt == "webp" else None,
        )
        if setting not in seen:
            seen.add(setting)
            yield setting


def fit(options: Iterator[Settings], limit: int, encode: Callable[[Settings], Path]) -> list[dict]:
    attempts = []
    for option in options:
        size = encode(option).stat().st_size
        if not size:
            raise ValueError("encoder returned an empty file")
        attempts.append({**asdict(option), "bytes": size})
        if size <= limit:
            return attempts
    smallest = min(row["bytes"] for row in attempts)
    raise ValueError(
        f"cannot fit {limit} bytes after {len(attempts)} attempts "
        f"(smallest {smallest} bytes, final settings {option}). "
        "Increase --max-mb, shorten the clip or try MP4."
    )
