"""Build an edit decision list in source seconds, independent of FFmpeg."""

import math
from dataclasses import asdict, dataclass
from typing import Iterable, Literal


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    kind: Literal["active", "idle"]
    speed: float | None  # None means the interval is removed.
    locked: bool | None = None  # Optional editor annotation. Speed controls playback.

    def as_dict(self) -> dict:
        row = asdict(self)
        if self.locked is None:
            del row["locked"]
        return row

    @property
    def duration(self) -> float:
        return (self.end - self.start) / self.speed if self.speed else 0.0


def build_timeline(
    freezes: Iterable[tuple[float, float]],
    duration: float,
    *,
    mode: str = "speedup",
    idle_speed: float = 8,
    max_idle: float | None = None,
    pad: float = 0.15,
    min_active_s: float = 0.1,
) -> list[Segment]:
    """Merge before padding. Keep the source partition intact even in drop mode."""
    if mode not in {"speedup", "trim", "drop"}:
        raise ValueError("unknown idle mode")
    if mode == "trim" and max_idle is None:
        max_idle = 0.35
    values = [duration, idle_speed, pad, min_active_s]
    if not all(map(math.isfinite, values)) or min(duration, pad, min_active_s) < 0 or idle_speed < 1:
        raise ValueError("invalid duration, speed or padding")
    if max_idle is not None and (not math.isfinite(max_idle) or max_idle <= 0):
        raise ValueError("max_idle must be positive")

    merged: list[tuple[float, float]] = []
    for start, end in sorted(freezes):
        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError("non-finite freeze boundary")
        start, end = max(0.0, start), min(duration, end)
        if start >= end:
            continue
        if merged and (start <= merged[-1][1] or start < merged[-1][1] + min_active_s):
            left, right = merged.pop()
            start, end = left, max(right, end)
        merged.append((start, end))

    result = []
    cursor = 0.0
    for start, end in merged:
        # There is no adjacent motion to protect at the file boundaries.
        if start > 0:
            start += pad
        if end < duration:
            end -= pad
        if end <= start:
            continue
        if cursor < start:
            result.append(Segment(cursor, start, "active", 1.0))
        speed = idle_speed if mode == "speedup" else 1.0
        if max_idle is not None:
            speed = max(speed, (end - start) / max_idle)
        result.append(Segment(start, end, "idle", None if mode == "drop" else speed))
        cursor = end
    if cursor < duration:
        result.append(Segment(cursor, duration, "active", 1.0))
    return result


def atempo_factors(speed: float) -> list[float]:
    """Factor playback rate into the portable, pitch-preserving range."""
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError("audio speed must be finite and positive")
    factors = []
    while speed > 2 or speed < 0.5:
        factor = 2.0 if speed > 2 else 0.5
        factors.append(factor)
        speed /= factor
    if speed != 1:
        factors.append(speed)
    return factors
