"""FastAPI web server for real GPU-backed See-through layer decomposition."""
from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from webapp.runner import (
    ALLOWED_IMAGE_EXTS,
    PIPELINE_DESCRIPTIONS,
    PIPELINES,
    InferenceProcess,
    JobOptions,
    build_command,
    collect_outputs,
)

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
DATA_DIR = Path(os.environ.get("SEETHROUGH_DATA", str(ROOT / "workspace" / "webapp"))).resolve()
UPLOADS_DIR = DATA_DIR / "uploads"
OUTPUTS_DIR = DATA_DIR / "outputs"
JOBS_FILE = DATA_DIR / "jobs.json"
MAX_UPLOAD_MB = int(os.environ.get("SEETHROUGH_MAX_UPLOAD_MB", "25"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_LOG_LINES = 500
TERMINAL = {"succeeded", "failed", "cancelled"}
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _gpu_info() -> dict[str, Any]:
    if shutil.which("nvidia-smi") is None:
        return {"available": False, "devices": []}
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout.strip()
        devices = [line.strip() for line in out.splitlines() if line.strip()]
        return {"available": bool(devices), "devices": devices}
    except (OSError, subprocess.SubprocessError):
        return {"available": False, "devices": []}


class JobStore:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.revisions: dict[str, int] = {}
        self.handles: dict[str, InferenceProcess] = {}
        self.queue: queue.Queue[str] = queue.Queue()
        self.worker: Optional[threading.Thread] = None

    def load(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        if not JOBS_FILE.is_file():
            return
        try:
            data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        with self.lock:
            for job in data if isinstance(data, list) else []:
                jid = job.get("id")
                if not isinstance(jid, str):
                    continue
                if job.get("status") in {"queued", "running"}:
                    job["status"] = "failed"
                    job["error"] = "Server restarted while this job was active"
                    job["finished_at"] = _now()
                self.jobs[jid] = job
                self.revisions[jid] = int(job.get("revision", 0))
            self.persist()

    def persist(self) -> None:
        try:
            tmp = JOBS_FILE.with_suffix(".tmp")
            with self.lock:
                tmp.write_text(
                    json.dumps(list(self.jobs.values()), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            tmp.replace(JOBS_FILE)
        except OSError:
            pass

    def snapshot(self, jid: str) -> Optional[dict[str, Any]]:
        with self.lock:
            job = self.jobs.get(jid)
            if job is None:
                return None
            return dict(job)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self.lock:
            return sorted(
                (dict(j) for j in self.jobs.values()),
                key=lambda j: j.get("created_at", ""),
                reverse=True,
            )

    def _bump(self, jid: str) -> None:
        with self.lock:
            self.revisions[jid] = self.revisions.get(jid, 0) + 1
            if jid in self.jobs:
                self.jobs[jid]["revision"] = self.revisions[jid]

    def append_log(self, jid: str, line: str) -> None:
        with self.lock:
            job = self.jobs.get(jid)
            if job is None:
                return
            logs: list[str] = job.setdefault("logs", [])
            logs.append(line)
            if len(logs) > MAX_LOG_LINES:
                del logs[: len(logs) - MAX_LOG_LINES]
            self.revisions[jid] = self.revisions.get(jid, 0) + 1
            job["revision"] = self.revisions[jid]
            if len(logs) % 20 == 0:
                self.persist()

    def set_stage(self, jid: str, stage: str, percent: Optional[int]) -> None:
        with self.lock:
            job = self.jobs.get(jid)
            if job is None:
                return
            job["stage"] = stage
            if percent is not None:
                job["percent"] = percent
            self.revisions[jid] = self.revisions.get(jid, 0) + 1
            job["revision"] = self.revisions[jid]

    def create(self, filename: str, saved_input: Path, options: JobOptions, cmd: list[str]) -> dict[str, Any]:
        jid = uuid.uuid4().hex[:12]
        job = {
            "id": jid,
            "status": "queued",
            "stage": "Waiting for GPU worker",
            "percent": 0,
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "source_filename": filename,
            "input_path": str(saved_input),
            "save_dir": str(OUTPUTS_DIR / jid),
            "options": options.__dict__,
            "command": cmd,
            "logs": [],
            "outputs": [],
            "error": None,
            "returncode": None,
            "revision": 1,
        }
        with self.lock:
            self.jobs[jid] = job
            self.revisions[jid] = 1
            self.persist()
        self.queue.put(jid)
        return dict(job)

    def cancel(self, jid: str) -> dict[str, Any]:
        with self.lock:
            job = self.jobs.get(jid)
            if job is None:
                raise HTTPException(status_code=404, detail="Job not found")
            if job["status"] in TERMINAL:
                return dict(job)
            if job["status"] == "queued":
                job["status"] = "cancelled"
                job["stage"] = "Cancelled"
                job["finished_at"] = _now()
                self._bump(jid)
                self.persist()
                return dict(job)
            handle = self.handles.get(jid)
            if handle is not None:
                handle.cancel()
            job["stage"] = "Cancelling..."
            self._bump(jid)
            return dict(job)

    def delete(self, jid: str) -> None:
        with self.lock:
            job = self.jobs.get(jid)
            if job is None:
                raise HTTPException(status_code=404, detail="Job not found")
            if job["status"] in {"queued", "running"}:
                raise HTTPException(status_code=409, detail="Cancel the job before deleting it")
            del self.jobs[jid]
            self.revisions.pop(jid, None)
            self.persist()
        for path in (UPLOADS_DIR / jid, OUTPUTS_DIR / jid):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)

    def start_worker(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            return
        self.worker = threading.Thread(target=self._run_worker, name="inference-worker", daemon=True)
        self.worker.start()

    def _run_worker(self) -> None:
        while True:
            jid = self.queue.get()
            try:
                snapshot = self.snapshot(jid)
                if snapshot is None or snapshot["status"] != "queued":
                    continue
                self._execute(jid, snapshot)
            except Exception as exc:  # noqa: BLE001 - surface unexpected worker failures in the job
                with self.lock:
                    job = self.jobs.get(jid)
                    if job is not None:
                        job["status"] = "failed"
                        job["error"] = f"Worker error: {exc}"
                        job["stage"] = "Failed"
                        job["finished_at"] = _now()
                        self._bump(jid)
                        self.persist()
            finally:
                self.queue.task_done()

    def _execute(self, jid: str, snapshot: dict[str, Any]) -> None:
        cmd = snapshot["command"]
        save_dir = Path(snapshot["save_dir"])
        save_dir.mkdir(parents=True, exist_ok=True)

        with self.lock:
            job = self.jobs.get(jid)
            if job is None or job["status"] != "queued":
                return
            job["status"] = "running"
            job["stage"] = "Starting inference"
            job["started_at"] = _now()
            self._bump(jid)
            self.persist()

        handle = InferenceProcess(cmd, ROOT)
        with self.lock:
            self.handles[jid] = handle

        result = handle.run(
            on_line=lambda line: self.append_log(jid, line),
            on_stage=lambda stage, pct: self.set_stage(jid, stage, pct),
        )

        with self.lock:
            self.handles.pop(jid, None)
            job = self.jobs.get(jid)
            if job is None:
                return
            job["returncode"] = result.returncode
            job["finished_at"] = _now()
            job["outputs"] = collect_outputs(save_dir)
            if result.cancelled or job.get("status") == "cancelled":
                job["status"] = "cancelled"
                job["stage"] = "Cancelled"
            elif result.returncode == 0:
                job["status"] = "succeeded"
                job["stage"] = "Completed"
                job["percent"] = 100
            else:
                job["status"] = "failed"
                job["stage"] = "Failed"
                job["error"] = f"Inference exited with code {result.returncode}"
            self._bump(jid)
            self.persist()


store = JobStore()


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.load()
    store.start_worker()
    yield


app = FastAPI(title="Anime Layer Studio Web API", version="1.0.0", lifespan=lifespan)
_cors_origins = [
    o.strip() for o in os.environ.get("SEETHROUGH_CORS_ORIGINS", "*").split(",") if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "gpu": _gpu_info(),
        "scripts": {name: (ROOT / rel).is_file() for name, rel in PIPELINES.items()},
        "active_jobs": sum(1 for j in store.list_jobs() if j["status"] in {"queued", "running"}),
    }


@app.get("/api/config")
def config() -> dict[str, Any]:
    return {
        "pipelines": PIPELINE_DESCRIPTIONS,
        "defaults": JobOptions().__dict__,
        "max_upload_mb": MAX_UPLOAD_MB,
        "allowed_extensions": sorted(ALLOWED_IMAGE_EXTS),
        "upstream": "https://github.com/shitagaki-lab/see-through",
        "license": "Apache-2.0",
    }


@app.get("/api/jobs")
def list_jobs() -> list[dict[str, Any]]:
    return store.list_jobs()


@app.post("/api/jobs", status_code=201)
async def create_job(
    file: UploadFile = File(...),
    pipeline: str = Form("standard"),
    resolution: int = Form(1280),
    resolution_depth: int = Form(768),
    seed: int = Form(42),
    inference_steps: int = Form(30),
    group_offload: str = Form("false"),
    tblr_split: str = Form("true"),
    save_to_psd: str = Form("true"),
    quant_mode: str = Form("nf4"),
    cpu_offload: str = Form("false"),
) -> dict[str, Any]:
    raw_name = Path(file.filename or "upload.png").name
    safe_name = _SAFE_NAME_RE.sub("_", raw_name).strip("._") or "upload"
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported image type '{ext}'")

    try:
        opts = JobOptions(
            pipeline=pipeline,
            resolution=resolution,
            resolution_depth=resolution_depth,
            seed=seed,
            inference_steps=inference_steps,
            group_offload=_as_bool(group_offload),
            tblr_split=_as_bool(tblr_split),
            save_to_psd=_as_bool(save_to_psd),
            quant_mode=quant_mode,
            cpu_offload=_as_bool(cpu_offload),
        )
        opts.validate()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    job_id = uuid.uuid4().hex[:12]
    upload_dir = UPLOADS_DIR / job_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    saved_input = upload_dir / f"input{ext}"
    size = 0
    try:
        with saved_input.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail=f"File exceeds {MAX_UPLOAD_MB} MB limit")
                out.write(chunk)
    except Exception:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise
    finally:
        await file.close()

    if size == 0:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="Empty upload")

    cmd = build_command(ROOT, saved_input, OUTPUTS_DIR / job_id, opts)
    return store.create(safe_name, saved_input, opts, cmd)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = store.snapshot(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, Any]:
    return store.cancel(job_id)


@app.delete("/api/jobs/{job_id}", status_code=204)
def delete_job(job_id: str):
    store.delete(job_id)


@app.get("/api/jobs/{job_id}/files/{rel_path:path}")
def download_file(job_id: str, rel_path: str) -> FileResponse:
    job = store.snapshot(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    base = Path(job["save_dir"]).resolve()
    target = (base / rel_path).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    inline = target.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
    return FileResponse(
        target,
        content_disposition_type="inline" if inline else "attachment",
        filename=target.name,
    )


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request) -> StreamingResponse:
    if store.snapshot(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")

    async def stream():
        last_rev = -1
        last_keepalive = time.monotonic()
        while True:
            if await request.is_disconnected():
                break
            job = store.snapshot(job_id)
            if job is None:
                break
            rev = int(job.get("revision", 0))
            if rev != last_rev:
                last_rev = rev
                yield f"data: {json.dumps(job, ensure_ascii=False)}\n\n"
                last_keepalive = time.monotonic()
                if job["status"] in TERMINAL:
                    break
            elif time.monotonic() - last_keepalive >= 10:
                yield ": keepalive\n\n"
                last_keepalive = time.monotonic()
            await asyncio.sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })
