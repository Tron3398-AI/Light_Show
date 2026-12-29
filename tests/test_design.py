import unittest

from light_show.design import compile_creative_plan, validate_creative_plan
from light_show.models import Keyframe, ShowValidationError


class DesignTests(unittest.TestCase):
    def setUp(self):
        self.summary = {
            "duration": 8.0,
            "tempo": 120,
            "beats": [index * 0.5 for index in range(17)],
            "onsets": [index * 0.25 for index in range(33)],
            "drops": [4.0],
            "timeline": [
                {
                    "time": index * 0.25,
                    "loudness": min(1, index / 20),
                    "brightness": 0.5,
                    "bass": 0.8 if index == 16 else 0.2,
                    "note": 0,
                }
                for index in range(33)
            ],
        }
        self.plan = {
            "title": "Test",
            "sections": [
                {
                    "name": "verse",
                    "motif": "blue drift",
                    "start": 0,
                    "end": 4,
                    "energy": "medium",
                    "palette": [[0, 20, 255], [80, 0, 255]],
                    "movement": "drift",
                    "pattern": "mirror",
                },
                {
                    "name": "chorus",
                    "motif": "gold sweep",
                    "start": 4,
                    "end": 8,
                    "energy": "high",
                    "palette": [[255, 90, 0], [255, 255, 40]],
                    "movement": "sweep",
                    "pattern": "fan",
                },
            ],
        }

    def test_compiler_is_deterministic_and_reaches_audio_end(self):
        first = compile_creative_plan(self.plan, self.summary)
        second = compile_creative_plan(self.plan, self.summary)
        self.assertEqual(first, second)
        self.assertEqual(first[0]["time"], 0)
        self.assertEqual(first[-1]["time"], 8)
        self.assertTrue(any(frame["brightness"] == 1 for frame in first))
        for index, frame in enumerate(first):
            Keyframe.from_dict(frame, index)
        for previous, current in zip(first, first[1:]):
            elapsed = current["time"] - previous["time"]
            self.assertLessEqual(abs(current["pan"] - previous["pan"]), 360 * elapsed + 0.01)
            self.assertLessEqual(abs(current["tilt"] - previous["tilt"]), 240 * elapsed + 0.01)

    def test_plan_must_cover_song(self):
        self.plan["sections"][-1]["end"] = 6
        with self.assertRaisesRegex(ShowValidationError, "does not reach"):
            validate_creative_plan(self.plan, 8)
