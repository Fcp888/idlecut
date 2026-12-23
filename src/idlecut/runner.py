"""Validation, atomic publishing, and single-file execution pipeline."""

import math
import os
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import cutplan, media, report
from .budget import candidates, fit
from .encode import make_plan
from .timeline import build_timeline


def threshold(value: str) -> float:
    try:
        if value.lower().endswith("db"):
            value = 10 ** (float(value[:-2]) / 20)
        number = float(value)
        if math.isfinite(number) and 0 <= number <= 1:
            return number
    except (ValueError, OverflowError):
        pass
    raise ValueError("--noise must be in [0,1] or a non-positive dB value")


def budget_bytes(value: str) -> int:
    try:
        amount = Decimal(value)
        if amount.is_finite() and 0 < amount < 10**12:
            return int(amount * 1048576)
    except InvalidOperation:
        pass
    raise ValueError("--max-mb must be a positive number below 1e12")


def parse_region(value: str) -> tuple[int, int, int, int]:
    parts = [p.strip() for p in value.split(",")]
    if len(parts) != 4:
        raise ValueError(f"--ignore-region expects X,Y,W,H integers, got {value!r}")
    try:
        x, y, w, h = (int(p) for p in parts)
    except ValueError as exc:
        raise ValueError(f"--ignore-region expects integer coordinates, got {value!r}") from exc
    if x < 0 or y < 0 or w < 1 or h < 1:
        raise ValueError(f"--ignore-region requires x>=0, y>=0, w>=1, h>=1, got {value!r}")
    return (x, y, w, h)


def validate_destinations(args, *destinations: Path | None) -> None:
    paths = {args.input.resolve()}
    if args.plan:
        paths.add(args.plan.resolve())
    for path in filter(None, destinations):
        if path.resolve() in paths or path.is_symlink() or path.is_dir():
            raise ValueError(f"unsafe or overlapping output path: {path}")
        if path.exists() and not args.force and (args.inspect or args.batch or not args.dry_run):
            raise ValueError(f"{path} already exists (use --force to overwrite)")
        paths.add(path.resolve())


def validate(args) -> None:
    if not args.input.exists():
        raise ValueError(f"input file not found: {args.input}. Check the path and wrap spaces in quotes.")
    if args.input.is_dir():
        raise ValueError(
            f"input path is a directory: {args.input}. "
            f"Use 'idlecut batch \"{args.input}\" --out-dir OUT' to convert a folder."
        )
    if not args.input.is_file():
        raise ValueError(f"input file not found: {args.input}. Check the path and wrap spaces in quotes.")
    if args.plan:
        if not args.plan.is_file():
            raise ValueError(f"cut plan not found: {args.plan}. Check the path or run 'idlecut inspect --save-plan'.")
    elif not math.isfinite(args.min_freeze) or args.min_freeze < .000001 or args.crop_margin < 0:
        raise ValueError("expected positive --min-freeze and nonnegative --crop-margin")
    if args.inspect:
        validate_destinations(args, args.save_plan)
        return
    budget_bytes(args.max_mb)
    if not args.plan:
        if not math.isfinite(args.idle_speed) or args.idle_speed <= 0:
            raise ValueError("--idle-speed must be a finite positive number")
        if not math.isfinite(args.pad) or args.pad < 0 or not math.isfinite(args.min_active) or args.min_active < 0:
            raise ValueError("--pad and --min-active must be nonnegative finite numbers")
        if args.max_idle is not None and (not math.isfinite(args.max_idle) or args.max_idle <= 0):
            raise ValueError("--max-idle must be a finite positive number")
    if args.width < 2 or not 4 <= args.colors <= 256:
        raise ValueError("expected --width >= 2 and --colors between 4 and 256")
    if args.fps is not None and not 0.01 <= args.fps <= 240:
        raise ValueError("--fps must be between 0.01 and 240")
    fmt = args.output.suffix.lower().lstrip(".")
    if fmt not in {"gif", "mp4", "webp"}:
        raise ValueError("output extension must be .gif, .mp4 or .webp")
    if args.audio and fmt != "mp4":
        raise ValueError("--audio requires MP4")
    if args.report and args.report.suffix.lower() not in {".html", ".htm"}:
        raise ValueError("--report must be an HTML path")
    validate_destinations(args, args.output, args.report)


def publish(candidate: Path, destination: Path, force: bool) -> None:
    # A destination can appear while FFmpeg runs. Only --force may replace it.
    if force:
        candidate.replace(destination)
    elif os.name == "nt":
        candidate.rename(destination)  # Windows refuses to rename over an existing file.
    else:
        destination.hardlink_to(candidate)  # scratch cleanup unlinks the original name.


def process(args) -> dict:
    validate(args)
    media.require_tools()
    source = args.input.resolve()
    info = media.probe(source)
    if args.plan:
        freezes, regions = [], []
        crop, segments = cutplan.load(args.plan, source, info)
    else:
        regions = [parse_region(r) for r in args.ignore_region]
        for x, y, w, h in regions:
            if x >= info["width"] or y >= info["height"]:
                raise ValueError(f"--ignore-region {x},{y},{w},{h} starts outside {info['width']}x{info['height']} video")
        freezes, crop = media.analyze(source, info, threshold(args.noise),
                                      args.min_freeze, args.crop, args.crop_margin,
                                      ignore_regions=regions)
        segments = build_timeline(freezes, info["duration"], mode=args.mode, idle_speed=args.idle_speed,
                                  max_idle=args.max_idle, pad=args.pad, min_active_s=args.min_active)
    duration = sum(s.duration for s in segments)
    result = dict(input=dict(info, path=str(source)), freezes=freezes, crop=crop,
                  ignore_regions=[dict(x=x, y=y, width=w, height=h) for x, y, w, h in regions],
                  timeline=[s.as_dict() for s in segments], estimated_duration=duration,
                  estimated_savings_pct=100 * (1 - duration / info["duration"]))
    if args.save_plan:
        dest = args.save_plan
        dest.parent.mkdir(parents=True, exist_ok=True)
        with media.scratch(dest.parent) as folder:
            candidate = folder / "plan.json"
            cutplan.save(candidate, source, info, crop, segments)
            publish(candidate, dest, args.force)
        result["saved_plan"] = str(dest.resolve())
    if args.inspect:
        return result
    if args.plan:
        result["plan"] = str(args.plan.resolve())
    if duration < 1 / 48000:
        hint = "Keep at least one segment at speed 1." if args.plan else "Try --mode trim or --mode speedup."
        raise ValueError(f"edit removes the entire recording or leaves less than one audio sample. {hint}")
    output = args.output.resolve()
    fmt = output.suffix.lower()[1:]
    audio = args.audio and info["has_audio"]
    codec, flag = media.capabilities(fmt, audio)
    width = min(args.width, (crop or info)["width"])
    fps = args.fps or (min(info["fps"] or 30, 120) if fmt == "mp4" else 15)
    if width < 2 or (fmt == "gif" and fps > 50):
        raise ValueError("width must be >= 2 and GIF fps <= 50")
    limit = budget_bytes(args.max_mb)
    result.update(budget_bytes=limit, audio=audio)
    options = list(candidates(fmt, width, fps, args.colors))

    def plan(folder, setting):
        return make_plan(source, folder, fmt, info, crop, segments, setting, codec, flag, audio, args.dither)

    if args.dry_run:
        first = plan(output.parent / ".idlecut-PREVIEW", options[0])
        result.update(commands=first.commands, scripts=first.scripts,
                      candidates=[asdict(opt) for opt in options], destination=str(output))
        return result

    output.parent.mkdir(parents=True, exist_ok=True)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
    with media.scratch(output.parent) as folder:
        attempts = fit(iter(options), limit, lambda setting: plan(folder, setting).execute())
        candidate = folder / f"candidate.{fmt}"
        measured = media.webp_duration(candidate) if fmt == "webp" else media.probe(candidate)["duration"]
        result.update(attempts=attempts, output=dict(path=str(output), duration=measured,
                                                   bytes=candidate.stat().st_size))
        publish(candidate, output, args.force)
    if args.report:
        result["report"] = str(args.report.resolve())
        with media.scratch(args.report.resolve().parent) as tmp:
            html = tmp / "report.html"
            html.write_text(report.render(result, tmp.parent), encoding="utf-8")
            publish(html, args.report, args.force)
    return result
