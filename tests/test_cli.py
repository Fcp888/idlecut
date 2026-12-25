import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

# Import the package first so tests/__init__.py adds src even under discover -s tests.
from tests.fixture import recording
from idlecut import media
from idlecut.cli import arguments, publish


class ExportOptions(unittest.TestCase):
    def test_preset_defaults(self):
        for name, fmt, cap, fps in [
            ("github-readme", "gif", "9.5", 15),
            ("github-issue", "mp4", "9.5", None),
            ("discord", "mp4", "9.5", None),
            ("slack", "mp4", "15", None),
        ]:
            with self.subTest(preset=name):
                args = arguments(["demo.mp4", "--preset", name])
                self.assertEqual(args.output, Path(f"demo.idlecut.{fmt}"))
                self.assertEqual((args.max_mb, args.width, args.fps), (cap, 1280, fps))
                batch = arguments(["batch", "in", "--out-dir", "out", "--preset", name])
                self.assertEqual((batch.format, batch.max_mb, batch.fps), (fmt, cap, fps))

    def test_preset_fps_only_applies_when_format_matches(self):
        args = arguments(["demo.mp4", "--preset", "github-readme", "-o", "out.mp4"])
        self.assertEqual(args.output, Path("out.mp4"))
        self.assertIsNone(args.fps)

        batch = arguments(["batch", "in", "--out-dir", "out", "--preset", "github-readme", "--format", "mp4"])
        self.assertEqual(batch.format, "mp4")
        self.assertIsNone(batch.fps)

        # explicit fps still wins
        args = arguments(["demo.mp4", "--preset", "github-readme", "-o", "out.mp4", "--fps", "15"])
        self.assertEqual(args.fps, 15.0)

    def test_format_batch_skips_still_duration_from_savings(self):
        from idlecut.display import format_batch

        out = format_batch(
            {
                "total": 1,
                "converted": 1,
                "planned": 0,
                "skipped": 0,
                "failed": 0,
                "dry_run": False,
                "files": [
                    {
                        "input": "still.mp4",
                        "output": "still.webp",
                        "status": "converted",
                        "input_duration": 10.0,
                        "input_bytes": 1000,
                        "output_duration": None,
                        "output_bytes": 400,
                    }
                ],
            }
        )
        self.assertIn("still", out)
        self.assertNotIn("100.0% shorter", out)
        self.assertNotIn("Summary:", out)

    def test_explicit_flags_win_in_either_order(self):
        flags = ["--width", "800", "--fps", "12", "--max-mb", "2", "-o", "out.webp"]
        preset = ["--preset", "github-readme"]
        for options in (flags + preset, preset + flags):
            args = arguments(["in.mp4", *options])
            self.assertEqual((args.output, args.width, args.fps, args.max_mb), (Path("out.webp"), 800, 12, "2"))
        args = arguments(["in.mp4", "-o", "out", *preset])
        self.assertEqual(args.output, Path("out.gif"))
        with self.assertRaises(ValueError):
            arguments(["in.mp4"])

    def test_publish_refuses_destination_created_during_encode(self):
        with media.scratch(Path.cwd()) as folder:
            candidate, dest = folder / "candidate", folder / "existing"
            candidate.write_bytes(b"new")
            dest.write_bytes(b"old")
            with self.assertRaises(FileExistsError):
                publish(candidate, dest, False)
            self.assertEqual(dest.read_bytes(), b"old")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        context = media.scratch(Path.cwd())
        cls.folder = context.__enter__()
        cls.addClassCleanup(context.__exit__, None, None, None)
        cls.source = cls.folder / "输入 & demo #1.mp4"
        recording(cls.source)

    def cli(self, *args, success=True):
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        result = subprocess.run([sys.executable, "-m", "idlecut", *args], env=env,
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0 if success else 1, result.stdout + result.stderr)
        return json.loads(result.stdout) if "--json" in args else result.stdout

    def export(self, filename, *args):
        dest = self.folder / filename
        data = self.cli(self.source, "-o", dest, "--crop", "--json", *args)
        self.assertEqual(data["output"]["bytes"], dest.stat().st_size)
        self.assertLessEqual(dest.stat().st_size, data["budget_bytes"])
        self.assertAlmostEqual(data["output"]["duration"], data["estimated_duration"], delta=.12)
        return data

    def test_help_inspect_and_dry_run(self):
        self.assertIn("--max-mb", self.cli("--help"))
        info = self.cli("inspect", self.source, "--noise", "-60dB", "--crop", "--json")
        self.assertEqual(info["input"]["duration"], 8)
        self.assertTrue(info["input"]["has_audio"])
        self.assertEqual(len(info["freezes"]), 2)
        self.assertAlmostEqual(info["freezes"][0][0], 1.45, delta=.1)
        self.assertEqual(info["freezes"][-1][1], 8)
        self.assertTrue(480 <= info["crop"]["width"] < 520)
        dest = self.folder / "never" / "preview.gif"
        plan = self.cli(self.source, "-o", dest, "--dry-run", "--json", "--no-crop")
        self.assertIsNone(plan["crop"])
        self.assertFalse(dest.parent.exists())
        self.assertEqual(len(plan["commands"]), 2)
        self.assertIn("palettegen=stats_mode=diff", str(plan["scripts"]))
        self.assertIn("paletteuse", str(plan["scripts"]))
        self.assertGreater(plan["estimated_savings_pct"], 40)

    def test_save_plan_overwrite_and_path_guards(self):
        with media.scratch(self.folder) as folder:
            path = folder / "edits.json"
            path.write_bytes(b"keep")
            args = ["inspect", self.source, "--json", "--save-plan", path]
            self.assertIn("--force", self.cli(*args, success=False)["error"])
            self.assertEqual(path.read_bytes(), b"keep")
            result = self.cli(*args, "--force")
            self.assertEqual(result["saved_plan"], str(path.resolve()))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["segments"], result["timeline"])
            alias = folder / "alias.mp4"
            path.rename(alias)
            for command in (["inspect", self.source, "--save-plan", self.source],
                            [self.source, "--plan", alias, "-o", alias]):
                self.assertIn("unsafe", self.cli(*command, "--force", "--json", success=False)["error"])
            self.assertFalse(list(folder.glob(".idlecut-*")))

    def test_plan_preview_and_budgeted_export(self):
        with media.scratch(self.folder) as folder:
            path = folder / "edit" / "plan.json"
            dest = folder / "result" / "edited.gif"
            before = self.cli("inspect", self.source, "--crop", "--save-plan", path, "--json")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["crop"], before["crop"])
            self.assertEqual(data["segments"], before["timeline"])
            pause, tail = [row for row in data["segments"] if row["kind"] == "idle"]
            pause.update(speed=1, locked=True)
            tail.update(speed=None)
            path.write_text(json.dumps(data), encoding="utf-8")
            args = [self.source, "--plan", path, "-o", dest, "--max-mb", "0.4", "--json"]
            preview = self.cli(*args, "--dry-run")
            self.assertFalse(dest.parent.exists())
            self.assertEqual(preview["timeline"], data["segments"])
            self.assertEqual(preview["crop"], data["crop"])
            self.assertAlmostEqual(preview["estimated_duration"], tail["start"])
            self.assertIn("palettegen", str(preview["scripts"]))
            result = self.cli(*args)
            attempts = result["attempts"]
            self.assertGreater(len(attempts), 1)
            for attempt, candidate in zip(attempts, preview["candidates"]):
                self.assertEqual({k: attempt[k] for k in candidate}, candidate)
            self.assertGreater(attempts[0]["bytes"], result["budget_bytes"])
            self.assertEqual(attempts[-1]["bytes"], dest.stat().st_size)
            self.assertLessEqual(dest.stat().st_size, result["budget_bytes"])
            self.assertAlmostEqual(media.probe(dest)["duration"], tail["start"], delta=.15)
            self.assertFalse(list(folder.rglob(".idlecut-*")))

    def test_plan_manual_split_and_audio(self):
        with media.scratch(self.folder) as folder:
            path, dest = folder / "plan.json", folder / "split.mp4"
            self.cli("inspect", self.source, "--save-plan", path, "--json")
            data = json.loads(path.read_text(encoding="utf-8"))
            data["crop"] = dict(x=21, y=21, width=460, height=260)
            data["segments"] = [
                dict(start=0, end=1.5, kind="active", speed=.5),
                dict(start=1.5, end=2, kind="idle", speed=1, locked=True),
                dict(start=2, end=4.5, kind="idle", speed=None),
                dict(start=4.5, end=8, kind="active", speed=2),
            ]
            path.write_text(json.dumps(data), encoding="utf-8")
            html = folder / "report.html"
            result = self.cli(self.source, "--plan", path, "-o", dest, "--audio", "--report", html, "--json")
            self.assertEqual(result["estimated_duration"], 5.25)
            info = media.probe(dest)
            self.assertEqual((info["width"], info["height"]), (460, 260))
            self.assertAlmostEqual(info["duration"], 5.25, delta=.05)
            timing = media.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                                "-show_entries", "stream=duration", "-of", "csv=p=0", str(dest)])
            self.assertAlmostEqual(float(timing), info["duration"], delta=.06)
            self.assertIn("Saved cut plan", html.read_text(encoding="utf-8"))

    def test_bad_plan_never_replaces_output(self):
        with media.scratch(self.folder) as folder:
            path, dest = folder / "plan.json", folder / "demo.mp4"
            dest.write_bytes(b"original")
            self.cli("inspect", self.source, "--save-plan", path, "--json")
            data = json.loads(path.read_text(encoding="utf-8"))
            args = [self.source, "--plan", path, "-o", dest, "--force", "--json"]
            for row in data["segments"]:
                row["speed"] = None
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertIn("entire", self.cli(*args, success=False)["error"])
            data["segments"][0]["end"] += .1
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertIn("overlap", self.cli(*args, "--dry-run", success=False)["error"])
            self.assertEqual(dest.read_bytes(), b"original")
            self.assertFalse(list(folder.glob(".idlecut-*")))

    def test_gif_and_report(self):
        html = self.folder / "docs" / "comparison.html"
        data = self.export("demo.gif", "--max-mb", "1.0", "--report", html)
        self.assertLessEqual(data["output"]["bytes"], 1048576)
        self.assertLess(data["output"]["duration"], 5)
        page = html.read_text(encoding="utf-8")
        for token in ("<!doctype html>", "<svg", "<video", "<img", "../demo.gif", "%23", "</html>"):
            self.assertIn(token, page)
        self.assertNotIn("https://", page)

    def test_preset_single_export(self):
        data = self.cli(self.source, "--preset", "github-readme", "--json")
        self.assertEqual(Path(data["output"]["path"]), self.source.with_suffix(".idlecut.gif"))
        self.assertEqual(data["budget_bytes"], 9961472)
        self.assertEqual(data["attempts"][0]["fps"], 15)
        self.assertEqual(data["attempts"][0]["width"], 520)

    def test_batch_preview_and_glob(self):
        with media.scratch(self.folder) as folder:
            shutil.copyfile(self.source, folder / "demo.mp4")
            (folder / "bad.mov").write_bytes(b"corrupt")
            dest = folder / "exports"
            args = ["batch", folder, "--out-dir", dest, "--dry-run", "--json"]
            preview = self.cli(*args, "--glob", "*.mp4", "--format", "mp4",
                               "--fps", "10", "--width", "320", "--max-mb", "1",
                               "--preset", "github-readme")
            self.assertEqual((preview["total"], preview["planned"], preview["converted"]), (1, 1, 0))
            row, = preview["files"]
            self.assertEqual(Path(row["output"]), dest / "demo.mp4")
            self.assertEqual(row["budget_bytes"], 1048576)
            self.assertEqual((row["settings"]["width"], row["settings"]["fps"]), (320, 10))
            self.assertLess(row["estimated_duration"], row["input_duration"])
            self.assertIsNone(row["output_bytes"])
            self.assertEqual(self.cli(*args, "--glob", "*.avi")["total"], 0)
            self.assertFalse(dest.exists())

    def test_batch_continues_after_corrupt_file(self):
        with media.scratch(self.folder) as folder:
            (folder / "a.mp4").write_bytes(b"corrupt")
            (folder / "notes.txt").write_text("ignored")
            source = folder / "b.MP4"
            shutil.copyfile(self.source, source)
            dest = folder / "out"
            data = self.cli("batch", folder, "--out-dir", dest, "--preset", "slack", "--json", success=False)
            self.assertEqual((data["total"], data["converted"], data["failed"]), (2, 1, 1))
            bad, good = data["files"]
            self.assertEqual(bad["status"], "failed")
            self.assertTrue(bad["error"])
            self.assertFalse((dest / "a.mp4").exists())
            self.assertEqual(good["budget_bytes"], 15 * 1048576)
            self.assertEqual((good["input_duration"], good["input_bytes"]), (8, source.stat().st_size))
            self.assertLess(good["output_duration"], 5)
            self.assertEqual(good["output_bytes"], (dest / "b.mp4").stat().st_size)
            self.assertFalse(list(dest.glob(".idlecut-*")))

    def test_batch_existing_and_force(self):
        with media.scratch(self.folder) as folder:
            shutil.copyfile(self.source, folder / "clip.mp4")
            dest = folder / "out"
            dest.mkdir()
            existing = dest / "clip.mp4"
            existing.write_bytes(b"keep")
            args = ["batch", folder, "--out-dir", dest]
            self.assertEqual(self.cli(*args, "--json", success=False)["failed"], 1)
            skipped = self.cli(*args, "--skip-existing", "--json")
            self.assertEqual((skipped["failed"], skipped["skipped"]), (0, 1))
            self.assertEqual(existing.read_bytes(), b"keep")
            text = self.cli(*args, "--force")
            self.assertIn("1 converted", text)
            self.assertIn("8.000s /", text)
            self.assertIn(f"{existing.stat().st_size:,} bytes", text)
            self.assertGreater(existing.stat().st_size, 4)

    def test_batch_duplicate_stems_and_source_protection(self):
        with media.scratch(self.folder) as folder:
            for name in ("clip.mov", "clip.mp4"):
                (folder / name).write_bytes(b"keep")
            args = ["batch", folder, "--out-dir", folder, "--force", "--json"]
            data = self.cli(*args, success=False)
            self.assertEqual(data["failed"], 2)
            self.assertIn("multiple inputs", data["files"][0]["error"])
            data = self.cli(*args, "--glob", "*.mp4", success=False)
            self.assertIn("unsafe", data["files"][0]["error"])
            self.assertEqual((folder / "clip.mp4").read_bytes(), b"keep")

    def test_budget_retry(self):
        result = self.export("retry.gif", "--max-mb", "0.4")
        self.assertGreater(len(result["attempts"]), 1)
        self.assertGreater(result["attempts"][0]["bytes"], result["budget_bytes"])

    def test_mp4_and_sync(self):
        for mode in ("speedup", "trim", "drop"):
            name = mode + ".mp4"
            self.export(name, "--audio", "--mode", mode)
            path = self.folder / name
            info = media.probe(path)
            self.assertEqual((info["video_codec"], info["pixel_format"]), ("h264", "yuv420p"))
            self.assertLess(info["duration"], 5)
            timing = media.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                                "-show_entries", "stream=duration", "-of", "csv=p=0", str(path)])
            self.assertAlmostEqual(float(timing), info["duration"], delta=.06)
            media.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])
            self.assertLess(path.read_bytes().find(b"moov"), path.read_bytes().find(b"mdat"))

    def test_animated_webp(self):
        if "libwebp" not in media.run(["ffmpeg", "-hide_banner", "-encoders"]):
            self.skipTest("libwebp unavailable")
        self.export("demo.webp")
        self.assertIn(b"ANMF", (self.folder / "demo.webp").read_bytes())

    def test_silent_mov_and_motion_survives(self):
        source = self.folder / "silent.mov"
        media.run(["ffmpeg", "-v", "error", "-i", str(self.source), "-an", "-c:v", "copy", str(source)])
        dest = self.folder / "motion.mp4"
        result = self.cli(source, "-o", dest, "--mode", "trim", "--audio", "--json")
        self.assertFalse(result["audio"])
        self.assertAlmostEqual(result["output"]["duration"], 4.05, delta=.05)
        # A frozen still padded to the right duration must not pass.
        edited = self.cli("inspect", dest, "--json")
        self.assertFalse(edited["input"]["has_audio"])
        self.assertEqual(edited["freezes"], [])

    def test_impossible_cap_preserves_existing_file(self):
        out = self.folder / "old.gif"
        out.write_bytes(b"original")
        result = self.cli(self.source, "-o", out, "--force", "--max-mb", ".000001",
                          "--width", "240", "--fps", "5", "--colors", "64", "--json", success=False)
        self.assertIn("cannot fit", result["error"])
        self.assertEqual(out.read_bytes(), b"original")
        self.assertFalse(list(self.folder.glob(".idlecut-*")))

    def test_fully_static_silent_input(self):
        source = self.folder / "static.mkv"
        media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=160x120:d=2",
                   "-c:v", "libx264", str(source)])
        output = self.folder / "static.mp4"
        error = self.cli(source, "-o", output, "--mode", "drop", "--json", success=False)
        self.assertIn("entire", error["error"])
        self.assertFalse(output.exists())
        data = self.cli(source, "-o", output, "--mode", "trim", "--audio", "--json")
        self.assertFalse(data["audio"])
        self.assertAlmostEqual(data["output"]["duration"], .35, delta=.05)
