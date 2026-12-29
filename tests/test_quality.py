import unittest

from light_show.quality import evaluate_keyframes


class QualityTests(unittest.TestCase):
    def test_detects_sparse_unreachable_show(self):
        report = evaluate_keyframes(
            [
                {
                    "time": 0,
                    "color": [0, 0, 0],
                    "brightness": 0,
                    "pan": 0,
                    "tilt": 0,
                },
                {
                    "time": 0.1,
                    "color": [0, 0, 0],
                    "brightness": 0,
                    "pan": 540,
                    "tilt": 270,
                },
            ],
            duration=20,
        )
        self.assertGreater(report["unreachable_movements"], 0)
        self.assertGreater(report["longest_dark_gap_seconds"], 8)
        self.assertLess(report["score"], 100)
