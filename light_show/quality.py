"""Objective quality checks for generated and hand-authored shows."""

from __future__ import annotations

from typing import Any, Iterable


def evaluate_keyframes(
    keyframes: Iterable[Any],
    duration: float,
    max_pan_speed: float = 360.0,
    max_tilt_speed: float = 240.0,
) -> dict[str, Any]:
    frames = [
        frame.to_dict() if hasattr(frame, "to_dict") else dict(frame)
        for frame in keyframes
    ]
    warnings: list[str] = []
    if not frames:
        return {
            "score": 0,
            "cue_count": 0,
            "cues_per_minute": 0,
            "color_count": 0,
            "longest_dark_gap_seconds": duration,
            "unreachable_movements": 0,
            "warnings": ["show contains no keyframes"],
        }

    cues_per_minute = len(frames) / max(duration / 60, 1 / 60)
    colors = {tuple(frame.get("color", [0, 0, 0])) for frame in frames}
    dark_start = None
    longest_dark_gap = 0.0
    for frame in frames:
        is_dark = float(frame.get("brightness", 0)) <= 0.03
        if is_dark and dark_start is None:
            dark_start = float(frame["time"])
        elif not is_dark and dark_start is not None:
            longest_dark_gap = max(longest_dark_gap, float(frame["time"]) - dark_start)
            dark_start = None
    if dark_start is not None:
        longest_dark_gap = max(longest_dark_gap, duration - dark_start)

    unreachable = 0
    for previous, current in zip(frames, frames[1:]):
        elapsed = float(current["time"]) - float(previous["time"])
        if elapsed <= 0:
            unreachable += 1
            continue
        pan_speed = abs(float(current["pan"]) - float(previous["pan"])) / elapsed
        tilt_speed = abs(float(current["tilt"]) - float(previous["tilt"])) / elapsed
        if pan_speed > max_pan_speed + 0.1 or tilt_speed > max_tilt_speed + 0.1:
            unreachable += 1

    if cues_per_minute < 25:
        warnings.append("cue density is low for a music-synchronized show")
    if longest_dark_gap > 8:
        warnings.append("show has an unexplained dark gap longer than eight seconds")
    if len(colors) < 3:
        warnings.append("show uses fewer than three distinct colors")
    if unreachable:
        warnings.append(f"{unreachable} movement cues exceed the fixture speed model")
    if float(frames[-1]["time"]) < duration - 0.5:
        warnings.append("final cue does not cover the complete song")

    score = 100
    score -= min(25, len(warnings) * 8)
    score -= min(25, unreachable * 2)
    if cues_per_minute < 25:
        score -= 15
    return {
        "score": max(0, score),
        "cue_count": len(frames),
        "cues_per_minute": round(cues_per_minute, 1),
        "color_count": len(colors),
        "longest_dark_gap_seconds": round(longest_dark_gap, 3),
        "unreachable_movements": unreachable,
        "warnings": warnings,
    }
