"""Sequential folder exports with one compact result per recording."""

from collections import Counter
from copy import copy
from fnmatch import fnmatchcase
from pathlib import Path


from .display import format_batch


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpg", ".mpeg", ".wmv", ".flv"}


def run(args, process) -> dict:
    if not args.input.exists():
        raise ValueError(f"input directory not found: {args.input}. Check the path and wrap spaces in quotes.")
    if not args.input.is_dir():
        raise ValueError(
            f"input path is a file, not a directory: {args.input}. "
            "Omit 'batch' to process a single video."
        )
    if args.out_dir.exists() and not args.out_dir.is_dir():
        raise ValueError(f"not an output directory: {args.out_dir}")
    if not args.glob or "/" in args.glob or "\\" in args.glob:
        raise ValueError("--glob must be a filename pattern, e.g. *.mp4")

    # Snapshot before writing. Two different inputs must never replace each
    # other's results, even with --force (case-insensitive for Windows/macOS APFS).
    pattern = args.glob.casefold()
    sources = sorted((p for p in args.input.iterdir()
                      if not p.name.startswith("._") and p.suffix.lower() in VIDEO_EXTENSIONS
                      and fnmatchcase(p.name.casefold(), pattern)
                      and p.is_file()), key=lambda p: (p.name.casefold(), p.name))
    jobs = [(p, args.out_dir / f"{p.stem}.{args.format}") for p in sources]
    dest_key = lambda p: (p.parent.resolve(), p.name.casefold())
    destinations = Counter(dest_key(output) for _, output in jobs)
    files = []
    for source, output in jobs:
        row = dict(input=str(source), output=str(output))
        files.append(row)
        try:
            if destinations[dest_key(output)] > 1:
                raise ValueError(f"multiple inputs target {output}")
            if args.skip_existing and output.is_file() and not output.is_symlink():
                row.update(status="skipped")
                continue
            job = copy(args)
            job.input, job.output = source, output
            result = process(job)
            before = result["input"]
            row.update(input_duration=before["duration"], input_bytes=before["bytes"],
                       budget_bytes=result["budget_bytes"])
            if args.dry_run:
                row.update(status="planned", estimated_duration=result["estimated_duration"],
                           output_bytes=None, settings=result["candidates"][0])
            else:
                after = result["output"]
                row.update(status="converted", output_duration=after["duration"], output_bytes=after["bytes"])
        except Exception as exc:
            # Keep failure local to this recording. KeyboardInterrupt still exits.
            row.update(status="failed", error=str(exc))

    counts = Counter(row["status"] for row in files)
    return dict(total=len(files), converted=counts["converted"], planned=counts["planned"],
                skipped=counts["skipped"], failed=counts["failed"], dry_run=args.dry_run, files=files)


def display(summary: dict, *, out_dir: Path | None = None, execute_cmd: str | None = None) -> None:
    print(format_batch(summary, out_dir=out_dir, execute_cmd=execute_cmd))
