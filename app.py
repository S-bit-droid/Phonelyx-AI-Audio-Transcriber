"""Interview workspace. Local launcher and authenticated Render entry point."""
import copy
import importlib.util
import json
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from transcriber.audio import EXTENSIONS, MAX_BYTES, prepare
from transcriber.exporter import export
from transcriber.jobs import Jobs
from transcriber.storage import Conflict, Store, atomic_json, import_document

ROOT = Path(__file__).resolve().parent


class Segment(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)
    id: str
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    speaker: Literal["A", "B", "Unknown"]
    text: str = Field(max_length=30000)
    unclear: bool = False
    overlap: bool = False


class Draft(BaseModel):
    revision: int
    title: str = Field(max_length=160)
    notes: str = Field(max_length=10000)
    roles: dict[Literal["A", "B"], str] = Field(max_length=2)
    segments: list[Segment] = Field(max_length=10000)


class Submission(BaseModel):
    confirmed: bool = False
    action: Literal["new", "resume", "retry"] = "new"


class Revision(BaseModel):
    revision: int


def api_key():
    # An explicitly blank environment value disables the file-based key too.
    if "SARVAM_API_KEY" in os.environ:
        return os.environ["SARVAM_API_KEY"].strip()
    path = ROOT / "local_config.py"
    if not path.exists():
        return ""
    spec = importlib.util.spec_from_file_location("interview_local_config", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        raise RuntimeError("Could not read local_config.py. Check its Python syntax; keep the key inside quotes.") from None
    return str(getattr(module, "SARVAM_API_KEY", "")).strip()


async def save_upload(upload, target, limit):
    count = 0
    with target.open("wb") as stream:
        while block := await upload.read(1024 * 1024):
            count += len(block)
            if count > limit:
                raise ValueError("File is too large. Audio limit: 100 MB; transcript JSON: 10 MB.")
            stream.write(block)
    if not count:
        raise ValueError("The selected file is empty.")


def create_app(data_root=None, key=None, runner=None, *, allowed_hosts=None, hosted=False):
    store = Store(data_root or ROOT / "runtime" / "interviews")
    manager = Jobs(store, api_key() if key is None else key, runner)

    @asynccontextmanager
    async def lifespan(app):
        store.recover()
        yield
        manager.close()

    app = FastAPI(title="Interview Studio", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.store, app.state.jobs = store, manager
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=(
        allowed_hosts if allowed_hosts is not None else ["127.0.0.1", "localhost", "testserver"]))

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        origin = request.headers.get("origin")
        # Same-origin mutation plus custom header blocks other websites from driving
        # a credential-bearing localhost service, even though it has no login UI.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("x-interview-client") != "local-ui":
                return JSONResponse({"detail": "Use the interview interface."}, status_code=403)
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Cross-origin requests are not allowed."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(Conflict)
    async def conflict_handler(request, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(ValueError)
    async def value_handler(request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.exception_handler(FileNotFoundError)
    async def missing_handler(request, error):
        return JSONResponse({"detail": "Interview or file not found."}, status_code=404)

    @app.get("/")
    def index():
        return FileResponse(ROOT / "static" / "index.html")

    @app.get("/api/status")
    def status():
        return {"name": "Interview Studio", "version": "1.1.0", "key_configured": bool(manager.key),
                "provider": "Sarvam Saaras v4", "output": "Roman Hinglish", "local_only": not hosted,
                "shared_workspace": hosted, "storage": "ephemeral" if hosted else "local"}

    @app.get("/api/interviews")
    def interviews():
        return store.list()

    @app.post("/api/interviews")
    async def create(title: str = Form("Untitled interview"), date: str = Form(""), notes: str = Form(""),
                     speakers: int = Form(2, ge=1, le=20), audio: UploadFile | None = File(None),
                     transcript: UploadFile | None = File(None)):
        if not audio and not transcript:
            raise ValueError("Choose a recording or import a transcript JSON.")
        identifier = uuid.uuid4().hex
        folder = store.folder(identifier)
        folder.mkdir()
        try:
            metadata = {"available": False, "duration_seconds": 0}
            if audio:
                suffix = Path(audio.filename or "").suffix.lower()
                if suffix not in EXTENSIONS:
                    raise ValueError("Choose an MP3, WAV or M4A file.")
                source = folder / ("original" + suffix)
                await save_upload(audio, source, MAX_BYTES)
                metadata = await run_in_threadpool(prepare, source, folder / "prepared.wav")
                metadata.update(available=True, original_filename=Path(audio.filename).name,
                                original_file=source.name)
            segments, extras, raw = [], {}, None
            if transcript:
                path = folder / "import.json"
                await save_upload(transcript, path, 10 * 1024 * 1024)
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                segments, extras = import_document(raw)
                if not metadata["available"]:
                    metadata["duration_seconds"] = max((s["end"] for s in segments), default=0)
                if title == "Untitled interview" and extras.get("title"):
                    title = str(extras["title"])
            d = store.new(identifier, title, metadata, segments, str(extras.get("notes", notes)), date, speakers)
            if raw is not None:
                atomic_json(folder / "raw.json", raw)
                d["job"]["origin"] = "imported"
                supplied_model = extras.get("model")
                if isinstance(supplied_model, dict):
                    d["model"] = {k: supplied_model[k] for k in
                                  ("provider", "model", "mode", "language", "diarization", "decision")
                                  if k in supplied_model and isinstance(supplied_model[k], (str, bool))}
                else:
                    d["model"] = {"provider": "imported", "model": "unverified", "mode": "unverified"}
            if extras.get("original_segments") is not None:
                d["original_segments"] = extras["original_segments"]
            d["roles"] = {k: str(extras.get("roles", {}).get(k, "Unassigned"))[:50] for k in ("A", "B")}
            if segments and metadata["available"]:
                d["warnings"].append("Check that the imported transcript matches this recording.")
            store.write(d)
            return d
        except Exception:
            # Only files created inside this new, validated UUID folder are removed.
            for path in folder.iterdir():
                if path.is_file():
                    path.unlink()
            folder.rmdir()
            raise

    @app.get("/api/interviews/{identifier}")
    def interview(identifier: str):
        return store.load(identifier)

    @app.put("/api/interviews/{identifier}")
    def save(identifier: str, draft: Draft):
        if any(len(v) > 50 for v in draft.roles.values()):
            raise ValueError("Speaker role labels must be at most 50 characters.")
        return store.save_edits(identifier, draft.model_dump())

    @app.post("/api/interviews/{identifier}/review")
    def review(identifier: str, revision: Revision):
        return store.mark_reviewed(identifier, revision.revision)

    @app.post("/api/interviews/{identifier}/transcribe")
    def transcribe(identifier: str, submission: Submission):
        return manager.submit(identifier, **submission.model_dump())

    @app.post("/api/interviews/{identifier}/audio")
    async def attach(identifier: str, audio: UploadFile = File(...)):
        with store.lock:
            d = store.load(identifier)
            if d["audio"].get("available"):
                raise Conflict("This interview already has a recording.")
        suffix = Path(audio.filename or "").suffix.lower()
        if suffix not in EXTENSIONS:
            raise ValueError("Choose an MP3, WAV or M4A file.")
        folder = store.folder(identifier)
        source = folder / ("original" + suffix)
        try:
            await save_upload(audio, source, MAX_BYTES)
            metadata = await run_in_threadpool(prepare, source, folder / "prepared.wav")
        except Exception:
            source.unlink(missing_ok=True)
            (folder / "prepared.wav").unlink(missing_ok=True)
            raise
        with store.lock:
            d = store.load(identifier)
            metadata.update(available=True, original_filename=Path(audio.filename).name, original_file=source.name)
            d["audio"] = metadata
            d["warnings"].append("Recording attached: confirm it matches the imported transcript.")
            store.write(d)
        return d

    @app.get("/api/interviews/{identifier}/audio")
    def audio_file(identifier: str):
        d = store.load(identifier)
        if not d["audio"].get("available"):
            raise FileNotFoundError()
        return FileResponse(store.folder(identifier) / "prepared.wav", media_type="audio/wav")

    @app.get("/api/interviews/{identifier}/export")
    def download(identifier: str, format: Literal["json", "md", "txt"] = "md",
                 version: Literal["current", "reviewed"] = "current"):
        d = store.load(identifier)
        if version == "reviewed":
            path = store.folder(identifier) / "reviewed.json"
            if not path.exists():
                raise ValueError("No reviewed snapshot has been saved yet.")
            d = json.loads(path.read_text(encoding="utf-8"))
        body, mime = export(d, format)
        return Response(body, media_type=mime, headers={
            "Content-Disposition": f'attachment; filename="interview-{identifier[:8]}-r{d["revision"]}.{format}"'})

    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    return app
