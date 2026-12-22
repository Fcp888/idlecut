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

    def test_gif_and_report(self):
        html = self.folder / "docs" / "comparison.html"
        data = self.export("demo.gif", "--max-mb", "1.0", "--report", html)
        self.assertLessEqual(data["output"]["bytes"], 1048576)
        self.assertLess(data["output"]["duration"], 5)
        page = html.read_text(encoding="utf-8")
        for token in ("<!doctype html>", "<svg", "<video", "<img", "../demo.gif", "%23", "</html>"):
            self.assertIn(token, page)
        self.assertNotIn("https://", page)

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
