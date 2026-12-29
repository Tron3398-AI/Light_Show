"""Run a validated light show on the real DMX fixtures.

All imports are side-effect free. Hardware is opened only after the show,
audio, fixture patch, and audio route have passed preflight validation.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

from light_show.player import ShowPlayer


ROOT = Path(__file__).resolve().parent
DEFAULT_SHOW = ROOT / "show_keyframes.json"


def run_show(
    show_path: str | Path = DEFAULT_SHOW,
    controller_factory: Callable[[], Any] | None = None,
    custom_profile: Any | None = None,
    audio_backend: Any | None = None,
    log: Callable[[str], None] = print,
    stop_event: threading.Event | None = None,
) -> None:
    """Run one show. Dependency injection keeps simulator/tests away from USB."""
    load_dotenv(ROOT / ".env")
    player = ShowPlayer(
        project_root=ROOT,
        controller_factory=controller_factory,
        custom_profile=custom_profile,
        audio_backend=audio_backend,
        log=log,
        stop_event=stop_event,
    )

    previous_handlers: dict[int, Any] = {}

    def stop_handler(signum, frame):
        log("Stop signal received; blacking out...")
        player.request_stop()

    if threading.current_thread() is threading.main_thread():
        for signal_number in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signal_number] = signal.getsignal(signal_number)
            signal.signal(signal_number, stop_handler)

    try:
        player.play(show_path)
    finally:
        if threading.current_thread() is threading.main_thread():
            for signal_number, previous in previous_handlers.items():
                signal.signal(signal_number, previous)


def main() -> int:
    show_path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_SHOW
    try:
        run_show(show_path)
        return 0
    except Exception as error:
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
