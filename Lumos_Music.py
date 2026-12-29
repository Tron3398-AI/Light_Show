"""Analyze music and create a deterministic, validated lighting show.

The selected model designs a compact section/motif plan.
Local code expands that plan onto detected beats and onsets, which keeps timing deterministic
and prevents unsafe or malformed model output from reaching DMX hardware.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

import librosa
import numpy as np

from light_show.design import compile_creative_plan, validate_creative_plan
from light_show.library import ShowLibrary
from light_show.models import Show, save_show
from light_show.quality import evaluate_keyframes


class Lumos_Music:
    """Extract beat-level and quarter-second musical features."""

    def __init__(self):
        self.song: str | None = None
        self.y = None
        self.sr: int | None = None
        self.tempo: float | None = None
        self.beat_frames = None
        self.beat_times = None
        self.onset_times = None
        self.bass_data = None
        self.centroid_data = None
        self.chroma_data = None
        self.rms_data = None
        self.frame_length = 4096
        self.hop_size: int | None = None
        self.hop_seconds = 0.25

    def load_Music(self, path):
        """Compatibility name retained for existing callers."""
        audio_path = Path(path)
        if not audio_path.is_file():
            raise FileNotFoundError(f"audio file not found: {audio_path}")
        self.song = str(audio_path)
        self.y, self.sr = librosa.load(audio_path, sr=22_050, mono=True)
        if self.y.size == 0:
            raise ValueError("audio file contains no samples")

    def set_frame_size(self):
        if self.sr is None:
            raise RuntimeError("load_Music must be called before analysis")
        self.hop_size = max(1, int(round(self.sr * self.hop_seconds)))
        self.frame_length = min(4096, max(512, 2 ** int(np.log2(max(512, self.sr)))))

    def _require_audio(self):
        if self.y is None or self.sr is None:
            raise RuntimeError("load_Music must be called before analysis")
        if self.hop_size is None:
            self.set_frame_size()

    def tempo_and_beats(self):
        self._require_audio()
        tempo, beat_frames = librosa.beat.beat_track(y=self.y, sr=self.sr)
        tempo_values = np.asarray(tempo).reshape(-1)
        self.tempo = float(tempo_values[0]) if tempo_values.size else 120.0
        if not np.isfinite(self.tempo) or self.tempo <= 0:
            self.tempo = 120.0
        self.beat_frames = beat_frames
        self.beat_times = librosa.frames_to_time(beat_frames, sr=self.sr)

    def onsets(self):
        self._require_audio()
        onset_frames = librosa.onset.onset_detect(
            y=self.y,
            sr=self.sr,
            backtrack=True,
            units="frames",
        )
        self.onset_times = librosa.frames_to_time(onset_frames, sr=self.sr)

    @staticmethod
    def _normalize(values):
        values = np.nan_to_num(np.asarray(values, dtype=float), nan=0.0, posinf=0.0, neginf=0.0)
        peak = float(np.max(values)) if values.size else 0.0
        return values / peak if peak > 0 else np.zeros_like(values)

    def get_centroid(self):
        self._require_audio()
        centroid = librosa.feature.spectral_centroid(
            y=self.y,
            sr=self.sr,
            n_fft=self.frame_length,
            hop_length=self.hop_size,
        )
        self.centroid_data = self._normalize(centroid)

    def chroma(self):
        self._require_audio()
        if float(np.max(np.abs(self.y))) < 1e-10:
            frame_count = 1 + len(self.y) // self.hop_size
            self.chroma_data = np.zeros((12, frame_count), dtype=float)
            return
        self.chroma_data = np.nan_to_num(
            librosa.feature.chroma_stft(
                y=self.y,
                sr=self.sr,
                n_fft=self.frame_length,
                hop_length=self.hop_size,
            ),
            nan=0.0,
            posinf=0.0,
            neginf=0.0,
        )

    def loudness(self):
        self._require_audio()
        rms = librosa.feature.rms(
            y=self.y,
            frame_length=self.frame_length,
            hop_length=self.hop_size,
        )
        self.rms_data = self._normalize(rms)

    def get_bass(self):
        self._require_audio()
        spectrum = np.abs(
            librosa.stft(
                self.y,
                n_fft=self.frame_length,
                hop_length=self.hop_size,
            )
        )
        frequencies = librosa.fft_frequencies(sr=self.sr, n_fft=self.frame_length)
        bass = spectrum[frequencies <= 150.0, :].sum(axis=0)
        self.bass_data = self._normalize(bass)

    def analyze(self):
        self.set_frame_size()
        self.tempo_and_beats()
        self.onsets()
        self.get_centroid()
        self.chroma()
        self.loudness()
        self.get_bass()
        return self.get_song_summary()

    def find_drops(self, min_jump=0.35, min_level=0.5, min_gap_seconds=8):
        if self.bass_data is None:
            return []
        drops: list[float] = []
        last_time = -float(min_gap_seconds)
        for index in range(1, len(self.bass_data)):
            time_value = index * self.hop_seconds
            jump = float(self.bass_data[index]) - float(self.bass_data[index - 1])
            if (
                jump >= min_jump
                and float(self.bass_data[index]) >= min_level
                and time_value - last_time >= min_gap_seconds
            ):
                drops.append(time_value)
                last_time = time_value
        return drops

    def get_song_summary(self):
        required = [
            self.rms_data,
            self.centroid_data,
            self.chroma_data,
            self.bass_data,
            self.beat_times,
        ]
        if any(value is None for value in required):
            raise RuntimeError("all analysis steps must run before get_song_summary")

        column_count = min(
            self.rms_data.shape[1],
            self.centroid_data.shape[1],
            self.chroma_data.shape[1],
            len(self.bass_data),
        )
        duration = float(librosa.get_duration(y=self.y, sr=self.sr))
        timeline = []
        for index in range(column_count):
            time_value = index * self.hop_seconds
            if time_value > duration:
                break
            loudness = float(self.rms_data[0, index])
            chroma_column = self.chroma_data[:, index]
            note = int(np.argmax(chroma_column)) if loudness >= 0.02 and np.max(chroma_column) > 0 else None
            timeline.append(
                {
                    "time": round(time_value, 3),
                    "loudness": round(loudness, 3),
                    "brightness": round(float(self.centroid_data[0, index]), 3),
                    "bass": round(float(self.bass_data[index]), 3),
                    "note": note,
                }
            )

        return {
            "duration": round(duration, 3),
            "tempo": float(self.tempo),
            "beats": [
                round(float(beat), 3)
                for beat in self.beat_times
                if 0 <= float(beat) <= duration
            ],
            "onsets": [
                round(float(onset), 3)
                for onset in (self.onset_times if self.onset_times is not None else [])
                if 0 <= float(onset) <= duration
            ],
            "drops": [round(drop, 3) for drop in self.find_drops() if drop <= duration],
            "timeline": timeline,
        }

    def generate_prompt(self, extra_instructions=None):
        """Ask for creative intent, not hundreds of untrusted low-level cues."""
        summary = self.get_song_summary()
        prompt = f"""You are a professional concert lighting director.

Design a creative plan for TWO RGBW moving-head lights using the analysis below.

The local show engine—not you—will expand the plan into safe beat-aligned DMX
cues. Identify the complete song structure and give every repeating musical
section a recognizable repeated motif. Later repeats may escalate while
retaining the same motif name and palette identity.

Return ONLY one JSON object:
{{
  "title": "short show title",
  "concept": "one-sentence visual story",
  "sections": [
    {{
      "name": "intro, verse 1, chorus 1, bridge, etc.",
      "motif": "shared motif name for repeated sections",
      "start": 0.0,
      "end": 12.5,
      "energy": "low | medium | high | climax",
      "palette": [[0, 40, 255], [120, 0, 255]],
      "movement": "drift | sweep | bounce | circle | snap",
      "pattern": "mirror | unison | fan | cross | alternate | chase"
    }}
  ]
}}

Rules:
- Sections must start at 0.0, remain chronological, cover the entire
  {summary['duration']:.3f}-second song, and never extend beyond it.
- ZERO STATIC PAUSES: The lights must be in continuous, active motion throughout the entire show. There must NEVER be any part where the fixtures freeze or stop moving.
- Use the same motif and recognizably related palette for repeated choruses,
  verses, hooks, or riffs.
- Low energy means graceful, continuous flowing motion; high/climax means fast, wide energetic motion.
- Before drops and song transitions: maintain active build-up motion leading seamlessly right into the impact. Never stop or freeze before a drop.
- Reserve white and hard impacts for genuine climaxes.
- Choose movement and two-light patterns that express the song, not randomness.
"""
        if extra_instructions:
            prompt += f"""
USER PROMPT ADDITION (highest creative priority, but never override safety):
{extra_instructions}
"""
        prompt += "\nMUSICAL ANALYSIS:\n" + json.dumps(summary, separators=(",", ":"), allow_nan=False)
        return prompt


def _parse_json_response(raw_response: str) -> Any:
    if not isinstance(raw_response, str) or not raw_response.strip():
        raise ValueError("Model returned an empty response")
    text = raw_response.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        if text.endswith("```"):
            text = text[:-3].rstrip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        first_brace = text.find("{")
        last_brace = text.rfind("}")
        if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
            try:
                return json.loads(text[first_brace : last_brace + 1])
            except json.JSONDecodeError:
                pass
        raise ValueError(
            f"Model response is not complete JSON at line {error.lineno}, column {error.colno}"
        ) from error


def _parse_keyframes(raw_response, log=print):
    """Backward-compatible name; parsing is intentionally strict now."""
    return _parse_json_response(raw_response)


def _request_openai_creative_plan(
    client,
    model: str,
    prompt: str,
    reasoning_effort: str | None = "high",
) -> str:
    """Ask OpenAI for the compact JSON plan and return only its text output."""
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a professional concert lighting designer. "
                    "You must output ONLY valid, strictly compliant JSON matching the requested structure. "
                    "Do not include markdown code fences or any conversational text outside the JSON."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "response_format": {"type": "json_object"},
    }
    if reasoning_effort and not (model.startswith("gpt-3") or model.startswith("gpt-4o")):
        kwargs["reasoning_effort"] = reasoning_effort

    response = client.chat.completions.create(**kwargs)
    choice = response.choices[0]
    output_text = getattr(choice.message, "content", None)
    if not isinstance(output_text, str) or not output_text.strip():
        raise ValueError(f"OpenAI model {model} returned no output")
    return output_text


def _request_lm_studio_creative_plan(client, model: str, prompt: str, temperature: float = 0.2) -> str:
    """Ask LM Studio (or local OpenAI-compatible endpoint) for the compact JSON plan."""
    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a professional concert lighting designer. "
                    "You must output ONLY valid, strictly compliant JSON matching the requested structure. "
                    "Do not include markdown code fences, thought traces, or any extra text outside the JSON."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        temperature=temperature,
    )
    choice = response.choices[0]
    output_text = getattr(choice.message, "content", None)
    if not isinstance(output_text, str) or not output_text.strip():
        raise ValueError(f"Local model {model} returned no output")
    return output_text


def _request_gemini_creative_plan(client, model: str, prompt: str, thinking_level: str) -> str:
    """Ask Gemini for the compact JSON plan and return only its text output."""
    from google.genai import types

    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            thinking_config=types.ThinkingConfig(thinking_level=thinking_level),
        ),
    )
    output_text = getattr(response, "text", None)
    if not isinstance(output_text, str) or not output_text.strip():
        raise ValueError("Gemini returned no JSON output")
    return output_text


def provider_credentials() -> tuple[str, str]:
    provider = os.getenv("LLM_PROVIDER", "openai").strip().lower()
    if provider in {"lm", "local"}:
        provider = "lm_studio"
    keys = {
        "openai": ("OPENAI_API_KEY",),
        "gemini": ("GEMINI_API_KEY", "GEMINI_API", "GOOGLE_API_KEY"),
        "lm_studio": ("LM_STUDIO_API_KEY",),
        "compatible": ("COMPATIBLE_API_KEY",),
    }
    if provider not in keys:
        raise ValueError("Set LLM_PROVIDER to openai, gemini, lm_studio or compatible.")
    for name in keys[provider]:
        value = os.getenv(name, "").strip()
        if value:
            return provider, value
    raise RuntimeError(f"Set {keys[provider][0]} in your local .env before designing a show.")


def request_plan(provider: str, api_key: str, prompt: str) -> tuple[str, str]:
    if provider == "gemini":
        from google import genai

        model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
        with genai.Client(api_key=api_key) as client:
            result = _request_gemini_creative_plan(
                client, model, prompt, os.getenv("GEMINI_THINKING_LEVEL", "HIGH")
            )
    else:
        from openai import OpenAI

        if provider == "openai":
            model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
            with OpenAI(api_key=api_key, base_url="https://api.openai.com/v1") as client:
                result = _request_openai_creative_plan(
                    client, model, prompt, os.getenv("OPENAI_REASONING_EFFORT")
                )
        else:
            from urllib.parse import urlsplit

            if provider == "lm_studio":
                url = os.getenv("LM_STUDIO_URL", "http://127.0.0.1:1234/v1")
                model = os.getenv("LM_STUDIO_MODEL", "google/gemma-4-e4b")
            else:
                url = os.getenv("COMPATIBLE_BASE_URL", "").strip()
                model = os.getenv("COMPATIBLE_MODEL", "").strip()
            endpoint = urlsplit(url)
            local = endpoint.hostname in {"localhost", "127.0.0.1", "::1"}
            if not model or not endpoint.hostname or not (
                endpoint.scheme == "https" or (local and endpoint.scheme == "http")
            ):
                raise ValueError("Choose a model and an HTTPS or loopback API endpoint.")
            with OpenAI(base_url=url, api_key=api_key) as client:
                result = _request_lm_studio_creative_plan(client, model, prompt)
    return result, f"{provider}:{model}"


def design_show(
    song_path,
    output_path=None,
    log: Callable[[str], None] = print,
    extra_instructions=None,
):
    from dotenv import load_dotenv

    script_dir = Path(__file__).resolve().parent
    output_path = Path(output_path) if output_path else script_dir / "show_keyframes.json"
    load_dotenv(script_dir / ".env")

    provider, api_key = provider_credentials()
    analyzer = Lumos_Music()
    log(f"Loading and analyzing audio: {Path(song_path).name}")
    analyzer.load_Music(song_path)
    summary = analyzer.analyze()
    prompt = analyzer.generate_prompt(extra_instructions=extra_instructions)
    log(
        f"Song: {summary['duration']}s @ {summary['tempo']:.1f} BPM | "
        f"{len(summary['beats'])} beats | {len(summary['onsets'])} onsets | "
        f"{len(summary['drops'])} drops"
    )

    work_dir = script_dir / ".light_show"
    work_dir.mkdir(exist_ok=True)
    if os.environ.get("LIGHT_SHOW_SAVE_PROMPT") == "1":
        (work_dir / "last_prompt.txt").write_text(prompt, encoding="utf-8")

    try:
        raw_response, generator_tag = request_plan(provider, api_key, prompt)
    except Exception as error:
        # SDK exceptions may include key fragments, URLs or the request body.
        raise RuntimeError(
            f"{provider} failed ({type(error).__name__}). Check the key, model, "
            "endpoint and quota, then try again."
        ) from None
    log(f"Received a plan from {generator_tag}.")

    try:
        plan = _parse_json_response(raw_response)
        validate_creative_plan(plan, summary["duration"])
        keyframes = compile_creative_plan(plan, summary)
        quality_report = evaluate_keyframes(keyframes, summary["duration"])
        show = Show.from_dict(
            {
                "schema_version": 2,
                "metadata": {
                    "song": Path(song_path).name,
                    "duration": summary["duration"],
                    "tempo": summary["tempo"],
                    "title": plan.get("title"),
                    "generated_by": generator_tag,
                    "fixture_profile": "mfl_13ch",
                    "concept": plan.get("concept", ""),
                    "creative_plan": plan,
                    "quality_report": quality_report,
                },
                "keyframes": keyframes,
            }
        )
    except Exception:
        (work_dir / "raw_model_response.txt").write_text(
            raw_response or "",
            encoding="utf-8",
        )
        raise

    save_show(show, output_path)
    library_name = ShowLibrary(work_dir / "shows").archive(show)
    log(
        f"{len(show.keyframes)} validated keyframes saved atomically to {output_path.name}; "
        f"quality score {quality_report['score']}/100"
    )
    log(f"Archived show version: {library_name}")
    for warning in quality_report["warnings"]:
        log(f"Quality warning: {warning}")
    return show.to_dict()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: .venv/bin/python Lumos_Music.py path/to/song", file=sys.stderr)
        raise SystemExit(2)
    try:
        design_show(sys.argv[1])
    except Exception as error:
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(1)
