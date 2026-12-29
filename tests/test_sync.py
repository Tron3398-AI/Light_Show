import tempfile
import unittest
from pathlib import Path

from light_show.sync import AudioRoute, CalibrationStore


class CalibrationStoreTests(unittest.TestCase):
    def test_round_trip_by_device_identifier(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CalibrationStore(Path(directory) / "profiles.json")
            route = AudioRoute("device-1", "Living Room", "airplay", 2.0)
            saved = store.save(route, measured_latency_seconds=2.15, manual_trim_seconds=-0.02)
            loaded = store.apply(route)
        self.assertTrue(saved.calibrated)
        self.assertAlmostEqual(loaded.effective_latency_seconds, 2.13)

    def test_uncalibrated_route_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CalibrationStore(Path(directory) / "profiles.json")
            route = AudioRoute(
                "candidate",
                "Candidate",
                "bluetooth",
                measured_latency_seconds=0.3,
            )
            self.assertEqual(store.apply(route), route)
