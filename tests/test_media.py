import unittest
from pathlib import Path
from unittest.mock import patch

from idlecut import media
from idlecut.budget import candidates, fit
from idlecut.cli import budget_bytes, threshold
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
