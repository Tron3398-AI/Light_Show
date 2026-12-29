"""FINAL LIGHT JOB SIM server (port 8003).

Runs the user's real my_show.py without hardware and streams DMX state to the
browser over WebSocket for 3D visualization. Floor-standing fixture variant.

Run:  cd FINAL_LIGHT_JOB_SIM && python server.py   ->  http://localhost:8003
"""

import asyncio
import json
import mimetypes
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import fake_pydmx
from show_runner import ShowRunner

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORT = 8003
BROADCAST_INTERVAL = 1 / 30

_dirty = threading.Event()
runner = ShowRunner(on_change=_dirty.set)
clients = set()


def load_config():
    config = json.loads(
        (ROOT / "config" / "fixtures" / "mfl_13ch.json").read_text()
    )
    song = None
    keyframes = ROOT / "show_keyframes.json"
    if keyframes.exists():
        try:
            song = json.loads(keyframes.read_text()).get("metadata", {}).get("song")
        except (json.JSONDecodeError, OSError):
            song = None
    config["song"] = song
    return config


def list_shows():
    """Return only the explicitly supported show document."""
    path = ROOT / "show_keyframes.json"
    return [path.name] if path.is_file() else []


def state_message():
    return json.dumps(
        {
            "type": "update",
            "state": runner.state,
            "error": runner.error,
            "show": runner.show_file,
            "fixtures": fake_pydmx.snapshot(),
        }
    )


async def broadcaster():
    while True:
        await asyncio.sleep(BROADCAST_INTERVAL)
        if not clients or not _dirty.is_set():
            continue
        _dirty.clear()
        message = state_message()
        for ws in list(clients):
            try:
                await ws.send_text(message)
            except Exception:
                clients.discard(ws)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(broadcaster())
    yield
    task.cancel()


app = FastAPI(title="FINAL LIGHT JOB SIM", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/")
async def index():
    return FileResponse(HERE / "static" / "index.html")


@app.get("/api/config")
async def api_config():
    return JSONResponse(load_config())


@app.get("/api/shows")
async def api_shows():
    return {"shows": list_shows()}


@app.post("/api/play")
async def api_play(payload: dict = Body(default={})):
    name = Path(str(payload.get("file", "show_keyframes.json"))).name
    if name not in list_shows():
        return JSONResponse({"error": f"{name} is not a runnable show"}, status_code=400)
    started = runner.start(ROOT / name)
    _dirty.set()
    if not started:
        return JSONResponse({"error": "a show is already running"}, status_code=409)
    return {"started": True, "state": runner.state, "show": runner.show_file}


@app.post("/api/stop")
async def api_stop():
    await asyncio.to_thread(runner.stop)
    return {"state": runner.state}


@app.get("/audio")
async def audio():
    song = load_config().get("song")
    if not song:
        return JSONResponse({"error": "no song in show_keyframes.json"}, status_code=404)
    path = (ROOT / Path(song).name).resolve()
    if path.parent != ROOT or path.suffix.lower() not in {
        ".m4a", ".mp4", ".mp3", ".webm", ".opus", ".wav", ".flac", ".ogg", ".aac", ".aiff"
    }:
        return JSONResponse({"error": "unsupported audio file"}, status_code=400)
    if not path.is_file():
        return JSONResponse({"error": f"{path.name} not found"}, status_code=404)
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type)


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await websocket.accept()
    clients.add(websocket)
    try:
        await websocket.send_text(state_message())
        while True:
            await websocket.receive_text()  # client pings; content ignored
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(websocket)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT)
