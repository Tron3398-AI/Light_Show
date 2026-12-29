import unittest

from Effects import Effects


KEYFRAMES = [
    {
        "time": 0,
        "color": [0, 0, 0],
        "brightness": 0,
        "pan": 0,
        "tilt": 0,
        "transition": "fade",
        "pattern": "unison",
    },
    {
        "time": 2,
        "color": [200, 100, 50],
        "brightness": 1,
        "pan": 540,
        "tilt": 270,
        "transition": "fade",
        "pattern": "fan",
    },
]


class EffectsTests(unittest.TestCase):
    def test_rejects_invalid_refresh_rate(self):
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            Effects(0)

    def test_compiled_timeline_interpolates_and_carries_pattern(self):
        timeline = Effects().compile(KEYFRAMES)
        frame = timeline.frame_at(1)
        self.assertEqual(frame["color"], [100, 50, 25])
        self.assertAlmostEqual(frame["brightness"], 0.5)
        self.assertEqual(frame["pattern"], "fan")

    def test_compiled_timeline_rejects_duplicate_times(self):
        invalid = [dict(KEYFRAMES[0]), {**KEYFRAMES[1], "time": 0}]
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            Effects().compile(invalid)

    def test_final_frame_holds_after_last_keyframe(self):
        frame = Effects().compile(KEYFRAMES).frame_at(99)
        self.assertEqual(frame["color"], [200, 100, 50])
        self.assertEqual(frame["brightness"], 1)
