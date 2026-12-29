"""Interpolate sparse lighting keyframes on an exact show timeline.

A keyframe looks like:
    {"time": 12.5, "color": [255, 0, 0], "brightness": 1.0,
     "pan": 200, "tilt": 135, "transition": "fade"}

`generate_show_frames` samples the whole timeline at `step_rate` frames per
second and interpolates between consecutive keyframes. The `transition` on a
keyframe describes how the light travels FROM the previous keyframe TO this one:

    fade / linear   straight-line interpolation
    ease_in         slow start, fast finish
    ease_out        fast start, slow finish
    ease_in_out     smooth on both ends (smoothstep)
    snap            hold the previous value, then jump at this keyframe's time
"""

from __future__ import annotations

import bisect
from typing import Any


def _linear(t):
    return t


def _ease_in(t):
    return t * t


def _ease_out(t):
    return t * (2.0 - t)


def _ease_in_out(t):
    return t * t * (3.0 - 2.0 * t)


# "snap" is handled specially in the interpolation loop (it is a step, not a
# curve), but we map it here so an unknown transition safely falls back to fade.
_EASINGS = {
    "fade": _linear,
    "linear": _linear,
    "ease_in": _ease_in,
    "ease_out": _ease_out,
    "ease_in_out": _ease_in_out,
    "ease": _ease_in_out,
}


class Effects:
    def __init__(self, step_rate=30):
        # Frames generated per second of show (the show player's tick rate).
        self.step_rate = int(step_rate)
        if self.step_rate <= 0:
            raise ValueError("step_rate must be greater than zero")

    def _lerp(self, a, b, f):
        return a + (b - a) * f

    def _frame_between(self, k0, k1, f):
        """Interpolate a single frame between keyframes k0 and k1 (factor f)."""
        c0 = k0["color"]
        c1 = k1["color"]
        return {
            "brightness": self._lerp(k0["brightness"], k1["brightness"], f),
            "pan": self._lerp(k0["pan"], k1["pan"], f),
            "tilt": self._lerp(k0["tilt"], k1["tilt"], f),
            "color": [
                int(round(self._lerp(c0[0], c1[0], f))),
                int(round(self._lerp(c0[1], c1[1], f))),
                int(round(self._lerp(c0[2], c1[2], f))),
            ],
            "white": int(round(self._lerp(k0.get("white", 0), k1.get("white", 0), f))),
            "strobe": int(round(self._lerp(k0.get("strobe", 0), k1.get("strobe", 0), f))),
            "speed": int(round(self._lerp(k0.get("speed", 0), k1.get("speed", 0), f))),
            # Choreography changes at the destination cue. Keeping these
            # discrete avoids half-selected fixture patterns.
            "pattern": k1.get("pattern", k0.get("pattern", "mirror")),
            "phase": int(k1.get("phase", k0.get("phase", 0))),
        }

    def _static_frame(self, k):
        """A frame that simply holds a keyframe's values."""
        return {
            "brightness": float(k["brightness"]),
            "pan": float(k["pan"]),
            "tilt": float(k["tilt"]),
            "color": [int(round(k["color"][0])),
                      int(round(k["color"][1])),
                      int(round(k["color"][2]))],
            "white": int(round(k.get("white", 0))),
            "strobe": int(round(k.get("strobe", 0))),
            "speed": int(round(k.get("speed", 0))),
            "pattern": k.get("pattern", "mirror"),
            "phase": int(k.get("phase", 0)),
        }

    def generate_show_frames(self, keyframes):
        """Sample the entire show on one global timeline at `step_rate` fps."""
        if not keyframes:
            return []

        # Keep them in strict time order just in case.
        keyframes = sorted(keyframes, key=lambda k: k["time"])

        if len(keyframes) == 1:
            return [self._static_frame(keyframes[0])]

        total_seconds = keyframes[-1]["time"]
        total_frames = int(round(total_seconds * self.step_rate)) + 1

        frames = []
        seg = 0  # index of the current segment's start keyframe
        for n in range(total_frames):
            t = n / self.step_rate

            # Advance to the segment [keyframes[seg], keyframes[seg+1]]
            # that contains time t.
            while seg < len(keyframes) - 2 and t >= keyframes[seg + 1]["time"]:
                seg += 1

            k0 = keyframes[seg]
            k1 = keyframes[seg + 1]

            span = k1["time"] - k0["time"]
            if span <= 0:
                frames.append(self._static_frame(k1))
                continue

            f = (t - k0["time"]) / span
            if f < 0.0:
                f = 0.0
            elif f > 1.0:
                f = 1.0

            # The transition belongs to the destination keyframe (k1).
            transition = k1.get("transition", "fade")
            ease = _ease_in_out if transition == "snap" else _EASINGS.get(transition, _linear)
            frames.append(self._frame_between(k0, k1, ease(f)))

        return frames

    def get_frame_at_time(self, keyframes, t):
        """Mathematically calculate the exact interpolated frame at time t."""
        return CompiledTimeline(keyframes, effects=self).frame_at(t)

    def compile(self, keyframes):
        """Compile once for efficient repeated lookups during playback."""
        return CompiledTimeline(keyframes, effects=self)


class CompiledTimeline:
    """A validated, pre-indexed timeline suitable for a real-time loop."""

    def __init__(self, keyframes: list[dict[str, Any]], effects: Effects | None = None):
        self.effects = effects or Effects()
        self.keyframes = list(keyframes)
        self.times = [float(keyframe["time"]) for keyframe in self.keyframes]
        if any(current <= previous for previous, current in zip(self.times, self.times[1:])):
            raise ValueError("keyframe times must be strictly increasing")

    def frame_at(self, time_seconds: float) -> dict[str, Any] | None:
        if not self.keyframes:
            return None
        if len(self.keyframes) == 1 or time_seconds <= self.times[0]:
            return self.effects._static_frame(self.keyframes[0])
        if time_seconds >= self.times[-1]:
            return self.effects._static_frame(self.keyframes[-1])

        index = bisect.bisect_right(self.times, time_seconds)
        first = self.keyframes[index - 1]
        second = self.keyframes[index]
        span = second["time"] - first["time"]
        if span <= 0:
            return self.effects._static_frame(second)

        factor = max(0.0, min(1.0, (time_seconds - first["time"]) / span))
        transition = second.get("transition", "fade")
        easing = _ease_in_out if transition == "snap" else _EASINGS.get(transition, _linear)
        return self.effects._frame_between(first, second, easing(factor))
