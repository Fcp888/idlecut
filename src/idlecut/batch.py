"""Sequential folder exports with one compact result per recording."""

from collections import Counter
from copy import copy
from fnmatch import fnmatchcase
from pathlib import Path


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpg", ".mpeg", ".wmv", ".flv"}


def run(args, process) -> dict:
    if not args.input.is_dir():
        raise ValueError(f"input directory not found: {args.input}")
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


def display(summary: dict):
    for row in summary["files"]:
        line = f"{row['status']:9} {Path(row['input']).name} -> {row['output']}"
        if row["status"] == "failed":
            line += "  " + " ".join(row["error"].splitlines())
        elif row["status"] in {"converted", "planned"}:
            line += f"  {row['input_duration']:.3f}s / {row['input_bytes']:,} bytes -> "
            if row["status"] == "planned":
                line += f"~{row['estimated_duration']:.3f}s / cap {row['budget_bytes']:,} bytes"
            else:
                seconds = row["output_duration"]
                line += f"{seconds:.3f}s" if seconds is not None else "still"
                line += f" / {row['output_bytes']:,} bytes"
        print(line)
    print("{total} total, {converted} converted, {planned} planned, {skipped} skipped, {failed} failed"
          .format(**summary))
