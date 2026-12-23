"""Direct tests for runner validation/orchestration, display formatting, and CLI UX."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import tests  # Add src to sys.path under discover -s tests.
from idlecut import batch, cli, display, media, runner


def _make_args(**overrides):
    defaults = dict(
        input=Path("demo.mp4"),
        output=Path("demo.gif"),
        report=None,
        plan=None,
        save_plan=None,
        inspect=False,
        batch=False,
        noise="-60dB",
        min_freeze=0.8,
        min_active=0.1,
        pad=0.15,
        mode="speedup",
        idle_speed=8.0,
        max_idle=None,
        crop=False,
        crop_margin=8,
        ignore_region=[],
        audio=False,
        width=1280,
        fps=15.0,
        colors=256,
        dither="bayer",
        max_mb="9.5",
        dry_run=False,
        force=False,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class RunnerValidationTests(unittest.TestCase):
    def test_missing_input_and_directory_hint(self):
        with media.scratch(Path.cwd()) as folder:
            missing = folder / "missing video.mp4"
            with self.assertRaisesRegex(ValueError, r"input file not found.*quotes"):
                runner.validate(_make_args(input=missing, output=folder / "out.gif"))
            with self.assertRaisesRegex(ValueError, r"idlecut batch"):
                runner.validate(_make_args(input=folder, output=folder / "out.gif"))

    def test_batch_missing_dir_and_file_hint(self):
        with media.scratch(Path.cwd()) as folder:
            clip = folder / "clip.mp4"
            clip.write_bytes(b"x")
            with self.assertRaisesRegex(ValueError, r"input directory not found.*quotes"):
                batch.run(SimpleNamespace(input=folder / "nope", out_dir=folder / "out", glob="*"), runner.process)
            with self.assertRaisesRegex(ValueError, r"Omit 'batch'"):
                batch.run(SimpleNamespace(input=clip, out_dir=folder / "out", glob="*"), runner.process)

    def test_process_with_namespace_no_argv(self):
        with media.scratch(Path.cwd()) as folder:
            source = folder / "clip.mp4"
            source.write_bytes(b"data")
            args = _make_args(input=source, output=folder / "out.gif", dry_run=True, audio=False)
            info = dict(width=640, height=360, duration=4.0, fps=20.0, video_codec="h264",
                        audio_codec=None, has_audio=False, pixel_format="yuv420p", bytes=4,
                        video_index=0, audio_offset=0.0)
            with patch.object(media, "require_tools"), \
                    patch.object(media, "probe", return_value=info), \
                    patch.object(media, "analyze", return_value=([], None)), \
                    patch.object(media, "capabilities", return_value=("gif", "-filter_complex_script")):
                result = runner.process(args)
            self.assertEqual(result["freezes"], [])
            self.assertEqual(result["estimated_duration"], 4.0)
            self.assertEqual(result["destination"], str((folder / "out.gif").resolve()))

    def test_missing_tools_actionable_install_hints(self):
        with patch("idlecut.media.shutil.which", return_value=None):
            with self.assertRaises(ValueError) as ctx:
                media.require_tools()
        msg = str(ctx.exception)
        self.assertIn("ffprobe missing", msg)
        self.assertIn("ffmpeg", msg)
        for cmd in ("winget install Gyan.FFmpeg", "brew install ffmpeg", "sudo apt install ffmpeg"):
            self.assertIn(cmd, msg)

        with patch("idlecut.media.subprocess.run", side_effect=FileNotFoundError("no exe")):
            with self.assertRaisesRegex(ValueError, r"(?s)ffprobe missing.*winget install Gyan\.FFmpeg"):
                media.run(["ffprobe", "-version"])


class DisplayAndCliUxTests(unittest.TestCase):
    def test_saved_time_variants(self):
        self.assertIn("saved 4.000s (8.000s -> 4.000s, 50.0% shorter)", display.format_saved_time(8, 4))
        self.assertIn("extended by 2.000s (4.000s -> 6.000s, 50.0% longer)", display.format_saved_time(4, 6))
        self.assertEqual(display.format_saved_time(4, 4), "no time removed (4.000s -> 4.000s)")

    def test_single_notes_and_next_steps(self):
        base = dict(
            input=dict(path="/tmp/clip.mp4", width=640, height=360, duration=4.0, fps=20.0,
                       video_codec="h264", audio_codec=None, has_audio=False,
                       pixel_format="yuv420p", bytes=1234),
            freezes=[],
            crop=None,
            timeline=[dict(start=0.0, end=4.0, kind="active", speed=1.0)],
            estimated_duration=4.0,
            estimated_savings_pct=0.0,
            budget_bytes=9961472,
            commands=[["ffmpeg", "-version"]],
            scripts={},
            destination="/tmp/out/clip.gif",
        )
        text = display.format_single(
            base,
            audio_requested=True,
            execute_cmd="idlecut /tmp/clip.mp4 -o /tmp/out/clip.gif",
        )
        self.assertIn("no pauses met the threshold", text)
        self.assertIn("--audio was ignored", text)
        self.assertIn("Output folder:", text)
        self.assertIn("Next: run idlecut /tmp/clip.mp4 -o /tmp/out/clip.gif", text)

    def test_batch_summary_includes_saved_time_and_next_command(self):
        summary = dict(
            total=1, converted=0, planned=1, skipped=0, failed=0, dry_run=True,
            files=[dict(status="planned", input="in/a.mp4", output="out/a.mp4",
                        input_duration=10.0, input_bytes=1000,
                        estimated_duration=4.0, budget_bytes=9961472)],
        )
        text = display.format_batch(summary, out_dir=Path("out"), execute_cmd="idlecut batch in --out-dir out")
        self.assertIn("saved 6.000s (10.000s -> 4.000s, 60.0% shorter)", text)
        self.assertIn("Output folder: out", text)
        self.assertIn("Next: run idlecut batch in --out-dir out", text)

    def test_help_examples_version_and_json_errors(self):
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as help_exit:
            cli.main(["--help"])
        self.assertEqual(help_exit.exception.code, 0)
        help_text = buf.getvalue()
        self.assertIn("Examples:", help_text)
        self.assertIn("idlecut batch", help_text)
        self.assertIn("--dry-run", help_text)
        self.assertIn("--noise=-70dB", help_text)
        self.assertIn("--version", help_text)

        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as ver_exit:
            cli.main(["--version"])
        self.assertEqual(ver_exit.exception.code, 0)
        self.assertRegex(buf.getvalue().strip(), r"^idlecut \d+\.\d+\.\d+")

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["missing.mp4", "-o", "out.gif", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue())
        self.assertIn("input file not found", payload["error"])
        self.assertEqual(err.getvalue(), "")

        # Keep backwards-compatible re-exports on idlecut.cli.
        self.assertIs(cli.process, runner.process)
        self.assertIs(cli.publish, runner.publish)
        self.assertIs(cli.threshold, runner.threshold)
        self.assertIs(cli.budget_bytes, runner.budget_bytes)
        self.assertIs(cli.parse_region, runner.parse_region)
