"""Offline tests for command construction, output discovery, and API behavior."""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from webapp.runner import JobOptions, RunResult, build_command, collect_outputs

try:
    from fastapi.testclient import TestClient
    from webapp import server
except ImportError:  # FastAPI is optional when only testing command construction
    TestClient = None
    server = None


class FakeProcess:
    """Avoids launching a GPU subprocess during offline API tests."""
    created: list["FakeProcess"] = []

    def __init__(self, cmd, cwd):
        self.cmd = cmd
        self.cwd = cwd
        self.cancelled = False
        FakeProcess.created.append(self)

    def cancel(self):
        self.cancelled = True

    def run(self, on_line, on_stage):
        on_line("running layerdiff...")
        on_stage("LayerDiff: transparent layer generation", 42)
        return RunResult(returncode=0, cancelled=self.cancelled)

ROOT = server.ROOT if server is not None else Path(__file__).resolve().parent.parent


class CommandBuilderTests(unittest.TestCase):
    def test_standard_command(self):
        cmd = build_command(
            ROOT, Path("/tmp/in.png"), Path("/tmp/out"),
            JobOptions(pipeline="standard", resolution=1024, group_offload=True, tblr_split=False),
        )
        self.assertIn("inference/scripts/inference_psd.py", cmd[1])
        self.assertIn("--group_offload", cmd)
        self.assertNotIn("--tblr_split", cmd)
        self.assertIn("--disable_progressbar", cmd)
        self.assertEqual(cmd[cmd.index("--resolution") + 1], "1024")

    def test_quantized_command(self):
        cmd = build_command(
            ROOT, Path("/tmp/in.png"), Path("/tmp/out"),
            JobOptions(pipeline="quantized", quant_mode="nf4", cpu_offload=True),
        )
        self.assertIn("inference/scripts/inference_psd_quantized.py", cmd[1])
        self.assertIn("--no_group_offload", cmd)
        self.assertIn("--cpu_offload", cmd)
        self.assertIn("nf4", cmd)

    def test_blockswap_command(self):
        cmd = build_command(ROOT, Path("/tmp/in.png"), Path("/tmp/out"), JobOptions(pipeline="blockswap"))
        self.assertIn("inference/scripts/inference_psd_blockswap.py", cmd[1])
        self.assertIn("--save_to_psd", cmd)

    def test_invalid_options(self):
        for opts in (JobOptions(resolution=1000), JobOptions(seed=-1), JobOptions(inference_steps=0)):
            with self.assertRaises(ValueError):
                opts.validate()
        with self.assertRaises(ValueError):
            build_command(ROOT, Path("/tmp/in.png"), Path("/tmp/out"), JobOptions(pipeline="unknown"))

    def test_collect_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "nested").mkdir()
            (base / "result.psd").write_bytes(b"PSD")
            (base / "nested" / "layer.png").write_bytes(b"PNG")
            out = collect_outputs(base)
            self.assertEqual([f["path"] for f in out], ["result.psd", "nested/layer.png"])
            self.assertEqual(out[0]["size"], 3)


@unittest.skipIf(TestClient is None, "FastAPI is not installed in this environment")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        server.DATA_DIR = Path(cls._tmp.name)
        server.UPLOADS_DIR = server.DATA_DIR / "uploads"
        server.OUTPUTS_DIR = server.DATA_DIR / "outputs"
        server.JOBS_FILE = server.DATA_DIR / "jobs.json"
        server.InferenceProcess = FakeProcess
        FakeProcess.created.clear()
        server.store.jobs.clear()
        server.store.revisions.clear()
        server.store.load()
        cls.client = TestClient(server.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_health_and_config(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        cfg = self.client.get("/api/config").json()
        self.assertEqual(set(cfg["pipelines"]), {"standard", "quantized", "blockswap"})
        self.assertIn("png", cfg["allowed_extensions"])

    def test_index(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Anime Layer Studio", res.text)

    def test_rejects_bad_extension(self):
        res = self.client.post(
            "/api/jobs",
            files={"file": ("bad.txt", io.BytesIO(b"hello"), "text/plain")},
        )
        self.assertEqual(res.status_code, 400)

    def test_rejects_bad_resolution(self):
        res = self.client.post(
            "/api/jobs",
            files={"file": ("img.png", io.BytesIO(b"\x89PNG\r\n"), "image/png")},
            data={"resolution": "1000"},
        )
        self.assertEqual(res.status_code, 400)

    def test_upload_creates_job_and_cancel(self):
        res = self.client.post(
            "/api/jobs",
            files={"file": ("../sample.png", io.BytesIO(b"\x89PNG\r\n1"), "image/png")},
            data={"pipeline": "standard", "resolution": "512", "resolution_depth": "256"},
        )
        self.assertEqual(res.status_code, 201, res.text)
        jid = res.json()["id"]
        self.assertEqual(res.json()["source_filename"], "sample.png")
        cmd = FakeProcess.created[-1].cmd
        self.assertIn("--resolution", cmd)
        self.assertEqual(cmd[cmd.index("--resolution") + 1], "512")
        self.assertTrue(any("uploads" in part for part in cmd))
        self.assertEqual(self.client.get(f"/api/jobs/{jid}").status_code, 200)
        self.assertEqual(self.client.get("/api/jobs").status_code, 200)
        self.assertEqual(self.client.post(f"/api/jobs/{jid}/cancel").status_code, 200)
        self.assertIn(self.client.get(f"/api/jobs/{jid}/events").status_code, (200, 404))

    def test_path_traversal_blocked(self):
        res = self.client.get("/api/jobs/nonexistent/files/../../etc/passwd")
        self.assertEqual(res.status_code, 404)


if __name__ == "__main__":
    unittest.main()
