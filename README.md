# idlecut

[![CI](https://github.com/Fcp888/idlecut/actions/workflows/ci.yml/badge.svg)](https://github.com/Fcp888/idlecut/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](#quick-start)

**Keep the typing. Shorten the wait.** Turn a silent MP4, MOV or MKV into a README demo with a hard byte budget.

**保留操作，缩短等待。** 根据画面变化剪辑无声录屏，按体积上限导出 GIF、WebP 或 MP4。

[English](#quick-start) · [中文说明](#中文说明) · [CLI / 参数](#cli) · [Tests / 测试](#tests)

![Before and after demo](docs/demo.gif)

**8.00 s → 3.90 s (51% shorter).** idlecut sped up the wait at 8× and kept the typing and build progress at 1×.

```sh
idlecut recording.mp4 -o demo.gif --max-mb 9.5 --report comparison.html
```

No audio track required. No Python runtime dependencies. Processing stays on your machine.

## Quick start

Use Python 3.10+ and a full FFmpeg build with `ffmpeg` and `ffprobe` on PATH (`winget install Gyan.FFmpeg`, `brew install ffmpeg`, or `sudo apt install ffmpeg`). From the repository root, preferably inside a virtual environment:

```sh
ffmpeg -version
ffprobe -version
python -m pip install .
idlecut --version
idlecut --help
idlecut inspect recording.mp4 --crop
idlecut recording.mp4 -o demo.gif --crop --dry-run
idlecut recording.mp4 -o demo.gif --crop --max-mb 9.5
```

`python -m idlecut` also works after installation. Quote paths containing spaces. Inspect and dry-run work locally and neither writes a media export. Dry-run shows the first attempt's argument lists and filter scripts with a placeholder temporary directory. Subsequent attempts depend on actual byte counts.

### Edit a cut plan (v0.4.0)

Save the detected edits once, then open `plan.json` in a text editor. Replacing an existing plan requires `--force`.

```sh
idlecut inspect recording.mp4 --crop --save-plan plan.json
```

To keep a popup or loading bar at normal speed, find its interval in `segments` and set `speed` to `1`. Keep your own timestamps. This example protects one idle interval.

```json
{"start": 1.6, "end": 4.35, "kind": "idle", "speed": 1, "locked": true}
```

- Times are **source seconds**. Segments must cover `0` through `source.duration` in order, with positive lengths and no gaps or overlaps. To protect just part of a wait, split it at matching boundaries.
- `speed` controls playback for both `active` and `idle`. Use a finite positive multiplier (`0.5` for slow motion, `8` for 8×) or `null` to drop the interval. Keep the row even when dropping it. The optional boolean `locked` marks an intentional edit. Every speed is honored, with or without the marker.
- Leave `schemaVersion` at `1` and `source` unchanged. idlecut checks dimensions, duration, byte count and a SHA-256 fingerprint of the whole file. Renaming the recording is fine. Use `crop: null` for the full frame or an in-bounds rectangle with integer `x`, `y`, `width` and `height` (at least 2 × 2 pixels).

```sh
idlecut recording.mp4 --plan plan.json -o demo.gif --dry-run
idlecut recording.mp4 --plan plan.json -o demo.gif --max-mb 9.5
```

`--plan` skips detection and uses the saved crop and timeline. Detection and automatic edit flags such as `--crop`, `--mode` and `--pad` have no effect. Export settings and the byte-budget retries work as usual. With `--json`, `timeline` shows your edits and `freezes` is empty.

### Measured example

An [eight-second fixture](tests/fixture.py) includes a three-second freeze, more motion and a two-second frozen tail. These are actual Windows results with FFmpeg 9.0.1, default speedup, `--crop` and 0.15 s padding.

| File | Duration | Bytes | Settings |
| --- | ---: | ---: | --- |
| Source MP4 + AAC | 8.000 s | 334,481 | 520 × 310, 20 fps |
| GIF | 3.940 s | 697,988 | 1 MiB cap, 256 colors, 15 fps |
| GIF | 3.910 s | 370,868 | 0.4 MiB cap, third attempt, 64 colors, 12 fps |
| WebP | 3.932 s | 410,976 | Animated, 15 fps |
| MP4 + AAC | 3.950 s | 270,664 | H.264, 20 fps, `--audio` |

GIF can be larger than the original video. Use MP4 for longer demos. Results vary by footage and FFmpeg build.

### Recipes

```sh
# Hold each idle region for at most 350 ms
idlecut terminal.mov -o terminal.webp --mode trim --max-idle 0.35

# Accelerate pauses, cap very long waits, keep retimed AAC audio
idlecut walkthrough.mkv -o overview.mp4 --audio --idle-speed 8 --max-idle 0.6

# Remove waits, protect transitions, keep the original borders
idlecut build.mp4 -o build.gif --mode drop --pad 0.2 --no-crop --width 960

# Inspect fine cursor movement and keep brief activity between pauses
idlecut inspect desktop.mp4 --noise=-75dB --min-active 0 --json

# Save an offline comparison and print one machine-readable result
idlecut desktop.mp4 -o docs/demo.gif --report docs/review.html --json

# Use a platform preset (explicit flags like --width or --max-mb always win)
idlecut recording.mp4 --preset github-readme
idlecut walkthrough.mov --preset discord --width 960

# Batch-convert a folder sequentially (isolates per-file failures, skips existing)
idlecut batch ./recordings --out-dir ./demos --preset github-issue --glob "*.mp4" --skip-existing --json
```

To show a committed GIF in a repository README, use `![Feature demo](docs/demo.gif)`. For MP4, a normal file link such as `[Watch the demo](docs/demo.mp4)` is portable. HTML reports embed their styling and timeline, and reference local files for previews. Move the source, export and report together with the same relative paths. Cross-drive links on Windows use absolute file URLs.

### What the size guarantee covers

[GitHub's attachment rules](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/attaching-files) list 10 MB for GIFs and 10 MB for videos on free plans. Repository files and Markdown rendering have separate behavior. WebP is useful for the web but isn't listed among universally supported attachment types.

The default 9.5 MiB is **9,961,472 bytes**, below 10 million. Each candidate is encoded to a temporary file beside the destination and measured against `floor(max_mb × 1,048,576)`. Only a passing candidate replaces the destination. If every candidate exceeds the cap, idlecut exits with an error and reports the smallest attempt. No upload is performed.

### How the edit works

1. FFprobe reads the first video stream, skipping cover art. FFmpeg's `freezedetect` compares frames with a reference using average absolute pixel differences. An open freeze at EOF ends at the video duration.
2. The timeline clamps and merges overlapping pauses and short intervening gaps. Padding protects adjacent activity. Speedup divides the remaining idle time by the multiplier, trim caps it, and drop removes it. Active sections play at 1×.
3. A piecewise timestamp expression maps the source onto one output frame clock. Only the final sampling step rounds to frames. Optional MP4 audio uses chained `atempo` factors from 0.5 to 2, then trims or pads to cumulative sample boundaries.
4. GIF uses two real passes, `palettegen=stats_mode=diff` followed by `paletteuse`. WebP prefers `libwebp_anim` and falls back to `libwebp`. MP4 uses `libx264`, `yuv420p` and `+faststart`.
5. Encoded sizes can vary non-monotonically. A fixed [quality ladder](src/idlecut/budget.py) tries up to eight settings, reducing colors (256 → 128 → 64), WebP quality (85 → 25) or H.264 quality (CRF 20 → 45), then frame rate and width. Floors are 6 fps and 320 px, or the starting values if lower. The first fit wins. This is a bounded search with no optimality claim.

## CLI

`idlecut inspect INPUT [options]` · `idlecut INPUT [-o OUTPUT | --preset NAME] [options]` · `idlecut batch INPUT_DIR --out-dir DIR [options]`

| Option / 参数 | Default / 默认值 | Effect / 作用 |
| --- | --- | --- |
| `-V`, `--version` | — | Show installed version / 显示版本号 |
| `--save-plan FILE` | inspect only | Save an editable JSON timeline / 保存可编辑的剪辑计划 |
| `--plan FILE` | single export only | Validate and use a saved plan / 校验并使用剪辑计划，跳过检测 |
| `--noise` | `-60dB` | Freeze tolerance, also accepts `0.003` / 静止容差，数值越小越敏感 |
| `--min-freeze` | 0.8 s | Minimum freeze / 最短静止时长 |
| `--min-active` | 0.1 s | Merge across shorter gaps / 合并间隔更短的静止段 |
| `--pad` | 0.15 s | Protect motion boundaries / 动作前后保留原速的时间 |
| `--mode` | `speedup` | `speedup`, `trim`, `drop` / 倍速、限时、删除 |
| `--idle-speed` | 8 | Multiplier in speedup mode / 静止段倍速 |
| `--max-idle` | trim 0.35 s | Optional speedup cap, ignored in drop / 每段最长保留时间，删除模式忽略 |
| `--crop`, `--no-crop` | off | Detect dark borders / 检测黑边 |
| `--crop-margin` | 8 px | Retain extra border / 裁剪安全边距 |
| `--ignore-region X,Y,W,H` | off | Repeatable mask applied during freeze detection only (exported pixels untouched) / 可重复指定忽略区域（仅检测时遮蔽时钟/加载动画，成片保留原画面） |
| `--json`, `--no-color` | off | JSON or plain text / 机器可读结果、关闭颜色 |
| `-o`, `--output` | required without `--preset` | `.gif`, `.webp`, `.mp4` / 输出路径（使用预设时默认 `<stem>.idlecut.<ext>`） |
| `--preset` | off | `github-readme` (GIF, 9.5 MiB, 1280 px, 15 fps), `github-issue` / `discord` (MP4, 9.5 MiB), `slack` (MP4, 15 MiB) — explicit flags win / 平台预设（显式参数优先） |
| `--out-dir` / `--glob` / `--skip-existing` | batch only | Destination folder, filename glob (non-recursive), skip existing outputs / 批量输出目录、文件名通配与跳过已有文件 |
| `--max-mb` | 9.5 MiB | Hard byte limit / 文件体积硬上限 |
| `--width` | 1280 px | Starting width, no upscale / 初始宽度上限，不放大 |
| `--fps` | 15 / source | GIF and WebP default to 15, MP4 follows source up to 120 / 起始帧率，GIF 最高 50 |
| `--colors` | 256 | GIF palette, 4–256 / GIF 初始色数 |
| `--dither` | `bayer` | `none`, `bayer`, `sierra2_4a`, `floyd_steinberg` / GIF 抖动 |
| `--audio`, `--no-audio` | muted | Retime first audio stream in MP4 / MP4 保留并同步首条音轨 |
| `--dry-run` | off | Show timeline and first encode plan / 预览时间轴与首轮命令 |
| `--report FILE` | off | Offline HTML with local previews / 生成离线对比页 |
| `--force` | off | Replace existing exports, reports or saved plans / 允许覆盖已有成片、报告或剪辑计划 |

JSON exposes raw `freezes`, padded `timeline`, the estimate, and measured `attempts` and `output` after export. A dropped segment has `speed: null`. Errors return a nonzero exit status and `{"error": "..."}` with `--json`. Plain text uses color only in a terminal and honors `NO_COLOR`.

### Limits and tuning

- Tiny pointer changes can fall below the frame-wide threshold. Try `--noise=-75dB --min-active 0`. A blinking cursor or animated clock can keep a recording active. Try `--noise 0.003` and inspect again.
- Crop is opt-in. It uses the union of dark-border detections, expands by the margin and rejects crops that remove more than half of either dimension. Dark application chrome can still be clipped. Decorative or colored borders may remain.
- Audio never drives detection. Speech over a static slide is accelerated or removed too. Use caution with narration. Many cuts with audio can consume extra memory.
- Output uses constant frame rate. Very short events can disappear when downsampling. GIF delays use centiseconds, and WebP may collapse a static scene to a still image. A fully static input in drop mode fails cleanly.
- The source must have a readable duration. Browser playback of local MOV or MKV previews depends on codecs. Reports include direct file links.

## 中文说明

录制终端演示时，输入命令只需几秒，等待编译却可能占去大半段。idlecut 逐帧检查画面变化，无声录屏也能处理。上面的实测样片原长 8 秒，保留两段操作并加速中间和结尾的停顿后，MP4 为 3.95 秒。

### 安装与使用

安装 Python 3.10 及以上版本，将完整版 FFmpeg 的 `ffmpeg`、`ffprobe` 加入 PATH。在仓库根目录执行以下命令。路径有空格时请加引号。

```sh
python -m pip install .
idlecut inspect "我的录屏.mp4" --crop
idlecut "我的录屏.mp4" -o demo.gif --dry-run
idlecut "我的录屏.mp4" -o demo.gif --max-mb 9.5 --report 对比.html
idlecut "产品演示.mov" -o demo.mp4 --audio --mode trim --max-idle 0.35
idlecut "终端.mkv" -o demo.webp --mode drop --pad 0.2
idlecut "我的录屏.mp4" --preset github-readme
idlecut batch "./录屏" --out-dir "./成片" --preset discord --glob "*.mp4" --skip-existing --json
```

- **先检查再导出。** `inspect` 会显示源文件信息、原始静止区间和剪辑时间轴。预演会列出首轮 FFmpeg 命令和滤镜脚本，临时路径用占位目录表示。两者都不生成成片。
- **按画面判断。** FFmpeg 比较当前帧与参考帧的平均像素差。文件结束时仍静止的片段会延伸到视频末尾。相邻停顿先合并，再在操作两侧各保留 0.15 秒原速。默认静止段加速 8 倍，`trim` 默认最多保留 0.35 秒，`drop` 删除静止段。
- **体积按成品实测。** 默认上限为 9,961,472 字节。超限时依次调整调色板、压缩质量、帧率和宽度，最多尝试八次。全部超限则报错，原有成片保持不变。GIF 采用两遍调色板编码，文件仍可能大于原 MP4。
- **适用范围。** [GitHub 附件说明](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/attaching-files)中的 10 MB 适用于 GIF 和免费方案的视频附件。不同上传入口、仓库文件与网页预览各有规则。README 可用 `![演示](docs/demo.gif)` 引用已提交的 GIF。工具只负责本地导出。
- **调参建议。** 鼠标小幅移动被误判时试用 `--noise=-75dB --min-active 0`。光标闪烁干扰检测时试用 `--noise 0.003`。黑边裁剪默认关闭，深色界面建议先检查裁剪范围。
- **声音与预览。** 默认静音。MP4 可用 `--audio` 同步变速，但静止画面上的讲解也会被加速或删除。离线 HTML 内含样式和时间轴，预览通过本地链接读取媒体。移动报告时请保留媒体的相对位置，Windows 跨盘引用使用绝对路径。

### 编辑剪辑计划（v0.4.0）

先保存检测结果，用文本编辑器打开 `plan.json`。已有同名计划时，只有加上 `--force` 才会覆盖。

```sh
idlecut inspect recording.mp4 --crop --save-plan plan.json
```

如果弹窗或加载进度条被判为静止，在 `segments` 中找到对应片段，保留实际起止时间，将 `speed` 改为 `1`。例如下面这段会按原速播放。

```json
{"start": 1.6, "end": 4.35, "kind": "idle", "speed": 1, "locked": true}
```

- 时间以**原视频秒数**为准。片段须从 `0` 连续覆盖到 `source.duration`，每段时长大于零，不能重叠或留空。只想保留部分等待时间时，可拆分片段，确保前一段的终点等于后一段的起点。
- `active` 和 `idle` 都按 `speed` 播放。填有限正数可变速，如 `0.5` 为半速、`8` 为八倍速。填 `null` 可跳过该段，仍须保留这条记录。可选布尔值 `locked` 用于标记手动编辑，省略时也会按指定速度导出。
- 保持 `schemaVersion` 为 `1`，保留原有的 `source`。工具会核对宽高、时长、字节数和完整文件的 SHA-256 指纹，允许源文件改名。`crop` 设为 `null` 可保留全画面，也可用整数 `x`、`y`、`width`、`height` 指定画面内至少 2 × 2 像素的矩形。

```sh
idlecut recording.mp4 --plan plan.json -o demo.gif --dry-run
idlecut recording.mp4 --plan plan.json -o demo.gif --max-mb 9.5
```

`--plan` 跳过检测，直接使用计划中的裁剪和时间轴。`--crop`、`--mode`、`--pad` 等自动剪辑参数不生效，导出设置和体积超限重试照常生效。使用 `--json` 时，`timeline` 显示编辑结果，`freezes` 为空数组。

## Project layout

```text
src/idlecut/
  cli.py       Argument parsing, presets, Windows UTF-8 setup, exit-code dispatch
  runner.py    Validation, atomic file publishing, single-file pipeline
  display.py   Human-readable summaries and copy-paste next-step commands
  batch.py     Sequential folder processing with per-file error isolation
  media.py     FFprobe/FFmpeg discovery, probing, analysis, WebP duration
  timeline.py  Pure pause merging, padding, speed mapping, atempo factoring
  cutplan.py   Schema-validated editable JSON cut plans (--save-plan/--plan)
  encode.py    Balanced timestamp expressions and FFmpeg filter scripts
  budget.py    Bounded byte-budget quality ladder and retry loop
  report.py    Offline HTML comparison report with CSP and print CSS
```

## Tests

```sh
python -m unittest discover -s tests -v
python -m unittest -v
```

Tests also run with `python -m pytest` when installed. The suite synthesizes its own media, checks the trailing freeze, decodes MP4, verifies audio timing and measures real output sizes. Integration tests skip when the external tools are absent.

测试自动生成短录屏，检查结尾静止段、成片体积、音画时长和失败时的文件保护。缺少 FFmpeg 时会跳过集成测试。

[MIT](LICENSE) · Fcp888
