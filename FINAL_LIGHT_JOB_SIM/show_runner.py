"""Run the shared playback engine against captured DMX fixtures."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import fake_pydmx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from my_show import run_show  # noqa: E402


class ShowRunner:
    def __init__(self, on_change):
        self._on_change = on_change
        self._thread = None
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self.state = "idle"
        self.error = None
        self.show_file = None

    def start(self, show_path=ROOT / "show_keyframes.json"):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._cancel = threading.Event()
            self.state = "running"
            self.error = None
            self.show_file = Path(show_path).name
            self._thread = threading.Thread(
                target=self._run,
                args=(Path(show_path),),
                daemon=True,
            )
            self._thread.start()
            return True

    def _run(self, show_path):
        fake_pydmx.prepare(self._cancel, self._on_change)
        try:
            run_show(
                show_path=show_path,
                controller_factory=fake_pydmx.OpenDMXController,
                custom_profile=fake_pydmx.Custom,
                log=lambda message: None,
                stop_event=self._cancel,
            )
            self.state = "stopped" if self._cancel.is_set() else "finished"
        except Exception as error:
            self.state = "error"
            self.error = f"{type(error).__name__}: {error}"
        finally:
            fake_pydmx.blackout()
            self._on_change()

    def stop(self):
        self._cancel.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=3)
        if self.state == "running":
            self.state = "stopped"
        fake_pydmx.blackout()
        self._on_change()
