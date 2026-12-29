"""Captured DMX controller used by the browser simulator."""

import threading

# Module-level hooks, replaced by prepare() before each show run.
_cancel_event = threading.Event()
_on_change = lambda: None  # noqa: E731
_REGISTRY = []  # every FakeFixture created by the current show run


class Custom:
    """Stand-in for PyDMXControl.profiles.Generic.Custom (marker class only)."""


class FakeFixture:
    """Captures set_channel() writes into a thread-safe 0-based channel array."""

    def __init__(self, name, channels):
        self.name = name
        self.channel_count = channels
        self._values = [0] * channels
        self._lock = threading.Lock()

    def set_channel(self, channel, value):
        channel = int(channel)
        value = max(0, min(255, int(value)))
        if 0 <= channel < self.channel_count:
            with self._lock:
                self._values[channel] = value
            _on_change()
        return self

    def get_channels(self):
        with self._lock:
            return list(self._values)


class OpenDMXController:
    """Fake controller: registers fixtures, performs no hardware I/O."""

    def __init__(self, *args, **kwargs):
        self.fixtures = []

    def add_fixture(self, profile, name="Fixture", channels=13, **kwargs):
        fixture = FakeFixture(name, channels)
        self.fixtures.append(fixture)
        _REGISTRY.append(fixture)
        _on_change()
        return fixture

    def sleep_till_enter(self):
        _cancel_event.wait()

    def sleep_till_interrupt(self):
        self.sleep_till_enter()

    def close(self, *args, **kwargs):
        pass

    def all_off(self, *args, **kwargs):
        pass

    def all_on(self, *args, **kwargs):
        pass


def snapshot():
    """Current DMX state of every fixture in the running/last show."""
    return [{"name": f.name, "channels": f.get_channels()} for f in _REGISTRY]


def blackout():
    """Zero every channel of every fixture (lights off when the show ends)."""
    for f in _REGISTRY:
        with f._lock:
            f._values = [0] * f.channel_count
    _on_change()


def prepare(cancel_event, on_change):
    """Reset capture state without modifying Python's import system."""
    global _cancel_event, _on_change
    _cancel_event = cancel_event
    _on_change = on_change
    _REGISTRY.clear()
