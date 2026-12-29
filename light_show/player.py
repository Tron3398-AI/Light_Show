"""Cleanup-safe, calibration-aware real-time light-show playback."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from Effects import Effects

from .audio import MacAudioBackend
from .fixtures import FixturePatch, FixtureProfile, FixtureSession, SafetyWatchdog
from .models import Show, ShowValidationError, load_show
from .quality import evaluate_keyframes
from .sync import AudioRoute, CalibrationStore, detect_audio_route


@dataclass(frozen=True)
class PlaybackConfig:
    refresh_rate: float = 50.0
    lead_in_seconds: float = 0.5
    dmx_output_latency_seconds: float = 0.0
    manual_show_offset_seconds: float = 0.0
    fade_out_seconds: float = 0.25
    watchdog_timeout_seconds: float = 0.75
    allow_strobe: bool = False

    @classmethod
    def from_environment(cls) -> "PlaybackConfig":
        return cls(
            refresh_rate=float(os.environ.get("SHOW_REFRESH_RATE", "50")),
            lead_in_seconds=float(os.environ.get("SYNC_LEAD_IN", "0.5")),
            dmx_output_latency_seconds=float(os.environ.get("DMX_OUTPUT_LATENCY", "0.0")),
            manual_show_offset_seconds=float(
                os.environ.get(
                    "SYNC_MANUAL_OFFSET",
                    os.environ.get("AUDIO_DELAY", "0.0"),
                )
            ),
            fade_out_seconds=float(os.environ.get("SHOW_FADE_OUT", "0.25")),
            watchdog_timeout_seconds=float(os.environ.get("SHOW_WATCHDOG_TIMEOUT", "0.75")),
            allow_strobe=os.environ.get("SHOW_ALLOW_STROBE", "0") == "1",
        )

    def validate(self) -> None:
        if not 10 <= self.refresh_rate <= 100:
            raise ValueError("SHOW_REFRESH_RATE must be between 10 and 100")
        if not 0 <= self.lead_in_seconds <= 10:
            raise ValueError("SYNC_LEAD_IN must be between 0 and 10 seconds")
        if not 0 <= self.dmx_output_latency_seconds <= 2:
            raise ValueError("DMX_OUTPUT_LATENCY must be between 0 and 2 seconds")
        if not -2 <= self.manual_show_offset_seconds <= 2:
            raise ValueError("SYNC_MANUAL_OFFSET must be between -2 and 2 seconds")


class PlaybackStopped(Exception):
    """Raised internally when an operator stop is requested."""


class AudioRouteChanged(RuntimeError):
    """Raised when the operator changes outputs during a running show."""


class ShowPlayer:
    def __init__(
        self,
        project_root: str | Path,
        controller_factory: Callable[[], Any] | None = None,
        custom_profile: Any | None = None,
        audio_backend: Any | None = None,
        route_detector: Callable[[], AudioRoute] = detect_audio_route,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = print,
        config: PlaybackConfig | None = None,
        stop_event: threading.Event | None = None,
    ):
        self.root = Path(project_root).resolve()
        self.controller_factory = controller_factory
        self.custom_profile = custom_profile
        self.audio_backend = audio_backend or MacAudioBackend(log=log)
        self.route_detector = route_detector
        self.clock = clock
        self.sleeper = sleeper
        self.log = log
        self.config = config or PlaybackConfig.from_environment()
        self.stop_event = stop_event or threading.Event()
        self._session: FixtureSession | None = None

    def request_stop(self) -> None:
        self.stop_event.set()
        if self._session is not None:
            self._session.blackout()

    def preflight(self, show_path: str | Path) -> tuple[Show, Path, FixtureProfile, list[FixturePatch], AudioRoute]:
        self.config.validate()
        show = load_show(show_path)
        audio_path = show.audio_path(self.root)
        if not audio_path.is_file():
            raise ShowValidationError(f"audio file referenced by the show is missing: {show.song}")

        profile_path = self.root / "config" / "fixtures" / f"{show.fixture_profile}.json"
        profile = FixtureProfile.from_file(profile_path)
        patches = FixturePatch.load_many(self.root / "config" / "patch.json")
        wrong_profiles = [patch.name for patch in patches if patch.profile != show.fixture_profile]
        if wrong_profiles:
            raise ShowValidationError(
                f"fixture patch/profile mismatch for: {', '.join(wrong_profiles)}"
            )

        store = CalibrationStore(self.root / ".light_show" / "audio_profiles.json")
        route = store.apply(self.route_detector())
        if route.kind in {"bluetooth", "airplay", "unknown", "manual"} and not route.calibrated:
            raise ShowValidationError(
                f"{route.name} is a {route.kind} output and has not been calibrated; "
                "open the web UI and save its measured latency before running real lights"
            )
        return show, audio_path, profile, patches, route

    def _resolve_controller_types(self) -> tuple[Callable[[], Any], Any]:
        if self.controller_factory is not None and self.custom_profile is not None:
            return self.controller_factory, self.custom_profile
        from PyDMXControl.controllers import OpenDMXController
        from PyDMXControl.profiles.Generic import Custom

        return self.controller_factory or OpenDMXController, self.custom_profile or Custom

    def play(self, show_path: str | Path) -> None:
        """Validate everything first, then own hardware/audio through cleanup."""
        show, audio_path, profile, patches, route = self.preflight(show_path)
        controller_factory, custom_profile = self._resolve_controller_types()
        keyframes = [keyframe.to_dict() for keyframe in show.keyframes]
        timeline = Effects(step_rate=int(self.config.refresh_rate)).compile(keyframes)
        self.stop_event.clear()

        self.log(f"Validated {len(keyframes)} keyframes for {show.duration:.2f}s of audio")
        quality = evaluate_keyframes(show.keyframes, show.duration)
        self.log(
            f"Show quality preflight: {quality['score']}/100, "
            f"{quality['cues_per_minute']} cues/min"
        )
        for warning in quality["warnings"]:
            self.log(f"Quality warning: {warning}")
        controller = controller_factory()
        session = FixtureSession(
            controller,
            profile,
            patches,
            custom_profile,
            allow_strobe=self.config.allow_strobe,
        )
        self._session = session
        def watchdog_trip(message: str) -> None:
            self.log(message)
            self.stop_event.set()

        watchdog = SafetyWatchdog(
            session,
            timeout_seconds=self.config.watchdog_timeout_seconds,
            on_trip=watchdog_trip,
        )

        try:
            first_frame = timeline.frame_at(0.0)
            if first_frame is not None:
                preposition_frame = dict(first_frame)
                preposition_frame["brightness"] = 0.0
                preposition_frame["strobe"] = 0
                session.apply(preposition_frame)
            audible_start = self.audio_backend.start(
                audio_path,
                route,
                self.config.lead_in_seconds,
            )
            audible_start += self.config.manual_show_offset_seconds
            watchdog.start()
            self.log(
                f"Audible show start scheduled at monotonic {audible_start:.6f}; "
                f"DMX compensation {self.config.dmx_output_latency_seconds * 1000:.0f} ms; "
                f"manual trim {self.config.manual_show_offset_seconds * 1000:+.0f} ms"
            )

            interval = 1.0 / self.config.refresh_rate
            next_route_check = self.clock() + 1.0
            while True:
                if self.stop_event.is_set():
                    raise PlaybackStopped()
                now = self.clock()
                cue_time = (
                    now
                    + self.config.dmx_output_latency_seconds
                    - audible_start
                )
                if cue_time >= show.duration:
                    break
                if now >= next_route_check:
                    current_route = self.route_detector()
                    if current_route.device_id != route.device_id:
                        raise AudioRouteChanged(
                            f"audio output changed from {route.name} to {current_route.name}; "
                            "the show was blacked out to prevent desynchronization"
                        )
                    next_route_check = now + 1.0
                if cue_time >= 0:
                    frame = timeline.frame_at(cue_time)
                    if frame is not None:
                        session.apply(frame)
                watchdog.beat()
                self.sleeper(interval)

            final_frame = timeline.frame_at(show.duration)
            fade_seconds = max(0.0, self.config.fade_out_seconds)
            if final_frame is not None and fade_seconds > 0:
                fade_start = self.clock()
                while not self.stop_event.is_set():
                    progress = (self.clock() - fade_start) / fade_seconds
                    if progress >= 1:
                        break
                    faded = dict(final_frame)
                    faded["brightness"] = final_frame["brightness"] * (1 - progress)
                    session.apply(faded)
                    watchdog.beat()
                    self.sleeper(interval)
            self.log("Show finished")
        except PlaybackStopped:
            self.log("Show stopped by operator")
        finally:
            watchdog.stop()
            try:
                self.audio_backend.stop()
            finally:
                session.blackout()
                self.sleeper(0.15)
                session.close()
                self._session = None
