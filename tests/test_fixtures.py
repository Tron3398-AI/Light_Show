import unittest
import time

from light_show.fixtures import (
    FixturePatch,
    FixtureProfile,
    SafetyWatchdog,
    render_fixture_frame,
)


PROFILE = FixtureProfile(
    name="test",
    channel_count=13,
    channels={
        "pan": 0,
        "pan_fine": 1,
        "tilt": 2,
        "tilt_fine": 3,
        "speed": 4,
        "dimmer": 5,
        "strobe": 6,
        "red": 7,
        "green": 8,
        "blue": 9,
    },
    pan_range_deg=540,
    tilt_range_deg=270,
    max_strobe=100,
)


class FixtureTests(unittest.TestCase):
    def test_mirror_and_safety_clamps(self):
        frame = {
            "pan": 100,
            "tilt": 300,
            "brightness": 2,
            "color": [300, -5, 40],
            "strobe": 255,
            "speed": 0,
            "pattern": "mirror",
        }
        patch = FixturePatch("right", "test", pan_mirror=True)
        result = render_fixture_frame(frame, patch, 1, 2, PROFILE)
        self.assertEqual(result["pan"], 440)
        self.assertEqual(result["tilt"], 270)
        self.assertEqual(result["dimmer"], 255)
        self.assertEqual(result["color"], [255, 0, 40])
        self.assertEqual(result["strobe"], 100)

    def test_alternate_dims_inactive_fixture(self):
        frame = {
            "pan": 100,
            "tilt": 100,
            "brightness": 1,
            "color": [20, 30, 40],
            "pattern": "alternate",
            "phase": 0,
        }
        inactive = render_fixture_frame(
            frame,
            FixturePatch("second", "test"),
            1,
            2,
            PROFILE,
        )
        self.assertLess(inactive["dimmer"], 40)

    def test_watchdog_blacks_out_and_reports_trip(self):
        class Session:
            blackout_count = 0

            def blackout(self):
                self.blackout_count += 1

        session = Session()
        messages = []
        watchdog = SafetyWatchdog(session, timeout_seconds=0.03, on_trip=messages.append)
        watchdog.start()
        time.sleep(0.08)
        watchdog.stop()
        self.assertEqual(session.blackout_count, 1)
        self.assertTrue(messages)
