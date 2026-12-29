"""Turn a compact AI creative plan into deterministic, fixture-safe keyframes."""

from __future__ import annotations

import bisect
import math
from typing import Any

from .models import Keyframe, ShowValidationError


ENERGY_LEVELS = {"low": 0, "medium": 1, "high": 2, "climax": 3}
MOVEMENTS = {"drift", "sweep", "bounce", "circle", "snap"}
PATTERNS = {"mirror", "unison", "fan", "cross", "alternate", "chase"}
MAX_PAN_SPEED_DEG_PER_SECOND = 360.0
MAX_TILT_SPEED_DEG_PER_SECOND = 240.0


def validate_creative_plan(plan: Any, duration: float) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise ShowValidationError("The creative plan must be a JSON object")
    raw_sections = plan.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        raise ShowValidationError("The creative plan must contain a non-empty sections array")

    sections: list[dict[str, Any]] = []
    problems: list[str] = []
    for index, raw in enumerate(raw_sections):
        label = f"sections[{index}]"
        if not isinstance(raw, dict):
            problems.append(f"{label} must be an object")
            continue
        try:
            start = float(raw["start"])
            end = float(raw["end"])
        except (KeyError, TypeError, ValueError):
            problems.append(f"{label} needs numeric start and end values")
            continue
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            problems.append(f"{label} has an invalid time range")
            continue
        if start > duration or end > duration + 1:
            problems.append(f"{label} is outside the {duration:.2f}-second song")

        energy = str(raw.get("energy", "medium")).lower()
        movement = str(raw.get("movement", "sweep")).lower()
        pattern = str(raw.get("pattern", "mirror")).lower()
        if energy not in ENERGY_LEVELS:
            problems.append(f"{label}.energy is invalid")
        if movement not in MOVEMENTS:
            problems.append(f"{label}.movement is invalid")
        if pattern not in PATTERNS:
            problems.append(f"{label}.pattern is invalid")

        palette_value = raw.get("palette")
        palette: list[list[int]] = []
        if not isinstance(palette_value, list) or not palette_value:
            problems.append(f"{label}.palette must contain at least one RGB color")
        else:
            for color_index, color in enumerate(palette_value[:6]):
                if (
                    not isinstance(color, list)
                    or len(color) != 3
                    or any(
                        isinstance(component, bool)
                        or not isinstance(component, (int, float))
                        or component < 0
                        or component > 255
                        for component in color
                    )
                ):
                    problems.append(f"{label}.palette[{color_index}] is not a valid RGB color")
                else:
                    palette.append([int(round(component)) for component in color])
        sections.append(
            {
                "name": str(raw.get("name", f"section-{index + 1}"))[:80],
                "motif": str(raw.get("motif", raw.get("name", f"motif-{index + 1}")))[:80],
                "start": max(0.0, start),
                "end": min(duration, end),
                "energy": energy,
                "movement": movement,
                "pattern": pattern,
                "palette": palette,
            }
        )

    sections.sort(key=lambda section: section["start"])
    if sections and sections[0]["start"] > 0.1:
        problems.append("the creative plan must begin at time 0")
    for previous, current in zip(sections, sections[1:]):
        if current["start"] > previous["end"] + 1.0:
            problems.append("creative plan sections leave an uncovered gap")
        if current["start"] < previous["start"]:
            problems.append("creative plan sections must be ordered")
    if sections and sections[-1]["end"] < duration - 1.0:
        problems.append("the creative plan does not reach the end of the song")

    if problems:
        raise ShowValidationError(problems)
    return {
        "title": str(plan.get("title", "AI light show"))[:120],
        "concept": str(plan.get("concept", ""))[:500],
        "sections": sections,
    }


def _nearest_timeline_row(timeline: list[dict[str, Any]], time_value: float) -> dict[str, Any]:
    if not timeline:
        return {"loudness": 0.5, "brightness": 0.5, "bass": 0.0}
    times = [float(row["time"]) for row in timeline]
    index = bisect.bisect_left(times, time_value)
    if index <= 0:
        return timeline[0]
    if index >= len(timeline):
        return timeline[-1]
    before = timeline[index - 1]
    after = timeline[index]
    return before if time_value - times[index - 1] <= times[index] - time_value else after


def _movement(
    movement: str,
    event_index: int,
    event_count: int,
    energy: int,
) -> tuple[float, float]:
    progress = event_index / max(1, event_count - 1)
    if movement == "drift":
        pan = 270 + math.sin(progress * math.tau) * (80 + energy * 20)
        tilt = 120 + math.cos(progress * math.tau * 0.7) * 35
    elif movement == "bounce":
        pan = 95 if event_index % 2 == 0 else 445
        tilt = 70 if event_index % 4 < 2 else 195
    elif movement == "circle":
        pan = 270 + math.sin(progress * math.tau * 2) * 220
        tilt = 135 + math.cos(progress * math.tau * 2) * 105
    elif movement == "snap":
        positions = [(20, 50), (520, 220), (80, 230), (460, 45)]
        pan, tilt = positions[event_index % len(positions)]
    else:
        pan = 30 if event_index % 2 == 0 else 510
        tilt = 65 + (event_index % 3) * 70
    return max(0, min(540, pan)), max(0, min(270, tilt))


def compile_creative_plan(
    plan: dict[str, Any],
    summary: dict[str, Any],
) -> list[dict[str, Any]]:
    """Expand musical sections into deterministic, dense keyframes."""
    duration = float(summary["duration"])
    validated = validate_creative_plan(plan, duration)
    beats = sorted(
        {
            round(float(value), 4)
            for value in summary.get("beats", [])
            if 0 <= float(value) <= duration
        }
    )
    onsets = sorted(
        {
            round(float(value), 4)
            for value in summary.get("onsets", [])
            if 0 <= float(value) <= duration
        }
    )
    drops = sorted(
        {
            round(float(value), 4)
            for value in summary.get("drops", [])
            if 0 <= float(value) <= duration
        }
    )
    timeline = summary.get("timeline", [])
    cues: dict[float, dict[str, Any]] = {}
    global_phase = 0

    for section_index, section in enumerate(validated["sections"]):
        start = section["start"]
        end = section["end"]
        energy = ENERGY_LEVELS[section["energy"]]
        section_beats = [beat for beat in beats if start <= beat < end]
        if section_beats:
            events = list(section_beats)
        else:
            spacing = 0.5
            count = max(1, int((end - start) / spacing))
            events = [start + offset * spacing for offset in range(count)]

        # Include strong onsets between beats for continuous responsive motion
        if energy >= 1:
            selected_onsets = [
                onset
                for onset in onsets
                if start <= onset < end
                and all(abs(onset - event) > 0.10 for event in events)
            ]
            if selected_onsets:
                events = sorted(set(events + selected_onsets))
        events = events[: max(12, int((end - start) * 6))]
        if not events or events[0] > start + 0.15:
            events.insert(0, start)

        palette = section["palette"]
        for local_index, event_time in enumerate(events):
            analysis = _nearest_timeline_row(timeline, event_time)
            loudness = max(0.0, min(1.0, float(analysis.get("loudness", 0.5))))
            bass = max(0.0, min(1.0, float(analysis.get("bass", 0.0))))
            base = [0.35, 0.55, 0.75, 0.88][energy]
            brightness = min(1.0, base + loudness * 0.25 + bass * 0.08)
            color = palette[(local_index + section_index) % len(palette)]
            pan, tilt = _movement(
                section["movement"],
                local_index,
                len(events),
                energy,
            )
            transition = "ease_in_out"
            cue_time = round(max(0.0, min(duration, event_time)), 4)
            cues[cue_time] = {
                "time": cue_time,
                "color": color,
                "brightness": round(brightness, 3),
                "pan": round(pan, 2),
                "tilt": round(tilt, 2),
                "transition": transition,
                "pattern": section["pattern"],
                "phase": global_phase,
                "speed": [180, 110, 35, 0][energy],
            }
            global_phase += 1

    # Drops always receive a dynamic rising build-up cue followed by a full-impact cue.
    for drop_index, drop in enumerate(drops):
        previous_beats = [beat for beat in beats if beat < drop]
        breath = previous_beats[-1] if previous_beats else max(0.0, drop - 0.35)
        impact_color = [[255, 20, 0], [255, 0, 180], [0, 120, 255]][drop_index % 3]
        # Active continuous rising build-up leading into the drop
        cues[round(breath, 4)] = {
            "time": round(breath, 4),
            "color": impact_color,
            "brightness": 0.5,
            "pan": 270 + (40 if drop_index % 2 == 0 else -40),
            "tilt": 180,
            "transition": "ease_in_out",
            "pattern": "fan",
            "speed": 0,
        }
        cues[round(drop, 4)] = {
            "time": round(drop, 4),
            "color": impact_color,
            "brightness": 1.0,
            "white": 100,
            "pan": 20 if drop_index % 2 == 0 else 520,
            "tilt": 220 if drop_index % 2 == 0 else 45,
            "transition": "ease_in_out",
            "pattern": "cross",
            "speed": 0,
        }

    if 0.0 not in cues:
        first_section = validated["sections"][0]
        cues[0.0] = {
            "time": 0.0,
            "color": first_section["palette"][0],
            "brightness": 0.0,
            "pan": 270,
            "tilt": 135,
            "transition": "fade",
            "pattern": first_section["pattern"],
            "speed": 180,
        }
    else:
        cues[0.0]["time"] = 0.0

    # Hold a deliberate final look through the full audio duration.
    last_cue = cues[max(cues)]
    cues[round(duration, 4)] = {
        **last_cue,
        "time": round(duration, 4),
        "brightness": min(float(last_cue["brightness"]), 0.35),
        "transition": "ease_out",
        "strobe": 0,
    }

    keyframes = [cues[time_value] for time_value in sorted(cues)]
    for previous, current in zip(keyframes, keyframes[1:]):
        elapsed = max(0.001, float(current["time"]) - float(previous["time"]))
        pan_limit = MAX_PAN_SPEED_DEG_PER_SECOND * elapsed
        tilt_limit = MAX_TILT_SPEED_DEG_PER_SECOND * elapsed
        current["pan"] = round(
            max(
                float(previous["pan"]) - pan_limit,
                min(float(previous["pan"]) + pan_limit, float(current["pan"])),
            ),
            2,
        )
        current["tilt"] = round(
            max(
                float(previous["tilt"]) - tilt_limit,
                min(float(previous["tilt"]) + tilt_limit, float(current["tilt"])),
            ),
            2,
        )
    # Reuse the production model as the final safety gate.
    validated_keyframes = [
        Keyframe.from_dict(keyframe, index).to_dict()
        for index, keyframe in enumerate(keyframes)
    ]
    return validated_keyframes
