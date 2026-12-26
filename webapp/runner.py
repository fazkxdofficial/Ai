"""Command construction and process execution for See-through inference jobs."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

PIPELINES = {
    "standard": "inference/scripts/inference_psd.py",
    "quantized": "inference/scripts/inference_psd_quantized.py",
    "blockswap": "inference/scripts/inference_psd_blockswap.py",
}

PIPELINE_DESCRIPTIONS = {
    "standard": "bf16 full precision (~12-16 GB VRAM at 1280)",
    "quantized": "NF4 4-bit weights (~8 GB VRAM, group offload on by default)",
    "blockswap": "bf16 with block swap (~8 GB VRAM at 1280)",
}

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_PROGRESS_RE = re.compile(r"(\d{1,3})\s*%")


@dataclass
class JobOptions:
    pipeline: str = "standard"
    resolution: int = 1280
    resolution_depth: int = 768
    seed: int = 42
    inference_steps: int = 30
    group_offload: bool = False
    tblr_split: bool = True
    save_to_psd: bool = True
    quant_mode: str = "nf4"
    cpu_offload: bool = False

    def validate(self) -> None:
        if self.pipeline not in PIPELINES:
            raise ValueError(f"Unknown pipeline: {self.pipeline}")
        if not 512 <= self.resolution <= 2048 or self.resolution % 64 != 0:
            raise ValueError("resolution must be a multiple of 64 between 512 and 2048")
        if self.resolution_depth != -1 and (
            not 256 <= self.resolution_depth <= 2048 or self.resolution_depth % 64 != 0
        ):
            raise ValueError("resolution_depth must be -1 or a multiple of 64 between 256 and 2048")
        if not 0 <= self.seed <= 2**31 - 1:
            raise ValueError("seed must be between 0 and 2147483647")
        if not 1 <= self.inference_steps <= 100:
            raise ValueError("inference_steps must be between 1 and 100")
        if self.quant_mode not in {"nf4", "none"}:
            raise ValueError("quant_mode must be 'nf4' or 'none'")


@dataclass
class RunResult:
    returncode: int
    cancelled: bool = False


class JobCancelled(Exception):
    pass


def build_command(root: Path, srcp: Path, save_dir: Path, opts: JobOptions) -> list[str]:
    """Build the exact argv for one of the upstream inference scripts."""
    opts.validate()
    script = root / PIPELINES[opts.pipeline]
    if not script.is_file():
        raise FileNotFoundError(f"Inference script missing: {script}")

    cmd = [
        sys.executable,
        str(script),
        "--srcp", str(srcp),
        "--save_dir", str(save_dir),
        "--seed", str(opts.seed),
        "--resolution", str(opts.resolution),
        "--resolution_depth", str(opts.resolution_depth),
    ]

    if opts.pipeline == "standard":
        cmd += ["--inference_steps", str(opts.inference_steps), "--disable_progressbar"]
        if opts.group_offload:
            cmd.append("--group_offload")
    elif opts.pipeline == "quantized":
        cmd += [
            "--num_inference_steps", str(opts.inference_steps),
            "--quant_mode", opts.quant_mode,
        ]
        if opts.group_offload:
            cmd.append("--group_offload")
        else:
            cmd.append("--no_group_offload")
        if opts.cpu_offload:
            cmd.append("--cpu_offload")
    elif opts.pipeline == "blockswap":
        cmd += ["--num_inference_steps", str(opts.inference_steps)]

    if opts.save_to_psd:
        cmd.append("--save_to_psd")
    if opts.tblr_split:
        cmd.append("--tblr_split")

    return cmd


def collect_outputs(save_dir: Path) -> list[dict]:
    """List generated result files under a job's output directory."""
    if not save_dir.is_dir():
        return []

    def rank(p: Path) -> tuple[int, str]:
        ext = p.suffix.lower()
        order = {".psd": 0, ".png": 1, ".jpg": 2, ".jpeg": 2, ".webp": 2, ".json": 3}
        return (order.get(ext, 4), str(p.relative_to(save_dir)).lower())

    files = sorted((p for p in save_dir.rglob("*") if p.is_file()), key=rank)
    return [
        {
            "name": p.name,
            "path": p.relative_to(save_dir).as_posix(),
            "size": p.stat().st_size,
            "kind": p.suffix.lower().lstrip(".") or "file",
        }
        for p in files
    ]


class InferenceProcess:
    """Runs one inference subprocess with line-by-line log streaming and cancellation."""

    def __init__(self, cmd: list[str], cwd: Path) -> None:
        self.cmd = cmd
        self.cwd = cwd
        self.proc: Optional[subprocess.Popen] = None
        self.pid: Optional[int] = None
        self.cancelled = False
        self._lock = threading.Lock()

    def _terminate(self) -> None:
        with self._lock:
            proc = self.proc
            if proc is None or proc.poll() is not None:
                return
            self.cancelled = True
            try:
                if os.name == "posix":
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                else:
                    proc.terminate()
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                try:
                    if os.name == "posix":
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    else:
                        proc.kill()
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                proc.wait(timeout=5)

    def cancel(self) -> None:
        self._terminate()

    def run(
        self,
        on_line: Callable[[str], None],
        on_stage: Callable[[str, Optional[int]], None],
    ) -> RunResult:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        kwargs = {}
        if os.name == "posix":
            kwargs["start_new_session"] = True

        self.proc = subprocess.Popen(
            self.cmd,
            cwd=str(self.cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **kwargs,
        )
        self.pid = self.proc.pid

        try:
            assert self.proc.stdout is not None
            for raw in self.proc.stdout:
                line = raw.rstrip("\r\n")
                if not line.strip():
                    continue
                on_line(line)
                low = line.lower()
                if "running layerdiff" in low:
                    on_stage("LayerDiff: transparent layer generation", None)
                elif "running marigold" in low:
                    on_stage("Marigold: pseudo-depth estimation", None)
                elif "psd saved to" in low:
                    on_stage("PSD export", 100)
                elif "running " in low and "inference" in low:
                    on_stage("Inference", None)
                match = _PROGRESS_RE.search(line)
                if match:
                    pct = int(match.group(1))
                    if 0 <= pct <= 100:
                        on_stage("Inference", pct)
        except Exception:
            self._terminate()
            raise
        finally:
            code = self.proc.wait()
            with self._lock:
                self.proc = None

        return RunResult(returncode=code, cancelled=self.cancelled)
