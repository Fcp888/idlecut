import math
import random
import unittest

from idlecut.timeline import Segment, atempo_factors, build_timeline


class TimelineTests(unittest.TestCase):
    def test_no_motion_or_no_pauses(self):
        self.assertEqual(build_timeline([], 0), [])
        self.assertEqual(build_timeline([], 5), [Segment(0, 5, "active", 1)])
        self.assertEqual(build_timeline([(0, 5)], 5), [Segment(0, 5, "idle", 8)])

    def test_clamp_sort_merge_and_ignore_invalid_ranges(self):
        raw = [(8, 10), (-1, 1), (.5, 3), (3, 4), (4, 4), (7, 6), (10, 14)]
        self.assertEqual(build_timeline(raw, 9, pad=0), [
            Segment(0, 4, "idle", 8), Segment(4, 8, "active", 1), Segment(8, 9, "idle", 8)])

    def test_merge_before_padding_and_keep_exact_threshold(self):
        result = build_timeline([(1, 3), (3.125, 4), (4.25, 5)], 6, pad=.25, min_active_s=.25)
        self.assertEqual([(s.start, s.end) for s in result if s.kind == "idle"],
                         [(1.25, 3.75), (4.5, 4.75)])

    def test_pad_only_at_motion(self):
        self.assertEqual(build_timeline([(0, 2), (3, 5)], 5, pad=.5), [
            Segment(0, 1.5, "idle", 8), Segment(1.5, 3.5, "active", 1),
            Segment(3.5, 5, "idle", 8)])
        self.assertEqual(build_timeline([(1, 2)], 3, pad=.6), [Segment(0, 3, "active", 1)])

    def test_modes(self):
        for mode, cap, expected in [("speedup", None, .5), ("speedup", .3, .3),
                                    ("speedup", .6, .5), ("trim", None, .35),
                                    ("trim", 6, 4), ("drop", None, 0)]:
            with self.subTest(mode=mode, cap=cap):
                pause, = build_timeline([(0, 4)], 4, mode=mode, max_idle=cap)
                self.assertAlmostEqual(pause.duration, expected)

    def test_partition_invariants(self):
        rng = random.Random(93)
        for _ in range(200):
            starts = [rng.uniform(-3, 12) for _ in range(15)]
            spans = [(t, t + rng.uniform(-.1, 2)) for t in starts]
            segments = build_timeline(spans, 10, mode=rng.choice(["speedup", "trim", "drop"]))
            self.assertEqual(segments[0].start, 0)
            self.assertEqual(segments[-1].end, 10)
            for a, b in zip(segments, segments[1:]):
                self.assertEqual(a.end, b.start)
                self.assertNotEqual(a.kind, b.kind)
            for segment in segments:
                self.assertGreater(segment.end, segment.start)
                self.assertTrue(0 <= segment.duration <= segment.end - segment.start)

    def test_invalid_inputs(self):
        for kwargs in [dict(max_idle=0), dict(pad=-1), dict(idle_speed=.9),
                       dict(mode="bad"), dict(pad=math.inf), dict(min_active_s=math.nan)]:
            with self.assertRaises(ValueError):
                build_timeline([], 1, **kwargs)
        with self.assertRaises(ValueError):
            build_timeline([(0, math.nan)], 2)

    def test_audio_factors(self):
        for speed in (.01, .5, .9, 1, 2, 3.7, 8, 128.2):
            chain = atempo_factors(speed)
            self.assertAlmostEqual(math.prod(chain), speed)
            self.assertTrue(all(.5 <= factor <= 2 for factor in chain))
        for invalid in (0, -1, math.inf, math.nan):
            with self.assertRaises(ValueError):
                atempo_factors(invalid)
