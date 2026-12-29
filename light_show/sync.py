"""Audio-route discovery and persistent latency calibration.

Audio players report the media position before Bluetooth and AirPlay buffers
necessarily become audible. This module turns the selected output device into a
stable route profile with reported and measured latency components.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import struct
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


def _fourcc(text: str) -> int:
    return struct.unpack(">I", text.encode("ascii"))[0]


@dataclass(frozen=True)
class AudioRoute:
    device_id: str
    name: str
    kind: str
    reported_latency_seconds: float = 0.0
    measured_latency_seconds: float | None = None
    manual_trim_seconds: float = 0.0

    @property
    def effective_latency_seconds(self) -> float:
        base = (
            self.measured_latency_seconds
            if self.measured_latency_seconds is not None
            else self.reported_latency_seconds
        )
        return max(0.0, base + self.manual_trim_seconds)

    @property
    def calibrated(self) -> bool:
        return self.measured_latency_seconds is not None

    def to_public_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["effective_latency_seconds"] = self.effective_latency_seconds
        value["calibrated"] = self.calibrated
        return value


class CalibrationStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "routes": {}}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "routes": {}}
        if not isinstance(value, dict) or not isinstance(value.get("routes"), dict):
            return {"version": 1, "routes": {}}
        return value

    def apply(self, route: AudioRoute) -> AudioRoute:
        stored = self._load()["routes"].get(route.device_id)
        if stored is None:
            return route
        measured = stored.get("measured_latency_seconds", route.measured_latency_seconds)
        trim = stored.get("manual_trim_seconds", route.manual_trim_seconds)
        return AudioRoute(
            device_id=route.device_id,
            name=route.name,
            kind=route.kind,
            reported_latency_seconds=route.reported_latency_seconds,
            measured_latency_seconds=float(measured) if measured is not None else None,
            manual_trim_seconds=float(trim),
        )

    def save(
        self,
        route: AudioRoute,
        measured_latency_seconds: float | None,
        manual_trim_seconds: float = 0.0,
    ) -> AudioRoute:
        if measured_latency_seconds is not None and not 0 <= measured_latency_seconds <= 10:
            raise ValueError("measured audio latency must be between 0 and 10 seconds")
        if not -2 <= manual_trim_seconds <= 2:
            raise ValueError("manual trim must be between -2 and 2 seconds")

        data = self._load()
        data["routes"][route.device_id] = {
            "name": route.name,
            "kind": route.kind,
            "measured_latency_seconds": measured_latency_seconds,
            "manual_trim_seconds": manual_trim_seconds,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".audio_profiles.", suffix=".tmp", dir=self.path.parent
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(data, output, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_name, self.path)
        except BaseException:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise
        return self.apply(route)


class _AudioObjectPropertyAddress(ctypes.Structure):
    _fields_ = [
        ("selector", ctypes.c_uint32),
        ("scope", ctypes.c_uint32),
        ("element", ctypes.c_uint32),
    ]


def _coreaudio_value(
    library: Any,
    object_id: int,
    selector: str,
    value_type: Any,
    scope: str = "glob",
) -> Any:
    address = _AudioObjectPropertyAddress(_fourcc(selector), _fourcc(scope), 0)
    value = value_type()
    size = ctypes.c_uint32(ctypes.sizeof(value))
    status = library.AudioObjectGetPropertyData(
        ctypes.c_uint32(object_id),
        ctypes.byref(address),
        ctypes.c_uint32(0),
        None,
        ctypes.byref(size),
        ctypes.byref(value),
    )
    if status != 0:
        raise OSError(f"Core Audio property {selector!r} failed with status {status}")
    return value.value


def _coreaudio_string(library: Any, object_id: int, selector: str) -> str:
    # Core Foundation strings can be bridged through PyObjC when available.
    address = _AudioObjectPropertyAddress(_fourcc(selector), _fourcc("glob"), 0)
    pointer = ctypes.c_void_p()
    size = ctypes.c_uint32(ctypes.sizeof(pointer))
    status = library.AudioObjectGetPropertyData(
        ctypes.c_uint32(object_id),
        ctypes.byref(address),
        ctypes.c_uint32(0),
        None,
        ctypes.byref(size),
        ctypes.byref(pointer),
    )
    if status != 0 or not pointer.value:
        raise OSError(f"Core Audio string property {selector!r} failed")
    core_foundation = ctypes.cdll.LoadLibrary(
        "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
    )
    core_foundation.CFStringGetLength.argtypes = [ctypes.c_void_p]
    core_foundation.CFStringGetLength.restype = ctypes.c_long
    core_foundation.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
    core_foundation.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
    core_foundation.CFStringGetCString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_long,
        ctypes.c_uint32,
    ]
    core_foundation.CFStringGetCString.restype = ctypes.c_bool
    utf8 = 0x08000100
    length = core_foundation.CFStringGetLength(pointer)
    capacity = core_foundation.CFStringGetMaximumSizeForEncoding(length, utf8) + 1
    buffer = ctypes.create_string_buffer(capacity)
    if not core_foundation.CFStringGetCString(pointer, buffer, capacity, utf8):
        raise OSError("could not convert Core Audio device name")
    return buffer.value.decode("utf-8")


def _kind_from_transport(value: int) -> str:
    try:
        transport = struct.pack(">I", value).decode("ascii").strip().lower()
    except (UnicodeDecodeError, struct.error):
        return "unknown"
    if transport in {"blue", "blth"}:
        return "bluetooth"
    if transport in {"airp", "airplay"}:
        return "airplay"
    if transport in {"usb", "usb "}:
        return "usb"
    if transport in {"hdmi", "dprt"}:
        return "display"
    if transport in {"bltn", "built"}:
        return "built_in"
    return transport or "unknown"


def detect_audio_route() -> AudioRoute:
    """Return the current macOS default output route, with a safe fallback."""
    forced_name = os.environ.get("LIGHT_SHOW_AUDIO_DEVICE")
    forced_kind = os.environ.get("LIGHT_SHOW_AUDIO_KIND")
    forced_latency = os.environ.get("LIGHT_SHOW_AUDIO_LATENCY")
    if forced_name:
        return AudioRoute(
            device_id=f"manual:{forced_name}",
            name=forced_name,
            kind=forced_kind or "manual",
            reported_latency_seconds=float(forced_latency or 0),
            measured_latency_seconds=(
                float(forced_latency) if forced_latency is not None else None
            ),
        )

    if platform.system() != "Darwin":
        return AudioRoute("system-default", "System default", "unknown", 0.0)

    try:
        library = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreAudio.framework/CoreAudio"
        )
        device_id = int(_coreaudio_value(library, 1, "dOut", ctypes.c_uint32))
        name = _coreaudio_string(library, device_id, "lnam")
        try:
            uid = _coreaudio_string(library, device_id, "uid ")
        except OSError:
            uid = str(device_id)
        transport = int(_coreaudio_value(library, device_id, "tran", ctypes.c_uint32))
        latency_frames = int(
            _coreaudio_value(library, device_id, "ltnc", ctypes.c_uint32, scope="outp")
        )
        safety_frames = int(
            _coreaudio_value(library, device_id, "saft", ctypes.c_uint32, scope="outp")
        )
        buffer_frames = int(_coreaudio_value(library, device_id, "fsiz", ctypes.c_uint32))
        sample_rate = float(_coreaudio_value(library, device_id, "nsrt", ctypes.c_double))
        latency = (
            (latency_frames + safety_frames + buffer_frames) / sample_rate
            if sample_rate > 0
            else 0.0
        )
        return AudioRoute(uid, name, _kind_from_transport(transport), latency)
    except Exception:
        # Playback still works; the UI marks this route uncalibrated and lets
        # the operator store a measured value.
        return AudioRoute("system-default", "System default", "unknown", 0.0)
