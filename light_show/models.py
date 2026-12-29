"""Versioned data models and validation for light-show files.

The original project stored a small metadata object and a list of keyframes.
That format remains supported as schema version 1. New files use schema version
2 and may include RGBW, strobe, movement speed, and two-fixture patterns.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


TRANSITIONS = {"snap", "fade", "linear", "ease_in", "ease_out", "ease_in_out", "ease"}
PATTERNS = {"mirror", "unison", "fan", "cross", "alternate", "chase"}


class ShowValidationError(ValueError):
    """Raised when a show file is unsafe or internally inconsistent."""

    def __init__(self, problems: list[str] | str):
        if isinstance(problems, str):
            problems = [problems]
        self.problems = problems
        super().__init__("; ".join(problems))


def _number(
    value: Any,
    label: str,
    minimum: float,
    maximum: float,
    problems: list[str],
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        problems.append(f"{label} must be a number")
        return minimum
    number = float(value)
    if not math.isfinite(number):
        problems.append(f"{label} must be finite")
        return minimum
    if number < minimum or number > maximum:
        problems.append(f"{label} must be between {minimum} and {maximum}")
    return number


@dataclass(frozen=True)
class Keyframe:
    time: float
    color: tuple[int, int, int]
    brightness: float
    pan: float
    tilt: float
    transition: str = "fade"
    white: int = 0
    strobe: int = 0
    speed: int = 0
    pattern: str = "mirror"
    phase: int = 0

    @classmethod
    def from_dict(cls, value: Any, index: int) -> "Keyframe":
        label = f"keyframes[{index}]"
        if not isinstance(value, dict):
            raise ShowValidationError(f"{label} must be an object")

        problems: list[str] = []
        time_value = _number(value.get("time"), f"{label}.time", 0.0, 86_400.0, problems)
        brightness = _number(
            value.get("brightness"), f"{label}.brightness", 0.0, 1.0, problems
        )
        pan = _number(value.get("pan"), f"{label}.pan", 0.0, 540.0, problems)
        tilt = _number(value.get("tilt"), f"{label}.tilt", 0.0, 270.0, problems)

        color_value = value.get("color")
        color: list[int] = [0, 0, 0]
        if not isinstance(color_value, (list, tuple)) or len(color_value) != 3:
            problems.append(f"{label}.color must contain exactly three RGB values")
        else:
            color = [
                int(round(_number(component, f"{label}.color[{offset}]", 0, 255, problems)))
                for offset, component in enumerate(color_value)
            ]

        transition = str(value.get("transition", "fade"))
        if transition not in TRANSITIONS:
            problems.append(
                f"{label}.transition must be one of {', '.join(sorted(TRANSITIONS))}"
            )

        pattern = str(value.get("pattern", "mirror"))
        if pattern not in PATTERNS:
            problems.append(f"{label}.pattern must be one of {', '.join(sorted(PATTERNS))}")

        white = int(round(_number(value.get("white", 0), f"{label}.white", 0, 255, problems)))
        strobe = int(
            round(_number(value.get("strobe", 0), f"{label}.strobe", 0, 255, problems))
        )
        speed = int(round(_number(value.get("speed", 0), f"{label}.speed", 0, 255, problems)))
        phase = int(round(_number(value.get("phase", 0), f"{label}.phase", 0, 1_000_000, problems)))

        if problems:
            raise ShowValidationError(problems)
        return cls(
            time=time_value,
            color=(color[0], color[1], color[2]),
            brightness=brightness,
            pan=pan,
            tilt=tilt,
            transition=transition,
            white=white,
            strobe=strobe,
            speed=speed,
            pattern=pattern,
            phase=phase,
        )

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "time": round(self.time, 4),
            "color": list(self.color),
            "brightness": round(self.brightness, 4),
            "pan": round(self.pan, 3),
            "tilt": round(self.tilt, 3),
            "transition": self.transition,
        }
        if self.white:
            result["white"] = self.white
        if self.strobe:
            result["strobe"] = self.strobe
        if self.speed:
            result["speed"] = self.speed
        if self.pattern != "mirror":
            result["pattern"] = self.pattern
        if self.phase:
            result["phase"] = self.phase
        return result


@dataclass(frozen=True)
class Show:
    song: str
    duration: float
    tempo: float | None
    keyframes: tuple[Keyframe, ...]
    schema_version: int = 2
    title: str | None = None
    generated_by: str | None = None
    fixture_profile: str = "mfl_13ch"
    extra_metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value: Any) -> "Show":
        if not isinstance(value, dict):
            raise ShowValidationError("show root must be an object")

        problems: list[str] = []
        schema_version = value.get("schema_version", 1)
        if not isinstance(schema_version, int) or schema_version not in (1, 2):
            problems.append("schema_version must be 1 or 2")
            schema_version = 1

        metadata = value.get("metadata")
        if not isinstance(metadata, dict):
            problems.append("metadata must be an object")
            metadata = {}

        song = metadata.get("song")
        if not isinstance(song, str) or not song.strip():
            problems.append("metadata.song must be a non-empty filename")
            song = ""
        elif Path(song).name != song:
            problems.append("metadata.song must be a filename, not a path")

        raw_keyframes = value.get("keyframes")
        keyframes: list[Keyframe] = []
        if not isinstance(raw_keyframes, list) or not raw_keyframes:
            problems.append("keyframes must be a non-empty array")
        else:
            for index, item in enumerate(raw_keyframes):
                try:
                    keyframes.append(Keyframe.from_dict(item, index))
                except ShowValidationError as error:
                    problems.extend(error.problems)

        for index in range(1, len(keyframes)):
            if keyframes[index].time <= keyframes[index - 1].time:
                problems.append(
                    f"keyframes[{index}].time must be greater than the previous timestamp"
                )

        if keyframes and keyframes[0].time != 0.0:
            problems.append("the first keyframe must start at time 0.0")

        raw_duration = metadata.get("duration")
        if raw_duration is None and keyframes:
            raw_duration = keyframes[-1].time
        duration = _number(raw_duration, "metadata.duration", 0.001, 86_400.0, problems)
        if keyframes and keyframes[-1].time > duration + 0.05:
            problems.append("the final keyframe cannot occur after metadata.duration")

        tempo: float | None = None
        if metadata.get("tempo") is not None:
            tempo = _number(metadata.get("tempo"), "metadata.tempo", 1.0, 400.0, problems)

        fixture_profile = str(metadata.get("fixture_profile", "mfl_13ch"))
        if not fixture_profile.replace("_", "").replace("-", "").isalnum():
            problems.append("metadata.fixture_profile contains unsafe characters")

        if problems:
            raise ShowValidationError(problems)

        known_metadata = {
            "song",
            "duration",
            "tempo",
            "title",
            "generated_by",
            "fixture_profile",
        }
        extra_metadata = {key: item for key, item in metadata.items() if key not in known_metadata}
        return cls(
            song=song,
            duration=duration,
            tempo=tempo,
            keyframes=tuple(keyframes),
            schema_version=max(2, schema_version),
            title=metadata.get("title"),
            generated_by=metadata.get("generated_by"),
            fixture_profile=fixture_profile,
            extra_metadata=extra_metadata,
        )

    def to_dict(self) -> dict[str, Any]:
        metadata: dict[str, Any] = dict(self.extra_metadata)
        metadata.update(
            {
                "song": self.song,
                "duration": round(self.duration, 3),
                "fixture_profile": self.fixture_profile,
            }
        )
        if self.tempo is not None:
            metadata["tempo"] = self.tempo
        if self.title:
            metadata["title"] = self.title
        if self.generated_by:
            metadata["generated_by"] = self.generated_by
        return {
            "schema_version": 2,
            "metadata": metadata,
            "keyframes": [keyframe.to_dict() for keyframe in self.keyframes],
        }

    def audio_path(self, root: Path) -> Path:
        root = root.resolve()
        path = (root / self.song).resolve()
        if path.parent != root:
            raise ShowValidationError("audio file must be directly inside the project directory")
        return path


def load_show(path: str | Path) -> Show:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ShowValidationError(f"show file not found: {path}") from error
    except json.JSONDecodeError as error:
        raise ShowValidationError(
            f"show file is not valid JSON at line {error.lineno}, column {error.colno}"
        ) from error
    except OSError as error:
        raise ShowValidationError(f"could not read show file: {error}") from error
    return Show.from_dict(data)


def save_show(show: Show, path: str | Path) -> None:
    """Validate and atomically replace a show file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(show.to_dict(), indent=2, allow_nan=False) + "\n"
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temporary_file:
            temporary_file.write(payload)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
