"""Generate and run an explicit click/flash audio-latency calibration test."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from .models import Show, save_show
from .player import PlaybackConfig, ShowPlayer
from .sync import AudioRoute, detect_audio_route


CALIBRATION_AUDIO = ".light_show_calibration.wav"
CALIBRATION_SHOW = ".light_show/calibration_show.json"


def create_click_track(path: str | Path, duration_seconds: int = 9) -> None:
    path = Path(path)
    sample_rate = 44_100
    click_length = int(sample_rate * 0.045)
    total_samples = sample_rate * duration_seconds
    click_starts = {sample_rate * second for second in range(1, duration_seconds)}
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        frames = bytearray()
        for sample_index in range(total_samples):
            amplitude = 0.0
            for click_start in click_starts:
                offset = sample_index - click_start
                if 0 <= offset < click_length:
                    envelope = 1.0 - offset / click_length
                    amplitude = math.sin(2 * math.pi * 1_800 * offset / sample_rate) * envelope
                    break
            frames.extend(struct.pack("<h", int(amplitude * 24_000)))
        output.writeframes(frames)


def create_calibration_show(root: str | Path, duration_seconds: int = 9) -> Path:
    root = Path(root)
    audio_path = root / CALIBRATION_AUDIO
    show_path = root / CALIBRATION_SHOW
    create_click_track(audio_path, duration_seconds)
    keyframes = [
        {
            "time": 0.0,
            "color": [255, 255, 255],
            "white": 255,
            "brightness": 0.0,
            "pan": 270,
            "tilt": 135,
            "transition": "snap",
            "pattern": "unison",
        }
    ]
    for second in range(1, duration_seconds):
        keyframes.extend(
            [
                {
                    "time": float(second),
                    "color": [255, 255, 255],
                    "white": 255,
                    "brightness": 1.0,
                    "pan": 270,
                    "tilt": 135,
                    "transition": "snap",
                    "pattern": "unison",
                },
                {
                    "time": round(second + 0.09, 3),
                    "color": [255, 255, 255],
                    "white": 255,
                    "brightness": 0.0,
                    "pan": 270,
                    "tilt": 135,
                    "transition": "snap",
                    "pattern": "unison",
                },
            ]
        )
    keyframes.append(
        {
            "time": float(duration_seconds),
            "color": [255, 255, 255],
            "white": 0,
            "brightness": 0.0,
            "pan": 270,
            "tilt": 135,
            "transition": "snap",
            "pattern": "unison",
        }
    )
    show = Show.from_dict(
        {
            "schema_version": 2,
            "metadata": {
                "song": audio_path.name,
                "duration": duration_seconds,
                "title": "Audio latency calibration",
                "fixture_profile": "mfl_13ch",
            },
            "keyframes": keyframes,
        }
    )
    save_show(show, show_path)
    return show_path


def run_calibration_test(
    root: str | Path,
    candidate_latency_seconds: float,
    log=print,
) -> None:
    if not 0 <= candidate_latency_seconds <= 10:
        raise ValueError("candidate latency must be between 0 and 10 seconds")
    root = Path(root).resolve()
    detected = detect_audio_route()
    candidate_route = AudioRoute(
        device_id=f"calibration:{detected.device_id}",
        name=detected.name,
        kind=detected.kind,
        reported_latency_seconds=detected.reported_latency_seconds,
        measured_latency_seconds=candidate_latency_seconds,
    )
    show_path = create_calibration_show(root)
    player = ShowPlayer(
        root,
        route_detector=lambda: candidate_route,
        config=PlaybackConfig(
            refresh_rate=60,
            lead_in_seconds=0.75,
            dmx_output_latency_seconds=0,
            manual_show_offset_seconds=0,
            fade_out_seconds=0,
            watchdog_timeout_seconds=0.75,
            allow_strobe=False,
        ),
        log=log,
    )
    player.play(show_path)
