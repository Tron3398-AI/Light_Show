import json
import tempfile
import unittest
from pathlib import Path

from light_show.models import Show, ShowValidationError, load_show, save_show


def valid_show_data():
    return {
        "metadata": {"song": "song.wav", "duration": 3.0, "tempo": 120},
        "keyframes": [
            {
                "time": 0,
                "color": [0, 0, 0],
                "brightness": 0,
                "pan": 270,
                "tilt": 135,
                "transition": "fade",
            },
            {
                "time": 2,
                "color": [255, 20, 10],
                "brightness": 1,
                "pan": 500,
                "tilt": 200,
                "transition": "snap",
            },
        ],
    }


class ShowModelTests(unittest.TestCase):
    def test_legacy_show_is_loaded_as_version_two(self):
        show = Show.from_dict(valid_show_data())
        self.assertEqual(show.schema_version, 2)
        self.assertEqual(show.song, "song.wav")
        self.assertEqual(len(show.keyframes), 2)

    def test_rejects_path_traversal_and_bad_ranges(self):
        data = valid_show_data()
        data["metadata"]["song"] = "../secret.wav"
        data["keyframes"][1]["brightness"] = 5
        with self.assertRaises(ShowValidationError) as caught:
            Show.from_dict(data)
        self.assertIn("filename, not a path", str(caught.exception))
        self.assertIn("brightness", str(caught.exception))

    def test_rejects_duplicate_or_unordered_times(self):
        data = valid_show_data()
        data["keyframes"][1]["time"] = 0
        with self.assertRaisesRegex(ShowValidationError, "greater than"):
            Show.from_dict(data)

    def test_save_is_valid_json_and_round_trips(self):
        show = Show.from_dict(valid_show_data())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "show.json"
            save_show(show, path)
            json.loads(path.read_text())
            loaded = load_show(path)
        self.assertEqual(loaded, show)
