"""Offline HTML with local media references and an accessible timeline."""

import os
from html import escape
from pathlib import Path
from urllib.parse import quote


def preview(path: Path, parent: Path) -> str:
    try:
        url = quote(Path(os.path.relpath(path, parent)).as_posix())
    except ValueError:  # Different Windows drives
        url = path.as_uri()
    src = escape(url, quote=True)
    if path.suffix.lower() in {".gif", ".webp"}:
        player = f'<img src="{src}" alt="Export preview">'
    else:
        player = f'<video src="{src}" controls muted playsinline preload="metadata"></video>'
    return f'{player}<a href="{src}">{escape(path.name)}</a>'


def render(data: dict, parent: Path) -> str:
    before, after = data["input"], data["output"]
    duration = before["duration"]
    bars = []
    for row in data["timeline"]:
        x = 1000 * row["start"] / duration
        w = 1000 * (row["end"] - row["start"]) / duration
        label = f"{row['speed']:.2f}x" if row["speed"] else "removed"
        bars.append(f'<rect class="{row["kind"]}" x="{x:.4f}" width="{w:.4f}" height="32">'
                    f'<title>{row["start"]:.2f}–{row["end"]:.2f}s · {label}</title></rect>')
    speed = f"{duration / after['duration']:.2f}×" if after["duration"] else "Still"
    out_time = f"{after['duration']:.3f} s" if after["duration"] else "Still image"
    origin = "Saved cut plan" if "plan" in data else f"{len(data['freezes'])} pauses detected"

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src 'self' file:; media-src 'self' file:; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>idlecut · {escape(Path(before['path']).name)}</title>
<style>
body{{background:#0c1423;color:#f2f7ff;font:16px/1.6 system-ui;margin:6vh auto;padding:0 5%;max-width:1100px}}
header,main{{display:flex;gap:24px;flex-wrap:wrap;align-items:baseline}}
h1,h2,p{{margin:.3em 0}} header{{justify-content:space-between}}
b,a,.active{{color:#63e5c5;fill:#63e5c5}} .idle,.label-idle{{color:#ffb568;fill:#ffb568}}
svg{{width:100%;height:32px;border-radius:6px;margin-top:12px}}
section{{flex:1 1 320px;min-width:0;background:#182538;padding:18px;border-radius:14px}}
main{{margin:28px 0}} video,img{{width:100%;display:block;margin:12px 0}} a{{overflow-wrap:anywhere}}
@media print{{body{{background:#fff;color:#111;margin:0;padding:12px}}section{{background:#fff;border:1px solid #ccc}}}}
</style></head><body>
<header><h1>idlecut</h1><h2>{speed} · {after['bytes']:,} / {data['budget_bytes']:,} bytes</h2></header>
<p>Source timeline · <b>Active</b> / <span class="label-idle">Idle</span> · {origin}</p>
<svg viewBox="0 0 1000 32" preserveAspectRatio="none" role="img" aria-label="Source timeline">
{''.join(bars)}</svg>
<main><section><h2>Before</h2>{duration:.3f} s · {before['bytes']:,} bytes
{preview(Path(before['path']), parent)}</section>
<section><h2>After</h2>{out_time} · {after['bytes']:,} bytes
{preview(Path(after['path']), parent)}</section></main>
<p>Media stays local. If playback is unavailable, open the file link in a compatible player.</p>
</body></html>"""
