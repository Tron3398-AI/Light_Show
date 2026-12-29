import json
import tempfile
import unittest
from pathlib import Path

from light_show.audio import SilentAudioBackend
from light_show.player import AudioRouteChanged, PlaybackConfig, ShowPlayer
from light_show.sync import AudioRoute


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def now(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


class FakeFixture:
    def __init__(self, name, channels):
        self.name = name
        self.values = [0] * channels
        self.history = []

    def set_channel(self, channel, value):
        self.values[channel] = value
        self.history.append((channel, value))


class FakeController:
    last = None

    def __init__(self):
        FakeController.last = self
        self.fixtures = []
        self.closed = False

    def add_fixture(self, profile, name, channels):
        fixture = FakeFixture(name, channels)
        self.fixtures.append(fixture)
        return fixture

    def close(self):
        self.closed = True


class FakeCustom:
    pass


class PlayerTests(unittest.TestCase):
    def make_project(self, root):
        source_root = Path(__file__).resolve().parents[1]
        (root / "config" / "fixtures").mkdir(parents=True)
        (root / "config" / "fixtures" / "mfl_13ch.json").write_text(
            (source_root / "config" / "fixtures" / "mfl_13ch.json").read_text()
        )
        (root / "config" / "patch.json").write_text(
            (source_root / "config" / "patch.json").read_text()
        )
        (root / "song.wav").write_bytes(b"fake")
        show = {
            "metadata": {"song": "song.wav", "duration": 2.0},
            "keyframes": [
                {
                    "time": 0,
                    "color": [0, 0, 0],
                    "brightness": 0,
                    "pan": 270,
                    "tilt": 135,
                    "transition": "snap",
                },
                {
                    "time": 1,
                    "color": [255, 0, 0],
                    "brightness": 1,
                    "pan": 540,
                    "tilt": 270,
                    "transition": "fade",
                },
            ],
        }
        (root / "show.json").write_text(json.dumps(show))

    def test_player_runs_to_metadata_duration_then_blacks_out(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_project(root)
            clock = FakeClock()
            backend = SilentAudioBackend(clock=clock.now)
            player = ShowPlayer(
                root,
                controller_factory=FakeController,
                custom_profile=FakeCustom,
                audio_backend=backend,
                route_detector=lambda: AudioRoute("built-in", "Built-in", "built_in"),
                clock=clock.now,
                sleeper=clock.sleep,
                config=PlaybackConfig(
                    refresh_rate=20,
                    lead_in_seconds=0,
                    fade_out_seconds=0,
                    watchdog_timeout_seconds=5,
                ),
                log=lambda message: None,
            )
            player.play(root / "show.json")

        controller = FakeController.last
        self.assertTrue(controller.closed)
        self.assertTrue(backend.stopped)
        for fixture in controller.fixtures:
            self.assertEqual(fixture.values[5], 0)
            self.assertTrue(any(channel == 5 and value > 0 for channel, value in fixture.history))

    def test_route_change_aborts_and_closes_controller(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_project(root)
            clock = FakeClock()
            calls = 0

            def route_detector():
                nonlocal calls
                calls += 1
                if calls == 1:
                    return AudioRoute("first", "Built-in", "built_in")
                return AudioRoute("second", "AirPlay", "airplay", measured_latency_seconds=2)

            player = ShowPlayer(
                root,
                controller_factory=FakeController,
                custom_profile=FakeCustom,
                audio_backend=SilentAudioBackend(clock=clock.now),
                route_detector=route_detector,
                clock=clock.now,
                sleeper=clock.sleep,
                config=PlaybackConfig(
                    refresh_rate=20,
                    lead_in_seconds=0,
                    fade_out_seconds=0,
                    watchdog_timeout_seconds=5,
                ),
                log=lambda message: None,
            )
            with self.assertRaises(AudioRouteChanged):
                player.play(root / "show.json")
        self.assertTrue(FakeController.last.closed)
        self.assertEqual(FakeController.last.fixtures[0].values[5], 0)
