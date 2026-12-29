"""Fixture profiles, patching, and safe conversion from show values to DMX."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _dmx_byte(value: float) -> int:
    return int(round(_clamp(value, 0.0, 255.0)))


def _dmx_16bit(degrees: float, maximum: float) -> tuple[int, int]:
    normalized = _clamp(degrees / maximum, 0.0, 1.0)
    value = int(round(normalized * 65_535))
    return value >> 8, value & 0xFF


@dataclass(frozen=True)
class FixtureProfile:
    name: str
    channel_count: int
    channels: dict[str, int]
    pan_range_deg: float
    tilt_range_deg: float
    max_pan_speed_deg_per_second: float = 360.0
    max_tilt_speed_deg_per_second: float = 240.0
    max_strobe: int = 180

    @classmethod
    def from_file(cls, path: str | Path) -> "FixtureProfile":
        path = Path(path)
        value = json.loads(path.read_text(encoding="utf-8"))
        required = {"pan", "tilt", "speed", "dimmer", "red", "green", "blue"}
        channels = value.get("channels", {})
        missing = sorted(required - set(channels))
        if missing:
            raise ValueError(f"fixture profile is missing channels: {', '.join(missing)}")
        count = int(value["channel_count"])
        if any(not isinstance(index, int) or index < 0 or index >= count for index in channels.values()):
            raise ValueError("fixture profile contains an out-of-range channel")
        return cls(
            name=str(value.get("name") or path.stem),
            channel_count=count,
            channels=dict(channels),
            pan_range_deg=float(value.get("pan_range_deg", 540)),
            tilt_range_deg=float(value.get("tilt_range_deg", 270)),
            max_pan_speed_deg_per_second=float(
                value.get("max_pan_speed_deg_per_second", 360)
            ),
            max_tilt_speed_deg_per_second=float(
                value.get("max_tilt_speed_deg_per_second", 240)
            ),
            max_strobe=int(value.get("max_strobe", 180)),
        )


@dataclass(frozen=True)
class FixturePatch:
    name: str
    profile: str
    pan_mirror: bool = False
    pan_offset_deg: float = 0.0
    tilt_offset_deg: float = 0.0
    intensity_scale: float = 1.0
    home_pan_deg: float = 270.0
    home_tilt_deg: float = 135.0

    @classmethod
    def load_many(cls, path: str | Path) -> list["FixturePatch"]:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        fixtures = data.get("fixtures")
        if not isinstance(fixtures, list) or not fixtures:
            raise ValueError("patch must contain at least one fixture")
        return [
            cls(
                name=str(item["name"]),
                profile=str(item.get("profile", "mfl_13ch")),
                pan_mirror=bool(item.get("pan_mirror", False)),
                pan_offset_deg=float(item.get("pan_offset_deg", 0)),
                tilt_offset_deg=float(item.get("tilt_offset_deg", 0)),
                intensity_scale=float(item.get("intensity_scale", 1)),
                home_pan_deg=float(item.get("home_pan_deg", 270)),
                home_tilt_deg=float(item.get("home_tilt_deg", 135)),
            )
            for item in fixtures
        ]


class FixtureSession:
    """Owns the DMX controller and guarantees idempotent blackout/close."""

    def __init__(
        self,
        controller: Any,
        profile: FixtureProfile,
        patches: list[FixturePatch],
        custom_profile: Any,
        allow_strobe: bool = False,
    ):
        self.controller = controller
        self.profile = profile
        self.patches = patches
        self.allow_strobe = allow_strobe
        self.fixtures: list[Any] = []
        self._lock = threading.RLock()
        self._closed = False
        try:
            for patch in patches:
                fixture = controller.add_fixture(
                    custom_profile,
                    name=patch.name,
                    channels=profile.channel_count,
                )
                self.fixtures.append(fixture)
                function_channel = profile.channels.get("function")
                if function_channel is not None:
                    fixture.set_channel(function_channel, 0)
        except BaseException:
            self.blackout()
            self.close()
            raise

    def _set(self, fixture: Any, name: str, value: int) -> None:
        channel = self.profile.channels.get(name)
        if channel is not None:
            fixture.set_channel(channel, _dmx_byte(value))

    def apply(self, frame: dict[str, Any]) -> None:
        with self._lock:
            if self._closed:
                return
            for index, (fixture, patch) in enumerate(zip(self.fixtures, self.patches)):
                rendered = render_fixture_frame(
                    frame,
                    patch,
                    index,
                    len(self.fixtures),
                    self.profile,
                )
                if not self.allow_strobe:
                    rendered["strobe"] = 0
                pan_high, pan_low = _dmx_16bit(rendered["pan"], self.profile.pan_range_deg)
                tilt_high, tilt_low = _dmx_16bit(rendered["tilt"], self.profile.tilt_range_deg)
                self._set(fixture, "pan", pan_high)
                self._set(fixture, "pan_fine", pan_low)
                self._set(fixture, "tilt", tilt_high)
                self._set(fixture, "tilt_fine", tilt_low)
                self._set(fixture, "speed", rendered["speed"])
                self._set(fixture, "dimmer", rendered["dimmer"])
                self._set(fixture, "strobe", rendered["strobe"])
                self._set(fixture, "red", rendered["color"][0])
                self._set(fixture, "green", rendered["color"][1])
                self._set(fixture, "blue", rendered["color"][2])
                self._set(fixture, "white", rendered["white"])

    def blackout(self) -> None:
        with self._lock:
            if self._closed:
                return
            for fixture in self.fixtures:
                try:
                    self._set(fixture, "dimmer", 0)
                    self._set(fixture, "strobe", 0)
                    self._set(fixture, "red", 0)
                    self._set(fixture, "green", 0)
                    self._set(fixture, "blue", 0)
                    self._set(fixture, "white", 0)
                except BaseException:
                    pass

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            try:
                self.controller.close()
            finally:
                self._closed = True


def render_fixture_frame(
    frame: dict[str, Any],
    patch: FixturePatch,
    fixture_index: int,
    fixture_count: int,
    profile: FixtureProfile,
) -> dict[str, Any]:
    pattern = frame.get("pattern", "mirror")
    pan = float(frame["pan"])
    tilt = float(frame["tilt"])
    brightness = float(frame["brightness"]) * patch.intensity_scale

    if pattern == "mirror" and patch.pan_mirror:
        pan = profile.pan_range_deg - pan
    elif pattern == "fan":
        center = (fixture_count - 1) / 2
        pan += (fixture_index - center) * 70
    elif pattern == "cross" and fixture_index % 2:
        pan = profile.pan_range_deg - pan
        tilt = profile.tilt_range_deg - tilt
    elif pattern in {"alternate", "chase"}:
        active = int(frame.get("phase", 0)) % max(1, fixture_count)
        if fixture_index != active:
            brightness *= 0.12 if pattern == "alternate" else 0.0
    elif pattern == "unison":
        pass
    elif patch.pan_mirror:
        pan = profile.pan_range_deg - pan

    pan = _clamp(pan + patch.pan_offset_deg, 0, profile.pan_range_deg)
    tilt = _clamp(tilt + patch.tilt_offset_deg, 0, profile.tilt_range_deg)
    strobe = min(_dmx_byte(frame.get("strobe", 0)), profile.max_strobe)
    return {
        "pan": pan,
        "tilt": tilt,
        "dimmer": _dmx_byte(_clamp(brightness, 0, 1) * 255),
        "strobe": strobe,
        "speed": _dmx_byte(frame.get("speed", 0)),
        "white": _dmx_byte(frame.get("white", 0)),
        "color": [_dmx_byte(component) for component in frame["color"]],
    }


class SafetyWatchdog:
    """Blacks out the rig if the playback loop stops sending heartbeats."""

    def __init__(
        self,
        session: FixtureSession,
        timeout_seconds: float = 0.75,
        on_trip: Callable[[str], None] | None = None,
    ):
        self.session = session
        self.timeout_seconds = timeout_seconds
        self.on_trip = on_trip or (lambda message: None)
        self._heartbeat = time.monotonic()
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._monitor, daemon=True)

    def start(self) -> None:
        self._heartbeat = time.monotonic()
        self._thread.start()

    def beat(self) -> None:
        self._heartbeat = time.monotonic()

    def stop(self) -> None:
        self._stopped.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=1)

    def _monitor(self) -> None:
        while not self._stopped.wait(self.timeout_seconds / 3):
            if time.monotonic() - self._heartbeat > self.timeout_seconds:
                self.session.blackout()
                self.on_trip("Safety watchdog blacked out the fixtures")
                return
