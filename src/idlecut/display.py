"""Human-readable terminal summaries and copy-paste next-step hints."""

import os
import shlex
import subprocess
from pathlib import Path


def format_command(parts: list[str]) -> str:
    return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)


def format_saved_time(before_s: float, after_s: float) -> str:
    delta = before_s - after_s
    pct = 100 * delta / before_s if before_s > 0 else 0.0
    if delta > 0.0005:
        return f"saved {delta:.3f}s ({before_s:.3f}s -> {after_s:.3f}s, {pct:.1f}% shorter)"
    if delta < -0.0005:
        return f"extended by {-delta:.3f}s ({before_s:.3f}s -> {after_s:.3f}s, {abs(pct):.1f}% longer)"
    return f"no time removed ({before_s:.3f}s -> {after_s:.3f}s)"


def format_single(
    data: dict,
    *,
    color: bool = False,
    audio_requested: bool = False,
    execute_cmd: str | None = None,
) -> str:
    info = data["input"]
    title = "\033[1;36midlecut\033[0m" if color else "idlecut"
    lines = [
        f"{title}  {info['width']}x{info['height']} @ {info['fps']:.3f} fps  "
        f"{info['video_codec']} {info['pixel_format']}  audio: {info['audio_codec'] or 'none'}  "
        f"{info['bytes']:,} bytes",
    ]
    origin = f"Plan: {data['plan']}" if "plan" in data else f"Detected {len(data['freezes'])} pauses"
    lines.append(f"{origin}  |  crop: {data['crop'] or 'off'}")
    for start, end in data["freezes"]:
        lines.append(f"  freeze {start:.3f} - {end:.3f}s")
    lines.append("Edit timeline (source seconds)")
    for segment in data["timeline"]:
        speed = f"{segment['speed']:.2f}x" if segment["speed"] else "drop"
        lines.append(f"  {segment['start']:9.3f} - {segment['end']:9.3f}  {segment['kind']:6}  {speed}")
    lines.append(
        f"Estimate: {info['duration']:.3f}s -> {data['estimated_duration']:.3f}s "
        f"({data['estimated_savings_pct']:.1f}% shorter)"
    )
    if "plan" not in data and not data["freezes"]:
        lines.append(
            "Note: no pauses met the threshold (--noise / --min-freeze); the full recording is kept. "
            "Try --noise=-75dB or a smaller --min-freeze."
        )
    if audio_requested and not info["has_audio"]:
        lines.append("Note: --audio was ignored because this recording has no audio track (exporting muted).")
    if "saved_plan" in data:
        lines.append(f"Saved plan: {data['saved_plan']}")
        lines.append(
            "Next: edit the plan if needed, then run: "
            + format_command(["idlecut", info["path"], "--plan", data["saved_plan"],
                              "-o", str(Path(info["path"]).with_suffix(".idlecut.gif"))])
        )
    elif "commands" in data:
        lines.append("First attempt (.idlecut-PREVIEW stands for a temporary directory):")
        for path, body in data["scripts"].items():
            lines.append(f"# {path}\n{body}")
        for cmd in data["commands"]:
            lines.append(format_command(cmd))
        dest = Path(data["destination"])
        lines.append(f"Publish to {dest} if <= {data['budget_bytes']} bytes, otherwise retry.")
        lines.append(f"Summary (dry-run): {format_saved_time(info['duration'], data['estimated_duration'])}.")
        lines.append(f"Output folder: {dest.parent}")
        if execute_cmd:
            lines.append(f"Next: run {execute_cmd}")
    elif "output" in data:
        out = data["output"]
        out_path = Path(out["path"])
        seconds = f"{out['duration']:.3f}s" if out["duration"] else "still"
        lines.append(
            f"{out['path']}  {seconds}  {out['bytes']:,} / {data['budget_bytes']:,} bytes  "
            f"({len(data['attempts'])} attempts)"
        )
        if out["duration"] is not None:
            lines.append(f"Summary: {format_saved_time(info['duration'], out['duration'])}.")
        lines.append(f"Output folder: {out_path.parent}")
        if "report" in data:
            lines.append(f"Report: {data['report']}")
    else:
        suggested = str(Path(info["path"]).with_suffix(".idlecut.gif"))
        lines.append(f"Next: run {format_command(['idlecut', info['path'], '-o', suggested, '--dry-run'])}")
    return "\n".join(lines)


def format_batch(
    summary: dict,
    *,
    out_dir: Path | None = None,
    execute_cmd: str | None = None,
) -> str:
    lines = []
    before_total = 0.0
    after_total = 0.0
    for row in summary["files"]:
        line = f"{row['status']:9} {Path(row['input']).name} -> {row['output']}"
        if row["status"] == "failed":
            line += "  " + " ".join(row["error"].splitlines())
        elif row["status"] in {"converted", "planned"}:
            line += f"  {row['input_duration']:.3f}s / {row['input_bytes']:,} bytes -> "
            if row["status"] == "planned":
                before_total += row["input_duration"]
                after_total += row["estimated_duration"]
                line += f"~{row['estimated_duration']:.3f}s / cap {row['budget_bytes']:,} bytes"
            else:
                seconds = row["output_duration"]
                if seconds is not None:
                    before_total += row["input_duration"]
                    after_total += seconds
                line += f"{seconds:.3f}s" if seconds is not None else "still"
                line += f" / {row['output_bytes']:,} bytes"
        lines.append(line)
    lines.append(
        "{total} total, {converted} converted, {planned} planned, {skipped} skipped, {failed} failed"
        .format(**summary)
    )
    if before_total > 0:
        label = "Summary (dry-run)" if summary["dry_run"] else "Summary"
        lines.append(f"{label}: {format_saved_time(before_total, after_total)}.")
    if out_dir is not None:
        lines.append(f"Output folder: {out_dir}")
    if summary["dry_run"] and execute_cmd:
        lines.append(f"Next: run {execute_cmd}")
    return "\n".join(lines)
