"""Light Show Web UI — the full pipeline for the REAL lights.

Flow:  type a song  ->  YouTube Data API v3 search  ->  yt-dlp downloads the
audio into the Light_Show directory  ->  the selected provider designs keyframes  ->
"Start Show" plays the music and runs my_show.py on the real DMX hardware.

Run:   .venv/bin/python web_ui/server.py    ->    http://localhost:8010
"""

import html
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import requests
import uvicorn
from dotenv import load_dotenv
from fastapi import Body, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # the Light_Show directory — downloads + show files live here
PORT = 8010
AUDIO_EXTS = (".m4a", ".mp4", ".mp3", ".webm", ".opus")

sys.path.insert(0, str(ROOT))  # so we can import the core modules
from Lumos_Music import design_show, provider_credentials  # noqa: E402
from light_show.models import ShowValidationError, load_show  # noqa: E402
from light_show.library import ShowLibrary  # noqa: E402
from light_show.player import ShowPlayer  # noqa: E402
from light_show.sync import CalibrationStore, detect_audio_route  # noqa: E402

load_dotenv(ROOT / ".env")
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API")
HOST = os.environ.get("LIGHT_SHOW_HOST", "127.0.0.1")
ACCESS_TOKEN = os.environ.get("LIGHT_SHOW_TOKEN")
CALIBRATION_STORE = CalibrationStore(ROOT / ".light_show" / "audio_profiles.json")
SHOW_LIBRARY = ShowLibrary(ROOT / ".light_show" / "shows")
MAX_PROMPT_ADDITION_LENGTH = 4_000

# ------------------------------------------------------------------- state ---
_lock = threading.Lock()
state = {
    "phase": "idle",  # idle|searching|choosing|downloading|designing|ready|playing|done|error
    "video": None,    # {id, title, channel, thumbnail, url}
    "candidates": [],  # search results awaiting the user's pick
    "style_notes": None,  # user's director's notes for the creative model prompt
    "song_file": None,  # basename of the downloaded audio inside ROOT
    "error": None,
    "log": [],
    "job_id": 0,
    "armed_until": 0.0,
}
show_proc = None  # the running my_show.py subprocess (real lights)


def log(message):
    """Print to the server console AND stream to the web UI."""
    message = redact(message)
    print(f"[backend] {message}", flush=True)
    with _lock:
        state["log"].append(str(message))
        del state["log"][:-400]  # keep the last 400 lines


def redact(message):
    text = str(message)
    for name in ("YOUTUBE_API", "LIGHT_SHOW_TOKEN", "OPENAI_API_KEY", "GEMINI_API",
                 "GEMINI_API_KEY", "GOOGLE_API_KEY", "LM_STUDIO_API_KEY", "COMPATIBLE_API_KEY"):
        secret = os.getenv(name, "").strip()
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def set_phase(phase, error=None):
    if error:
        error = redact(error)
    with _lock:
        state["phase"] = phase
        state["error"] = error
    log(f"--- phase: {phase}" + (f" ({error})" if error else " ---"))


def claim_phase(phase):
    """Atomically reserve the one mutable pipeline slot."""
    with _lock:
        current = state["phase"]
        if current in (
            "searching", "downloading", "designing", "playing", "calibrating",
            "loading", "stopping"
        ):
            return None, current
        state["phase"] = phase
        state["error"] = None
        state["job_id"] += 1
        job_id = state["job_id"]
    log(f"--- phase: {phase} ---")
    return job_id, None


def consume_hardware_arm():
    """Consume a short-lived, one-use operator arm."""
    with _lock:
        armed = time.monotonic() <= float(state.get("armed_until", 0))
        state["armed_until"] = 0.0
    return armed


# ---------------------------------------------------------- pipeline steps ---
_ISO8601_DURATION = re.compile(
    r"P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")


def _parse_duration(iso):
    """Turn a YouTube ISO-8601 duration ('PT4M13S') into whole seconds."""
    if not iso:
        return None
    m = _ISO8601_DURATION.fullmatch(iso)
    if not m:
        return None
    days, hours, minutes, seconds = (int(x) if x else 0 for x in m.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def _format_duration(total):
    """Whole seconds -> 'm:ss' (or 'h:mm:ss' for long videos)."""
    if total is None:
        return "?:??"
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def youtube_search(query, max_results=6):
    """Search YouTube (Data API v3) and return a LIST of candidate videos, each
    with its duration, so the user can pick which one to turn into a show."""
    if not YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API missing from .env — add your YouTube Data API v3 key")

    log(f"Searching YouTube for: {query!r}")
    resp = requests.get(
        "https://www.googleapis.com/youtube/v3/search",
        params={
            "part": "snippet",
            "q": query,
            "type": "video",
            "maxResults": max_results,
            "key": YOUTUBE_API_KEY,
        },
        timeout=15,
    )
    resp.raise_for_status()
    items = resp.json().get("items", [])
    if not items:
        raise RuntimeError(f"No YouTube results for {query!r}")

    ids = [it["id"]["videoId"] for it in items if it.get("id", {}).get("videoId")]

    # Second call: durations live on videos.list (contentDetails), not search.
    durations = {}
    if ids:
        dresp = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "contentDetails",
                "id": ",".join(ids),
                "key": YOUTUBE_API_KEY,
            },
            timeout=15,
        )
        dresp.raise_for_status()
        for v in dresp.json().get("items", []):
            durations[v["id"]] = _parse_duration(
                v.get("contentDetails", {}).get("duration"))

    candidates = []
    for it in items:
        vid = it.get("id", {}).get("videoId")
        if not vid:
            continue
        sn = it["snippet"]
        secs = durations.get(vid)
        candidates.append({
            "id": vid,
            "title": html.unescape(sn["title"]),
            "channel": html.unescape(sn["channelTitle"]),
            "thumbnail": sn["thumbnails"]["high"]["url"],
            "url": f"https://www.youtube.com/watch?v={vid}",
            "duration_seconds": secs,
            "duration": _format_duration(secs),
        })

    log(f"Found {len(candidates)} videos — pick one to continue.")
    return candidates


def download_audio(video):
    """Step 3: yt-dlp rips the audio into the Light_Show directory."""
    yt_dlp = shutil.which("yt-dlp")
    if not yt_dlp:
        raise RuntimeError("yt-dlp not found on PATH")

    log(f"Downloading audio into {ROOT} ...")
    # m4a/mp4 audio: plays with afplay and loads in librosa — no ffmpeg needed.
    cmd = [
        yt_dlp,
        "--no-playlist",
        "-f", "bestaudio[ext=m4a]/best[ext=mp4]/best",
        "-o", "%(title)s [%(id)s].%(ext)s",
        "-P", str(ROOT),
        video["url"],
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in proc.stdout:
        line = line.strip()
        if line:
            log(f"[yt-dlp] {line}")
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp failed (exit code {proc.returncode})")

    # Find the downloaded file by its [video id] tag in the filename.
    matches = [
        p for p in ROOT.iterdir()
        if f"[{video['id']}]" in p.name and p.suffix.lower() in AUDIO_EXTS
    ]
    if not matches:
        raise RuntimeError("yt-dlp finished but no audio file was found in the Light_Show directory")
    newest = max(matches, key=lambda p: p.stat().st_mtime)
    log(f"Audio ready: {newest.name}")
    return newest.name


def _read_prompt_addition(payload):
    """Normalize a user addition without allowing an unbounded API prompt."""
    value = str(payload.get("prompt_addition", payload.get("notes", ""))).strip()
    if len(value) > MAX_PROMPT_ADDITION_LENGTH:
        raise ValueError(
            f"prompt addition must be {MAX_PROMPT_ADDITION_LENGTH} characters or fewer"
        )
    return value or None


def run_search(query, prompt_addition=None):
    """Step 1: search YouTube, then pause on 'choosing' for the user to pick."""
    try:
        candidates = youtube_search(query)
        with _lock:
            state["candidates"] = candidates
            state["video"] = None
            state["song_file"] = None
            state["style_notes"] = prompt_addition
        set_phase("choosing")
    except Exception as e:
        set_phase("error", error=str(e))


def run_after_pick(video, notes=None):
    """Steps 2-4 once the user has picked a video: download -> design -> ready."""
    try:
        with _lock:
            state["video"] = video
            state["candidates"] = []
            state["style_notes"] = notes

        song_file = download_audio(video)
        with _lock:
            state["song_file"] = song_file

        set_phase("designing")
        design_show(str(ROOT / song_file), log=log, extra_instructions=notes)

        set_phase("ready")
        log("Show designed! Press 'Start Show' to run it on the real lights.")
    except Exception as e:
        set_phase("error", error=str(e))


def run_design_only():
    """Re-run just the creative design step for the already-downloaded song."""
    try:
        with _lock:
            song_file = state["song_file"]
            notes = state["style_notes"]
        design_show(str(ROOT / song_file), log=log, extra_instructions=notes)
        set_phase("ready")
        log("Show designed! Press 'Start Show' to run it on the real lights.")
    except Exception as e:
        set_phase("error", error=str(e))


def existing_show_info():
    """Inspect ROOT/show_keyframes.json (if any) so the UI can offer to reuse it.

    Returns None when there is no usable pre-designed show, otherwise a dict with
    the song file name, whether that audio is actually present, and some counts.
    """
    path = ROOT / "show_keyframes.json"
    if not path.exists():
        return None
    try:
        show = load_show(path)
    except ShowValidationError:
        return None
    try:
        audio_path = show.audio_path(ROOT)
    except ShowValidationError:
        return None
    return {
        "song": show.song,
        "song_present": audio_path.is_file(),
        "duration": show.duration,
        "tempo": show.tempo,
        "keyframes": len(show.keyframes),
        "schema_version": show.schema_version,
        "quality_score": (
            show.extra_metadata.get("quality_report", {}).get("score")
            if isinstance(show.extra_metadata.get("quality_report"), dict)
            else None
        ),
    }


def _pump_show_output(proc):
    """Step 6: stream my_show.py's prints into the UI log while it plays."""
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            log(f"[show] {line}")
    proc.wait()
    log(f"Show process exited (code {proc.returncode})")
    with _lock:
        if proc is not show_proc:
            return
        was_playing = state["phase"] == "playing"
        was_calibrating = state["phase"] == "calibrating"
        was_stopping = state["phase"] == "stopping"
    if was_playing or was_calibrating or was_stopping:
        if was_stopping or (was_calibrating and proc.returncode == 0):
            set_phase("ready")
        else:
            set_phase("done" if proc.returncode == 0 else "error",
                      error=None if proc.returncode == 0 else f"show exited with code {proc.returncode}")


# --------------------------------------------------------------- endpoints ---
def _terminate_show_process():
    global show_proc
    process = show_proc
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        process.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except OSError:
            pass


@asynccontextmanager
async def lifespan(app):
    yield
    _terminate_show_process()


app = FastAPI(title="Light Show Control", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.middleware("http")
async def protect_network_controls(request: Request, call_next):
    network_enabled = HOST not in {"127.0.0.1", "localhost", "::1"}
    if network_enabled and request.url.path.startswith("/api/"):
        supplied = request.headers.get("X-Light-Show-Token") or request.query_params.get("token")
        if not ACCESS_TOKEN or supplied != ACCESS_TOKEN:
            return JSONResponse({"error": "valid LIGHT_SHOW_TOKEN required"}, status_code=401)
    return await call_next(request)


@app.get("/")
async def index():
    return FileResponse(HERE / "static" / "index.html")


@app.get("/api/status")
async def api_status():
    with _lock:
        snapshot = dict(state)
        snapshot["log"] = state["log"][-250:]
        snapshot["armed"] = time.monotonic() <= float(state.get("armed_until", 0))
        snapshot.pop("armed_until", None)
    try:
        provider, _ = provider_credentials()
        snapshot["designer"] = f"Configured for {provider}"
    except (RuntimeError, ValueError) as error:
        snapshot["designer"] = str(error)
    snapshot["existing_show"] = existing_show_info()
    snapshot["show_library"] = SHOW_LIBRARY.list()
    return snapshot


@app.post("/api/create")
async def api_create(payload: dict = Body(...)):
    """Step 1: search YouTube and present a list of videos to choose from."""
    query = str(payload.get("query", "")).strip()
    if not query:
        return JSONResponse({"error": "empty query"}, status_code=400)
    try:
        prompt_addition = _read_prompt_addition(payload)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    job_id, busy_phase = claim_phase("searching")
    if job_id is None:
        return JSONResponse({"error": f"busy ({busy_phase})"}, status_code=409)

    log(f"=== New show request: {query!r} ===")
    if prompt_addition:
        log(f"Added {len(prompt_addition)} characters to the lighting prompt")
    threading.Thread(
        target=run_search,
        args=(query, prompt_addition),
        daemon=True,
    ).start()
    return {"ok": True}


@app.post("/api/pick")
async def api_pick(payload: dict = Body(...)):
    """Step 2: the user picked one of the search results — download + design it.
    Optional 'prompt_addition' is appended to the model prompt."""
    video_id = str(payload.get("id", "")).strip()
    try:
        notes = _read_prompt_addition(payload)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    if not video_id:
        return JSONResponse({"error": "no video id"}, status_code=400)
    with _lock:
        candidates = list(state.get("candidates") or [])

    video = next((c for c in candidates if c["id"] == video_id), None)
    if not video:
        return JSONResponse(
            {"error": "that video is no longer available — search again"},
            status_code=400)
    try:
        provider_credentials()
    except (RuntimeError, ValueError) as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    job_id, busy_phase = claim_phase("downloading")
    if job_id is None:
        return JSONResponse({"error": f"busy ({busy_phase})"}, status_code=409)

    log(f"=== Picked: {video['title']} ({video['duration']}) ===")
    if notes:
        log(f"Using {len(notes)} characters of custom prompt instructions")
    threading.Thread(target=run_after_pick, args=(video, notes), daemon=True).start()
    return {"ok": True}


@app.post("/api/design")
async def api_design(payload: dict | None = Body(default=None)):
    """Retry the model design step without re-downloading."""
    payload = payload or {}
    try:
        prompt_addition = _read_prompt_addition(payload)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    with _lock:
        has_song = bool(state["song_file"])
        if "prompt_addition" in payload or "notes" in payload:
            state["style_notes"] = prompt_addition
    if not has_song:
        return JSONResponse({"error": "no downloaded song to design for"}, status_code=400)
    job_id, busy_phase = claim_phase("designing")
    if job_id is None:
        return JSONResponse({"error": f"busy ({busy_phase})"}, status_code=409)

    threading.Thread(target=run_design_only, daemon=True).start()
    return {"ok": True}


@app.post("/api/use_existing")
async def api_use_existing():
    """Skip search/download/design and reuse the show_keyframes.json already on
    disk (e.g. one designed in a previous run)."""
    job_id, busy_phase = claim_phase("loading")
    if job_id is None:
        return JSONResponse({"error": f"busy ({busy_phase})"}, status_code=409)

    info = existing_show_info()
    if not info:
        set_phase("error", "no valid show_keyframes.json found on disk")
        return JSONResponse(
            {"error": "no valid show_keyframes.json found on disk"}, status_code=400)
    if not info["song"]:
        set_phase("error", "show_keyframes.json has no metadata.song")
        return JSONResponse(
            {"error": "show_keyframes.json has no metadata.song — cannot play"},
            status_code=400)
    if not info["song_present"]:
        set_phase("error", f"audio file '{info['song']}' is missing")
        return JSONResponse(
            {"error": f"audio file '{info['song']}' referenced by the show is missing"},
            status_code=400)

    log(f"=== Using existing show: {info['song']} "
        f"({info['keyframes']} keyframes) ===")
    with _lock:
        state["video"] = None
        state["song_file"] = info["song"]
        state["error"] = None
    set_phase("ready")
    log("Loaded existing show! Press 'Start Show' to run it on the real lights.")
    return {"ok": True}


@app.post("/api/library/activate")
async def api_activate_library_show(payload: dict = Body(...)):
    show_id = str(payload.get("id", ""))
    job_id, busy_phase = claim_phase("loading")
    if job_id is None:
        return JSONResponse({"error": f"busy ({busy_phase})"}, status_code=409)
    try:
        show = SHOW_LIBRARY.activate(
            show_id,
            ROOT / "show_keyframes.json",
            audio_root=ROOT,
        )
    except Exception as error:
        set_phase("error", str(error))
        return JSONResponse({"error": str(error)}, status_code=400)
    with _lock:
        state["song_file"] = show.song
        state["video"] = None
    set_phase("ready")
    log(f"Activated library show: {show.title or show.song}")
    return {"ok": True}


@app.post("/api/start_show")
async def api_start_show():
    """Play the music and run the real DMX lights, perfectly synced."""
    global show_proc
    if not consume_hardware_arm():
        return JSONResponse(
            {"error": "real fixtures are not armed; confirm the hardware warning first"},
            status_code=409,
        )
    show_path = ROOT / "show_keyframes.json"
    try:
        ShowPlayer(ROOT, log=lambda message: None).preflight(show_path)
    except Exception as error:
        return JSONResponse({"error": f"preflight failed: {error}"}, status_code=400)

    with _lock:
        if show_proc is not None and show_proc.poll() is None:
            return JSONResponse({"error": "show already running"}, status_code=409)
        if state["phase"] in (
            "searching", "downloading", "designing", "calibrating", "loading", "stopping"
        ):
            return JSONResponse({"error": f"busy ({state['phase']})"}, status_code=409)

    log("=== Starting the show on the REAL lights ===")
    try:
        with _lock:
            state["phase"] = "playing"
            state["error"] = None
            show_proc = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "my_show.py")],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
    except Exception as error:
        set_phase("error", str(error))
        return JSONResponse({"error": f"could not start show: {error}"}, status_code=500)
    threading.Thread(target=_pump_show_output, args=(show_proc,), daemon=True).start()
    return {"ok": True}


@app.post("/api/stop_show")
async def api_stop_show():
    global show_proc
    if show_proc is None or show_proc.poll() is not None:
        return JSONResponse({"error": "no show is running"}, status_code=400)
    log("Stop requested — terminating the show (lights blackout + music off)...")
    set_phase("stopping")
    try:
        os.killpg(os.getpgid(show_proc.pid), signal.SIGTERM)
    except OSError as error:
        set_phase("error", str(error))
        return JSONResponse({"error": f"could not stop show: {error}"}, status_code=500)
    return {"ok": True}


@app.post("/api/arm")
async def api_arm(payload: dict = Body(...)):
    if payload.get("phrase") != "ARM REAL LIGHTS":
        return JSONResponse({"error": "hardware arm phrase was not confirmed"}, status_code=400)
    with _lock:
        if state["phase"] in (
            "searching", "downloading", "designing", "playing",
            "calibrating", "loading", "stopping",
        ):
            return JSONResponse({"error": f"busy ({state['phase']})"}, status_code=409)
        state["armed_until"] = time.monotonic() + 30
    log("Real fixtures armed for one operation (expires in 30 seconds)")
    return {"ok": True, "expires_in_seconds": 30}


@app.get("/api/audio_route")
async def api_audio_route():
    route = CALIBRATION_STORE.apply(detect_audio_route())
    return route.to_public_dict()


@app.post("/api/audio_calibration")
async def api_audio_calibration(payload: dict = Body(...)):
    route = detect_audio_route()
    try:
        measured_ms = payload.get("measured_latency_ms")
        trim_ms = payload.get("manual_trim_ms", 0)
        measured = float(measured_ms) / 1000 if measured_ms is not None else None
        saved = CALIBRATION_STORE.save(route, measured, float(trim_ms) / 1000)
    except (TypeError, ValueError) as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    log(
        f"Saved audio calibration for {saved.name}: "
        f"{saved.effective_latency_seconds * 1000:.0f} ms effective latency"
    )
    return saved.to_public_dict()


@app.post("/api/test_calibration")
async def api_test_calibration(payload: dict = Body(...)):
    """Run the explicit nine-second click/flash test on the real fixtures."""
    global show_proc
    if not consume_hardware_arm():
        return JSONResponse(
            {"error": "real fixtures are not armed; confirm the hardware warning first"},
            status_code=409,
        )
    try:
        latency_ms = float(payload.get("latency_ms"))
    except (TypeError, ValueError):
        return JSONResponse({"error": "latency_ms must be a number"}, status_code=400)
    if not 0 <= latency_ms <= 10_000:
        return JSONResponse(
            {"error": "latency_ms must be between 0 and 10000"},
            status_code=400,
        )
    job_id, busy_phase = claim_phase("calibrating")
    if job_id is None:
        return JSONResponse({"error": f"busy ({busy_phase})"}, status_code=409)
    log(
        "=== Starting real-light click/flash calibration test; "
        "the fixtures will flash eight times ==="
    )
    try:
        show_proc = subprocess.Popen(
            [
                sys.executable,
                "-u",
                str(ROOT / "calibrate_sync.py"),
                "--latency-ms",
                str(latency_ms),
            ],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
    except Exception as error:
        set_phase("error", str(error))
        return JSONResponse({"error": f"could not start calibration: {error}"}, status_code=500)
    threading.Thread(target=_pump_show_output, args=(show_proc,), daemon=True).start()
    return {"ok": True}


if __name__ == "__main__":
    print(f"[backend] Light Show Control UI  ->  http://{HOST}:{PORT}", flush=True)
    print(f"[backend] downloads + show files live in: {ROOT}", flush=True)
    if not YOUTUBE_API_KEY:
        print("[backend] WARNING: YOUTUBE_API missing from .env — search will fail!", flush=True)
    if HOST not in {"127.0.0.1", "localhost", "::1"} and not ACCESS_TOKEN:
        raise SystemExit("LIGHT_SHOW_TOKEN is required when LIGHT_SHOW_HOST permits network access")
    uvicorn.run(app, host=HOST, port=PORT)
