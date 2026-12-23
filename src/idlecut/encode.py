"""Compile the timeline into filter scripts, with paths only in argv."""

from dataclasses import dataclass
from pathlib import Path

from .budget import Settings
from .media import run
from .timeline import Segment, atempo_factors


def clock_expression(segments: list[Segment]) -> str:
    """Piecewise output time in seconds, balanced to bound expression depth."""
    offsets = []
    elapsed = 0.0
    for segment in segments:
        offsets.append(elapsed)
        elapsed += segment.duration

    def branch(lo: int, hi: int) -> str:
        if hi - lo == 1:
            s = segments[lo]
            start = f"{offsets[lo]:.9f}"
            if s.speed is None:
                return start
            return f"{start}+(T-{s.start:.9f})/{s.speed:.12g}"
        mid = (lo + hi) // 2
        return f"if(lt(T,{segments[mid].start:.9f}),{branch(lo, mid)},{branch(mid, hi)})"

    return branch(0, len(segments))


def audio_graph(segments: list[Segment], offset: float) -> str:
    # Round cumulative boundaries, never individual spans. atempo can return
    # slightly too many/few samples, so enforce each cut before concatenation.
    sections = []
    elapsed = 0.0
    samples = 0
    for s in segments:
        elapsed += s.duration
        end = round(elapsed * 48000)
        if end > samples:
            sections.append((s, end - samples))
        samples = end

    graph = [f"[0:a:0]asetpts=PTS-STARTPTS+({offset:.9f})/TB,aresample=48000:first_pts=0,"
             f"apad=whole_len={round(segments[-1].end * 48000)},asplit={len(sections)}"
             + "".join(f"[a{i}]" for i in range(len(sections)))]
    for i, (s, length) in enumerate(sections):
        tempo = "".join(f",atempo={factor:.12g}" for factor in atempo_factors(s.speed))
        graph.append(
            f"[a{i}]atrim=start={s.start:.9f}:end={s.end:.9f},asetpts=PTS-STARTPTS{tempo},"
            f"apad=whole_len={length},atrim=end_sample={length},asetpts=N/SR/TB[b{i}]"
        )
    graph.append("".join(f"[b{i}]" for i in range(len(sections)))
                 + f"concat=n={len(sections)}:v=0:a=1,asetpts=N/SR/TB[aout]")
    return ";\n".join(graph)


@dataclass
class Plan:
    scripts: dict[str, str]
    commands: list[list[str]]
    target: Path

    def execute(self):
        for name, body in self.scripts.items():
            Path(name).write_text(body, encoding="ascii")
        for command in self.commands:
            run(command)
        return self.target


def make_plan(source: Path, folder: Path, fmt: str, info: dict, crop: dict | None,
              segments: list[Segment], settings: Settings, codec: str, script_flag: str,
              audio: bool, dither: str) -> Plan:
    output = folder / f"candidate.{fmt}"
    plan = Plan({}, [], output)
    base = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-filter_complex_threads", "1",
            "-i", str(source)]
    frames = max(1, round(sum(s.duration for s in segments) * settings.fps))
    # Map once, then sample on a single CFR clock. Equal timestamps in dropped
    # spans collapse in fps. Clone the last image only to fill the final tick.
    filters = ["settb=AVTB", "setpts=PTS-STARTPTS"]
    if crop:
        filters.append("crop={width}:{height}:{x}:{y}:exact=1".format(**crop))
    filters += [
        f"setpts='({clock_expression(segments)})/TB'",
        "tpad=stop_mode=clone:stop=-1",
        f"fps={settings.fps}:start_time=0",
        f"trim=end_frame={frames}",
        f"scale={settings.width}:-2:flags=lanczos",
    ]
    video = f"[0:{info['video_index']}]" + ",".join(filters)
    graph = str(folder / "render.ffscript")
    args = base.copy()
    if fmt == "gif":
        palette = str(folder / "palette.png")
        analysis = str(folder / "palette.ffscript")
        plan.scripts[analysis] = video + f",palettegen=stats_mode=diff:max_colors={settings.colors}[p]"
        plan.commands.append(base + [script_flag, analysis, "-map", "[p]", "-frames:v", "1",
                                     "-threads", "1", "-update", "1", palette])
        args += ["-i", palette]
        video += f"[frames];\n[frames][1:v]paletteuse=dither={dither}:diff_mode=rectangle"
        options = ["-loop", "0"]
    elif fmt == "webp":
        options = ["-quality", str(settings.quality), "-loop", "0"]
    else:
        options = ["-crf", str(settings.crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    plan.scripts[graph] = video + "[vout]"
    args += [script_flag, graph, "-map", "[vout]", "-c:v", codec, "-threads", "1"] + options
    if audio:
        plan.scripts[graph] += ";\n" + audio_graph(segments, info["audio_offset"])
        args += ["-map", "[aout]", "-c:a", "aac", "-b:a", "128k"]
    else:
        args += ["-an"]
    plan.commands.append(args + [str(output)])
    return plan
