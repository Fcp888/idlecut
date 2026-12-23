import json
import math
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import tests  # Add src to sys.path under discover -s tests.
from idlecut import cutplan, media
from idlecut.cli import arguments, process
from idlecut.timeline import build_timeline


class CutPlanTests(unittest.TestCase):
    def setUp(self):
        context = media.scratch(Path.cwd())
        self.folder = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.source = self.folder / "source.mp4"
        self.source.write_bytes(b"clip")
        self.info = dict(width=640, height=360, duration=5.0, bytes=4, has_audio=False)
        self.path = self.folder / "plan.json"
        self.segments = build_timeline([(1, 4)], 5, pad=0)
        cutplan.save(self.path, self.source, self.info, None, self.segments)
        self.data = json.loads(self.path.read_text(encoding="utf-8"))

    def load(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return cutplan.load(self.path, self.source, self.info)

    def test_round_trip_and_edit(self):
        self.assertEqual(self.data["schemaVersion"], 1)
        self.assertEqual(self.load(self.data), (None, self.segments))
        self.data["crop"] = dict(x=1, y=1, width=600, height=320)
        first, pause, last = self.data["segments"]
        first.update(speed=.5, locked=False)
        pause.update(speed=1, locked=True)
        last.update(speed=None)
        crop, segments = self.load(self.data)
        self.assertEqual(crop, self.data["crop"])
        self.assertEqual([s.duration for s in segments], [2, 3, 0])
        self.assertEqual([s.as_dict() for s in segments], self.data["segments"])

    def test_plan_bypasses_analysis(self):
        args = arguments([str(self.source), "--plan", str(self.path), "--dry-run",
                          "--mode", "drop", "--crop", "-o", str(self.folder / "out.gif")])
        with patch.object(media, "require_tools"), patch.object(media, "probe", return_value=self.info), \
                patch.object(media, "capabilities", return_value=("gif", "-filter_complex_script")), \
                patch.object(media, "analyze", side_effect=AssertionError("unexpected detection")):
            self.info["video_index"] = 0
            result = process(args)
        self.assertEqual(result["timeline"], self.data["segments"])
        self.assertIsNone(result["crop"])
        self.assertEqual(result["freezes"], [])

    def test_source_must_match_even_when_length_is_unchanged(self):
        for field, value in [("width", 642), ("height", 400), ("duration", 5.01),
                             ("bytes", 3), ("fingerprint", ""), ("width", 640.0)]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                data = deepcopy(self.data)
                data["source"][field] = value
                self.load(data)
        self.source = self.source.rename(self.folder / "renamed.mp4")
        self.assertEqual(self.load(self.data), (None, self.segments))
        self.source.write_bytes(b"edit")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            self.load(self.data)

    def test_invalid_json_or_schema(self):
        for text in ("{", '{"schemaVersion": 1, "schemaVersion": 1}', "null", "[]"):
            self.path.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "invalid cut plan"):
                cutplan.load(self.path, self.source, self.info)
        for change in [dict(schemaVersion=2), dict(schemaVersion=True), dict(source=None),
                       dict(segments=[]), dict(segments={}), dict(segments=[None]),
                       dict(unexpected=True)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load({**self.data, **change})
        for section in (self.data, self.data["source"], self.data["segments"][0]):
            for key in list(section):
                value = section.pop(key)
                with self.subTest(missing=key), self.assertRaises(ValueError):
                    self.load(self.data)
                section[key] = value

    def test_invalid_boundaries(self):
        for i, changes in [(0, dict(start=-1)), (0, dict(start=.1)), (1, dict(start=.99)),
                           (1, dict(start=1.01)), (1, dict(end=1)), (1, dict(end=.5)),
                           (2, dict(end=5.01)), (2, dict(end=4.99)), (0, dict(start=False)),
                           (1, dict(end=math.nan)), (1, dict(start="1"))]:
            with self.subTest(index=i, changes=changes), self.assertRaises(ValueError):
                data = deepcopy(self.data)
                data["segments"][i].update(changes)
                self.load(data)

    def test_invalid_segment_fields(self):
        for key, values in [
            ("speed", [0, -1, False, True, "1", {}, math.nan, math.inf, -math.inf, 1e-320, 10**400]),
            ("kind", ["pause", None, []]), ("locked", [1, "true", None]), ("speeed", [1]),
        ]:
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    data = deepcopy(self.data)
                    data["segments"][1][key] = value
                    self.load(data)

    def test_invalid_crop(self):
        full = dict(x=0, y=0, width=640, height=360)
        for crop in [[], {}, dict(full, x=-1), dict(full, x=1), dict(full, y=1),
                     dict(full, height=0), dict(full, width=True), dict(full, y="0")]:
            with self.subTest(crop=crop), self.assertRaisesRegex(ValueError, "crop"):
                self.load(dict(self.data, crop=crop))
