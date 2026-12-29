"""Audio backends that report the expected audible start on a monotonic clock."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from .sync import AudioRoute


class MacAudioBackend:
    def __init__(self, log: Callable[[str], None] = print):
        self.log = log
        self.player = None
        self.process: subprocess.Popen[str] | None = None

    def start(
        self,
        audio_path: str | Path,
        route: AudioRoute,
        lead_in_seconds: float,
    ) -> float:
        """Start audio and return its expected audible-start monotonic time."""
        path = Path(audio_path)
        if not path.is_file():
            raise FileNotFoundError(f"audio file not found: {path.name}")

        try:
            from AVFoundation import AVAudioPlayer
            from Foundation import NSURL

            url = NSURL.fileURLWithPath_(str(path))
            player, error = AVAudioPlayer.alloc().initWithContentsOfURL_error_(url, None)
            if player is None:
                raise RuntimeError(f"AVAudioPlayer initialization failed: {error}")
            if not player.prepareToPlay():
                raise RuntimeError("AVAudioPlayer could not prepare the audio file")
            device_now = player.deviceCurrentTime()
            monotonic_now = time.monotonic()
            if not player.playAtTime_(device_now + lead_in_seconds):
                raise RuntimeError("AVAudioPlayer rejected the scheduled start")
            self.player = player
            device_start = monotonic_now + lead_in_seconds
            self.log(
                f"Audio scheduled through {route.name} ({route.kind}); "
                f"output latency {route.effective_latency_seconds * 1000:.0f} ms"
            )
            return device_start + route.effective_latency_seconds
        except Exception as error:
            self.log(f"Scheduled AVFoundation playback unavailable ({error}); using afplay")

        afplay = shutil.which("afplay")
        if not afplay:
            raise RuntimeError("neither AVFoundation nor afplay is available")
        if lead_in_seconds > 0:
            time.sleep(lead_in_seconds)
        start = time.monotonic()
        self.process = subprocess.Popen([afplay, str(path)])
        return start + route.effective_latency_seconds

    def stop(self) -> None:
        if self.player is not None:
            try:
                self.player.stop()
            finally:
                self.player = None
        if self.process is not None:
            try:
                if self.process.poll() is None:
                    self.process.terminate()
                    self.process.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                if self.process.poll() is None:
                    self.process.kill()
            finally:
                self.process = None


class SilentAudioBackend:
    """Simulator/test backend that advances time without making sound."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.stopped = False

    def start(
        self,
        audio_path: str | Path,
        route: AudioRoute,
        lead_in_seconds: float,
    ) -> float:
        self.stopped = False
        return self.clock() + lead_in_seconds + route.effective_latency_seconds

    def stop(self) -> None:
        self.stopped = True
