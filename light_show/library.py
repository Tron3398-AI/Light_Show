"""Private local library for validated show versions."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .models import Show, ShowValidationError, load_show, save_show


def _slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return value[:48] or "show"


class ShowLibrary:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def archive(self, show: Show) -> str:
        payload = json.dumps(show.to_dict(), sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        name = f"{timestamp}-{_slug(show.title or Path(show.song).stem)}-{digest}.json"
        path = self.directory / name
        if not path.exists():
            save_show(show, path)
        return name

    def list(self) -> list[dict]:
        if not self.directory.exists():
            return []
        entries = []
        for path in sorted(self.directory.glob("*.json"), reverse=True):
            try:
                show = load_show(path)
            except ShowValidationError:
                continue
            entries.append(
                {
                    "id": path.name,
                    "title": show.title or Path(show.song).stem,
                    "song": show.song,
                    "duration": show.duration,
                    "keyframes": len(show.keyframes),
                    "generated_by": show.generated_by,
                    "quality_score": (
                        show.extra_metadata.get("quality_report", {}).get("score")
                        if isinstance(show.extra_metadata.get("quality_report"), dict)
                        else None
                    ),
                }
            )
        return entries

    def activate(
        self,
        show_id: str,
        destination: str | Path,
        audio_root: str | Path | None = None,
    ) -> Show:
        if Path(show_id).name != show_id or not show_id.endswith(".json"):
            raise ShowValidationError("invalid show-library identifier")
        source = self.directory / show_id
        show = load_show(source)
        if audio_root is not None and not show.audio_path(Path(audio_root)).is_file():
            raise ShowValidationError(f"audio file is missing: {show.song}")
        save_show(show, destination)
        return show
