"""Command line orchestration. Only publish a candidate after measuring it."""

import argparse
import json
import math
import os
import shlex
import subprocess
import sys
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import batch, cutplan, media, report
from .budget import candidates, fit
from .encode import make_plan
from .timeline import build_timeline


PRESETS = {
    "github-readme": dict(format="gif", max_mb="9.5", width=1280, fps=15),
    "github-issue": dict(format="mp4", max_mb="9.5"),
    "discord": dict(format="mp4", max_mb="9.5"),
    "slack": dict(format="mp4", max_mb="15"),
}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message + " (see --help)")


def arguments(argv):
    # argparse otherwise treats a separate negative dB value as an option.
    argv = list(argv)
    for i in range(len(argv) - 2, -1, -1):
        if argv[i] == "--noise" and argv[i + 1].lower().endswith("db"):
            argv[i:i + 2] = ["--noise=" + argv[i + 1]]
    inspect = argv[:1] == ["inspect"]
    is_batch = argv[:1] == ["batch"]
    parser = Parser(
        prog="idlecut " + argv[0] if inspect or is_batch else "idlecut",
        description="Detect visual pauses and export a size-checked screen recording.",
        epilog="Preview with idlecut inspect INPUT. Convert a folder with idlecut batch DIR --out-dir OUT.",
    )
    parser.add_argument("input", type=Path, metavar="INPUT_DIR" if is_batch else "INPUT")
    parser.add_argument("--noise", default="-60dB", help="freeze threshold, e.g. --noise=-70dB or 0.003")
    parser.add_argument("--min-freeze", type=float, default=.8, help="minimum pause in seconds (0.8)")
    parser.add_argument("--min-active", type=float, default=.1, help="merge pauses across shorter gaps (0.1)")
    parser.add_argument("--pad", type=float, default=.15, help="seconds protected beside motion (0.15)")
    parser.add_argument("--mode", choices=["speedup", "trim", "drop"], default="speedup")
    parser.add_argument("--idle-speed", type=float, default=8, help="speed multiplier (8)")
    parser.add_argument("--max-idle", type=float, help="seconds per pause, default 0.35 in trim mode")
    parser.add_argument("--crop", action=argparse.BooleanOptionalAction, default=False,
                        help="detect and remove dark borders (off by default)")
    parser.add_argument("--crop-margin", type=int, default=8, help="border safety margin in pixels (8)")
    parser.add_argument("--ignore-region", action="append", default=[], metavar="X,Y,W,H",
                        help="mask noisy rectangle during freeze detection only (repeatable)")
    parser.add_argument("--json", action="store_true", help="print a single JSON object")
    parser.add_argument("--no-color", action="store_true", help="disable ANSI output")
    parser.set_defaults(plan=None, save_plan=None)
    if inspect:
        parser.add_argument("--save-plan", type=Path, metavar="FILE", help="save an editable JSON cut plan")
        parser.add_argument("--force", action="store_true", help="replace an existing cut plan")
    else:
        parser.add_argument("--preset", choices=PRESETS, help="set export defaults (explicit flags win)")
        if is_batch:
            parser.add_argument("--out-dir", type=Path, required=True, help="destination folder")
            parser.add_argument("--format", choices=["gif", "mp4", "webp"], help="output format (default MP4)")
            parser.add_argument("--glob", default="*", help='filename filter, e.g. "*.mp4" (non-recursive)')
            parser.set_defaults(report=None)
        else:
            parser.add_argument("-o", "--output", type=Path,
                                help="GIF, WebP or MP4 destination (with preset: INPUT_STEM.idlecut.EXT)")
            parser.add_argument("--report", type=Path, help="offline HTML comparison")
            parser.add_argument("--plan", type=Path, metavar="FILE",
                                help="use a saved JSON cut plan instead of detection and automatic edits")
        parser.add_argument("--audio", action=argparse.BooleanOptionalAction, default=False,
                            help="keep and retime audio for MP4 (default muted)")
        parser.add_argument("--width", type=int, help="maximum starting width (1280)")
        parser.add_argument("--fps", type=float, help="starting fps (15 for images, source rate for MP4)")
        parser.add_argument("--colors", type=int, default=256, help="initial GIF palette (4 to 256)")
        parser.add_argument("--dither", choices=["none", "bayer", "sierra2_4a", "floyd_steinberg"],
                            default="bayer", help="GIF dithering (bayer)")
        parser.add_argument("--max-mb", help="hard size limit in MiB (9.5 unless preset overrides)")
        parser.add_argument("--dry-run", action="store_true", help="print the first encode plan without writing")
        existing = parser.add_mutually_exclusive_group()
        existing.add_argument("--force", action="store_true", help="replace existing output or report")
        if is_batch:
            existing.add_argument("--skip-existing", action="store_true", help="skip existing output files")
    args = parser.parse_args(argv[1:] if inspect or is_batch else argv)
    args.inspect = inspect
    args.batch = is_batch
    if not inspect:
        defaults = {"format": "mp4", "width": 1280, "max_mb": "9.5", **PRESETS.get(args.preset, {})}
        for key, value in defaults.items():
            if getattr(args, key, None) is None:
                setattr(args, key, value)
        if not is_batch:
            if args.output is None:
                if not args.preset:
                    parser.error("provide -o/--output or --preset")
                args.output = args.input.with_suffix(f".idlecut.{args.format}")
            elif args.preset and not args.output.suffix:
                args.output = args.output.with_suffix("." + args.format)
    return args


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


def validate_destinations(args, *destinations):
    paths = {args.input.resolve()}
    if args.plan:
        paths.add(args.plan.resolve())
    for path in filter(None, destinations):
        if path.resolve() in paths or path.is_symlink() or path.is_dir():
            raise ValueError(f"unsafe or overlapping output path: {path}")
        if path.exists() and not args.force and (args.inspect or args.batch or not args.dry_run):
            raise ValueError(f"{path} already exists (use --force)")
        paths.add(path.resolve())


def validate(args):
    if not args.input.is_file():
        raise ValueError(f"input file not found: {args.input}")
    if args.plan:
        if not args.plan.is_file():
            raise ValueError(f"cut plan not found: {args.plan}")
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


def publish(candidate: Path, destination: Path, force: bool):
    # A destination can appear while FFmpeg runs. Only --force may replace it.
    if force:
        candidate.replace(destination)
    elif os.name == "nt":
        candidate.rename(destination)  # Windows refuses to rename over an existing file.
    else:
        destination.hardlink_to(candidate)  # scratch cleanup unlinks the original name.


def process(args):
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
        hint = "Keep at least one segment at speed 1." if args.plan else "Try --mode trim."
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


def display(data: dict, color: bool):
    info = data["input"]
    title = "idlecut"
    if color:
        title = "\033[1;36midlecut\033[0m"
    print(f"{title}  {info['width']}x{info['height']} @ {info['fps']:.3f} fps  "
          f"{info['video_codec']} {info['pixel_format']}  audio: {info['audio_codec'] or 'none'}  "
          f"{info['bytes']:,} bytes")
    origin = f"Plan: {data['plan']}" if "plan" in data else f"Detected {len(data['freezes'])} pauses"
    print(f"{origin}  |  crop: {data['crop'] or 'off'}")
    for start, end in data["freezes"]:
        print(f"  freeze {start:.3f} - {end:.3f}s")
    print("Edit timeline (source seconds)")
    for segment in data["timeline"]:
        speed = f"{segment['speed']:.2f}x" if segment['speed'] else "drop"
        print(f"  {segment['start']:9.3f} - {segment['end']:9.3f}  {segment['kind']:6}  {speed}")
    print(f"Estimate: {info['duration']:.3f}s -> {data['estimated_duration']:.3f}s "
          f"({data['estimated_savings_pct']:.1f}% shorter)")
    if "saved_plan" in data:
        print("Saved plan:", data["saved_plan"])
    if "commands" in data:
        print("First attempt (.idlecut-PREVIEW stands for a temporary directory):")
        for path, body in data["scripts"].items():
            print(f"# {path}\n{body}")
        for cmd in data["commands"]:
            print(subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd))
        print(f"Publish to {data['destination']} if <= {data['budget_bytes']} bytes, otherwise retry.")
    if "output" in data:
        out = data["output"]
        seconds = f"{out['duration']:.3f}s" if out["duration"] else "still"
        print(f"{out['path']}  {seconds}  {out['bytes']:,} / {data['budget_bytes']:,} bytes  "
              f"({len(data['attempts'])} attempts)")
    if "report" in data:
        print("Report:", data["report"])


def main(argv=None) -> int:
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = arguments(argv)
        data = batch.run(args, process) if args.batch else process(args)
        if args.json:
            print(json.dumps(data, allow_nan=False))
        elif args.batch:
            batch.display(data)
        else:
            display(data, sys.stdout.isatty() and not args.no_color and "NO_COLOR" not in os.environ)
        return 1 if args.batch and data["failed"] else 0
    except (ValueError, OSError) as exc:
        if "--json" in argv:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"idlecut: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
