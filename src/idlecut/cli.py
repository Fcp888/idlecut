"""Command line parsing and exit-code dispatch."""

import argparse
import json
import os
import sys
from importlib import metadata
from pathlib import Path

from . import batch, display
from .runner import budget_bytes, parse_region, process, publish, threshold


PRESETS = {
    "github-readme": dict(format="gif", max_mb="9.5", width=1280, fps=15),
    "github-issue": dict(format="mp4", max_mb="9.5"),
    "discord": dict(format="mp4", max_mb="9.5"),
    "slack": dict(format="mp4", max_mb="15"),
}

_EXAMPLES = """Examples:
  # Quick single-video GIF for a README
  idlecut recording.mp4 -o demo.gif --max-mb 9.5

  # Batch convert a folder with a preset
  idlecut batch ./recordings --out-dir ./demos --preset github-issue --glob "*.mp4" --skip-existing

  # Preview cuts without writing, then export an HTML comparison report
  idlecut recording.mp4 -o demo.gif --dry-run
  idlecut recording.mp4 -o demo.gif --report comparison.html

  # Custom sensitivity, pause threshold, and padding
  idlecut recording.mp4 -o demo.mp4 --noise=-70dB --min-freeze 0.5 --pad 0.25 --mode trim"""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message + " (see --help)")


def _version() -> str:
    try:
        return metadata.version("idlecut")
    except metadata.PackageNotFoundError:
        return "0.4.0"


def _normalize_argv(argv) -> list[str]:
    # argparse otherwise treats a separate negative dB value as an option.
    items = list(argv)
    for i in range(len(items) - 2, -1, -1):
        if items[i] == "--noise" and items[i + 1].lower().endswith("db"):
            items[i:i + 2] = ["--noise=" + items[i + 1]]
    return items


def _execute_command(argv: list[str]) -> str:
    cleaned = [token for token in argv if token != "--dry-run"]
    return display.format_command(["idlecut", *cleaned])


def arguments(argv):
    argv = _normalize_argv(argv)
    inspect = argv[:1] == ["inspect"]
    is_batch = argv[:1] == ["batch"]
    parser = Parser(
        prog="idlecut " + argv[0] if inspect or is_batch else "idlecut",
        description="Detect visual pauses and export a size-checked screen recording.",
        epilog=_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    if not inspect and not is_batch:
        parser.add_argument("-V", "--version", action="version", version=f"idlecut {_version()}")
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
        preset = PRESETS.get(args.preset, {})
        defaults = {"format": "mp4", "width": 1280, "max_mb": "9.5", **preset}
        explicit_fps = args.fps is not None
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
        effective_format = args.format if is_batch else args.output.suffix.lower().lstrip(".")
        if preset.get("fps") is not None and not explicit_fps and effective_format != preset.get("format"):
            args.fps = None
    return args


def main(argv=None) -> int:
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    normalized = _normalize_argv(raw_argv)
    try:
        args = arguments(raw_argv)
        data = batch.run(args, process) if args.batch else process(args)
        if args.json:
            print(json.dumps(data, allow_nan=False))
        elif args.batch:
            execute_cmd = _execute_command(normalized) if args.dry_run else None
            batch.display(data, out_dir=args.out_dir.resolve(), execute_cmd=execute_cmd)
        else:
            color = sys.stdout.isatty() and not args.no_color and "NO_COLOR" not in os.environ
            execute_cmd = _execute_command(normalized) if (not args.inspect and args.dry_run) else None
            audio_requested = bool(getattr(args, "audio", False))
            print(display.format_single(data, color=color, audio_requested=audio_requested,
                                        execute_cmd=execute_cmd))
        return 1 if args.batch and data["failed"] else 0
    except (ValueError, OSError) as exc:
        if "--json" in normalized:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"idlecut: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


__all__ = [
    "PRESETS",
    "Parser",
    "arguments",
    "budget_bytes",
    "main",
    "parse_region",
    "process",
    "publish",
    "threshold",
]
