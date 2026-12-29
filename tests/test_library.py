import tempfile
import unittest
from pathlib import Path

from light_show.library import ShowLibrary
from light_show.models import Show, ShowValidationError, load_show


class ShowLibraryTests(unittest.TestCase):
    def test_archive_list_and_activate(self):
        show = Show.from_dict(
            {
                "metadata": {
                    "song": "song.wav",
                    "duration": 1,
                    "title": "My Test Show",
                },
                "keyframes": [
                    {
                        "time": 0,
                        "color": [0, 0, 0],
                        "brightness": 0,
                        "pan": 270,
                        "tilt": 135,
                    },
                    {
                        "time": 1,
                        "color": [255, 0, 0],
                        "brightness": 1,
                        "pan": 300,
                        "tilt": 120,
                    },
                ],
            }
        )
        with tempfile.TemporaryDirectory() as directory:
            library = ShowLibrary(Path(directory) / "shows")
            show_id = library.archive(show)
            self.assertEqual(library.list()[0]["title"], "My Test Show")
            destination = Path(directory) / "active.json"
            library.activate(show_id, destination)
            self.assertEqual(load_show(destination), show)

    def test_activate_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as directory:
            library = ShowLibrary(Path(directory))
            with self.assertRaises(ShowValidationError):
                library.activate("../show.json", Path(directory) / "active.json")
