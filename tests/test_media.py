import unittest
from pathlib import Path
from unittest.mock import patch

from idlecut import media
from idlecut.budget import candidates, fit
from idlecut.cli import budget_bytes, parse_region, threshold
from idlecut.encode import clock_expression
from idlecut.timeline import build_timeline


class MediaTests(unittest.TestCase):
    def test_parse_freeze_and_eof(self):
        lines = ["lavfi.freezedetect.freeze_start=0", "lavfi.freezedetect.freeze_duration=2",
                 "lavfi.freezedetect.freeze_end=2", "lavfi.freezedetect.freeze_start=4.01"]
        spans, crop = media.parse_metadata(lines, 6, 100, 100, 8)
        self.assertEqual(spans, [(0, 2), (4.01, 6)])
        self.assertIsNone(crop)

    def test_crop_union_rounds_outward(self):
        lines = [f"lavfi.cropdetect.{k}={v}" for k, v in
                 [("x1", 12), ("x2", 85), ("y1", 17), ("y2", 80), ("x1", 11)]]
        self.assertEqual(media.parse_metadata(lines, 6, 100, 100, 4)[1],
                         dict(x=6, y=12, width=84, height=74))
        self.assertIsNone(media.parse_metadata(lines, 6, 200, 200, 4)[1])

    def test_tool_errors(self):
        with patch("idlecut.media.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "ffprobe missing"):
                media.require_tools()
        with patch("idlecut.media.run", side_effect=["ffmpeg version 6.1", " V....D gif"]):
            with self.assertRaisesRegex(ValueError, "libwebp"):
                media.capabilities("webp", False)

    def test_noise_and_budget(self):
        self.assertAlmostEqual(threshold("-60dB"), .001)
        self.assertAlmostEqual(threshold("0.003"), .003)
        for bad in ("nan", "1dB", "-2", "0,anything"):
            with self.assertRaises(ValueError):
                threshold(bad)
        self.assertEqual(budget_bytes("9.5"), 9961472)
        self.assertEqual(budget_bytes(".4"), 419430)
        with self.assertRaises(ValueError):
            budget_bytes("NaN")

    def test_ignore_region_parsing_and_filter_placement(self):
        self.assertEqual(parse_region("10, 20, 80, 24"), (10, 20, 80, 24))
        for bad in ("1,2,3", "-1,0,10,10", "0,0,0,10", "a,b,c,d"):
            with self.assertRaises(ValueError):
                parse_region(bad)
        captured = {}

        class FakeProc:
            def __init__(self, cmd, **kwargs):
                captured["cmd"] = cmd
                self.stdout = iter([])

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def wait(self):
                return 0

        with patch("idlecut.media.subprocess.Popen", side_effect=FakeProc):
            media.analyze(Path("in.mp4"), {"video_index": 0, "duration": 4.0, "width": 320, "height": 180},
                          0.001, 0.8, True, 8, ignore_regions=[(240, 0, 80, 24)])
        vf = captured["cmd"][captured["cmd"].index("-vf") + 1]
        self.assertLess(vf.index("cropdetect="), vf.index("drawbox=x=240:y=0:w=80:h=24:color=black@1:t=fill"))
        self.assertLess(vf.index("drawbox="), vf.index("freezedetect="))

    def test_long_clock_is_balanced(self):
        segments = build_timeline([(2*i, 2*i+1) for i in range(500)], 1000)
        expr = clock_expression(segments)
        depth = peak = 0
        for ch in expr:
            depth += (ch == "(") - (ch == ")")
            peak = max(peak, depth)
        self.assertEqual(depth, 0)
        self.assertLess(peak, 15)


class BudgetTests(unittest.TestCase):
    def test_ladder_and_floors(self):
        for fmt in ["gif", "webp", "mp4"]:
            steps = list(candidates(fmt, 1235, 30))
            self.assertEqual(steps, list(candidates(fmt, 1235, 30)))
            self.assertEqual(len(set(steps)), len(steps))
            self.assertEqual((steps[-1].width, steps[-1].fps), (320, 6))
        self.assertEqual([s.colors for s in list(candidates("gif", 640, 15))[:3]], [256, 128, 64])
        self.assertEqual(len(list(candidates("gif", 200, 4, 16))), 1)

    def test_nonmonotone_and_exact_limit(self):
        with media.scratch(Path.cwd()) as folder:
            target = folder / "out"
            sizes = iter([11, 13, 10])

            def encode(option):
                target.write_bytes(bytes(next(sizes)))
                return target

            attempts = fit(candidates("gif", 640, 12), 10, encode)
            self.assertEqual([s["bytes"] for s in attempts], [11, 13, 10])
            with self.assertRaisesRegex(ValueError, "smallest 10"):
                fit(candidates("mp4", 640, 15), 9, lambda _: target)
