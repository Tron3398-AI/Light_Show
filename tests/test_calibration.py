import tempfile
import unittest
from pathlib import Path

from light_show.calibration import CALIBRATION_AUDIO, create_calibration_show
from light_show.models import load_show


class CalibrationTests(unittest.TestCase):
    def test_creates_click_track_and_safe_flash_show(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            show_path = create_calibration_show(root, duration_seconds=3)
            show = load_show(show_path)
            self.assertTrue((root / CALIBRATION_AUDIO).is_file())
        self.assertEqual(show.duration, 3)
        self.assertEqual(show.keyframes[0].brightness, 0)
        self.assertEqual(show.keyframes[-1].brightness, 0)
        self.assertTrue(any(frame.brightness == 1 for frame in show.keyframes))
