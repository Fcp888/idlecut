"""Editable source-time decisions. Plans never contain FFmpeg commands or paths."""

import hashlib
import json
import math
from pathlib import Path

from .timeline import Segment


def _fingerprint(source: Path) -> str:
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def save(path: Path, source: Path, info: dict, crop: dict | None, segments: list[Segment]):
    metadata = {key: info[key] for key in ("width", "height", "duration", "bytes")}
    metadata["fingerprint"] = _fingerprint(source)
    data = dict(schemaVersion=1, source=metadata, crop=crop, segments=[s.as_dict() for s in segments])
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate key {key!r}")
        obj[key] = value
    return obj


def _fields(obj, name, required, optional=()):
    if not isinstance(obj, dict):
        raise ValueError(f"{name} must be an object")
    missing = required - obj.keys()
    extra = obj.keys() - required - set(optional)
    if missing or extra:
        raise ValueError(f"{name}: missing {sorted(missing)}, unexpected {sorted(extra)}")


def _number(value, name):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return value


def _segments(rows, duration: float) -> list[Segment]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("segments must be a nonempty array")
    segments = []
    cursor = 0.0
    for index, row in enumerate(rows):
        name = f"segments[{index}]"
        _fields(row, name, {"start", "end", "kind", "speed"}, {"locked"})
        start = _number(row["start"], f"{name}.start")
        end = _number(row["end"], f"{name}.end")
        if start != cursor:
            raise ValueError(f"{name}.start must equal {cursor} (no gaps or overlaps)")
        if not start < end <= duration:
            raise ValueError(f"{name}.end must be after start and within {duration}s")
        if row["kind"] not in ("active", "idle"):
            raise ValueError(f"{name}.kind must be active or idle")
        if "locked" in row and not isinstance(row["locked"], bool):
            raise ValueError(f"{name}.locked must be boolean")
        if row["speed"] is not None and _number(row["speed"], f"{name}.speed") <= 0:
            raise ValueError(f"{name}.speed must be positive or null")
        segments.append(Segment(**row))
        cursor = end
    if cursor != duration:
        raise ValueError(f"segments must cover the full {duration}s recording")
    # The render graph uses signed 64-bit microsecond timestamps (AVTB).
    if sum(s.duration for s in segments) * 1_000_000 >= 2**63:
        raise ValueError("edited duration exceeds the FFmpeg timestamp range")
    return segments


def load(path: Path, source: Path, info: dict) -> tuple[dict | None, list[Segment]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_keys)
        _fields(data, "plan", {"schemaVersion", "source", "crop", "segments"})
        if type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1:
            raise ValueError("expected schemaVersion 1")
        meta = data["source"]
        _fields(meta, "source", {"width", "height", "duration", "bytes", "fingerprint"})
        for key in ("width", "height", "bytes"):
            if type(meta[key]) is not int or meta[key] != info[key]:
                raise ValueError(f"source.{key} does not match the recording")
        if _number(meta["duration"], "source.duration") != info["duration"]:
            raise ValueError("source.duration does not match the recording")

        crop = data["crop"]
        if crop is not None:
            _fields(crop, "crop", {"x", "y", "width", "height"})
            if any(type(v) is not int for v in crop.values()):
                raise ValueError("crop coordinates and dimensions must be integers")
            for origin, size in (("x", "width"), ("y", "height")):
                if crop[origin] < 0 or crop[size] < 2 or crop[origin] + crop[size] > info[size]:
                    raise ValueError(f"invalid crop {origin} or {size} for this recording")
        segments = _segments(data["segments"], info["duration"])
        if meta["fingerprint"] != _fingerprint(source):
            raise ValueError("source fingerprint does not match the recording")
        return crop, segments
    except (ValueError, OverflowError, RecursionError) as exc:
        raise ValueError(f"invalid cut plan {path}: {exc}") from exc
