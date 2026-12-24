"""Regression tests for GitHub Issues #2, #3, #4, and #5."""
import asyncio
import copy
import hashlib
import http.server
import json
import re
import socketserver
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from . import main
from .comfy import Comfy, SYNC_WORKER
from .database import Database
from .drive import Drive, KINDS
from .runtime import AdapterError
from .tasks import Tasks
from .workflows import WorkflowStore


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _make_range_handler(payload: bytes, state: dict):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            range_hdr = self.headers.get("Range")
            with state["lock"]:
                state["requests"].append(range_hdr)
                if range_hdr and state.get("cancel_after") and len(state["requests"]) >= state["cancel_after"]:
                    if state.get("cancel_event") is not None:
                        state["cancel_event"].set()
            force_200 = bool(state.get("force_200"))
            total = len(payload)
            if range_hdr and range_hdr.startswith("bytes=") and not force_200:
                spec = range_hdr[len("bytes="):].strip()
                s_str, e_str = spec.split("-", 1)
                start = int(s_str) if s_str else 0
                end = int(e_str) if e_str else total - 1
                end = min(end, total - 1)
                chunk = payload[start:end + 1]
                self.send_response(206)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                # Write in small pieces so concurrent workers overlap cleanly
                step = 8192
                for off in range(0, len(chunk), step):
                    self.wfile.write(chunk[off:off + step])
                with state["lock"]:
                    state["completed_ranges"].append((start, end))
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(total))
                self.end_headers()
                self.wfile.write(payload)

    return Handler


def _run_sync_worker(payload: dict, entry: dict):
    ns = {}
    exec(SYNC_WORKER, ns)
    ns["run"](payload, entry)


class TestIssue3ParallelSyncAndResilience(unittest.TestCase):
    def test_sync_worker_parallel_range_download_and_resume(self):
        data = bytes(((i * 73 + 17) & 0xFF) for i in range(320 * 1024))
        expected_md5 = hashlib.md5(data).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = {"lock": threading.Lock(), "requests": [], "completed_ranges": []}
            srv = _ThreadingHTTPServer(("127.0.0.1", 0), _make_range_handler(data, state))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                target = root / "models" / "diffusion_models" / "test_parallel.safetensors"
                entry = {
                    "id": "job-1",
                    "cancel": threading.Event(),
                    "lock": threading.Lock(),
                    "lease": 1e12,  # never expire lease during offline unit test
                    "progress": {
                        "stage": "preparing",
                        "filename": "test_parallel.safetensors",
                        "downloaded_bytes": 0,
                        "total_bytes": len(data),
                        "error": None,
                    },
                }
                # Test 1a: segmented parallel Range download with MD5 verification
                entry["lease"] = __import__("time").monotonic() + 300
                payload = {
                    "path": str(target),
                    "relative": "diffusion_models/test_parallel.safetensors",
                    "file_id": "drive-file-1",
                    "download_url": f"http://127.0.0.1:{port}/dl",
                    "size": len(data),
                    "modified_at": "2026-12-03T00:00:00Z",
                    "md5": expected_md5,
                    "token": "tok-secret",
                    "concurrency": 4,
                    "min_parallel_bytes": 64 * 1024,
                    "segment_bytes": 48 * 1024,
                }
                _run_sync_worker(payload, entry)
                self.assertEqual(entry["progress"]["stage"], "ready")
                self.assertEqual(target.read_bytes(), data)
                self.assertNotIn("token", payload)
                self.assertGreaterEqual(len(state["requests"]), 6)
                self.assertTrue(all(r and r.startswith("bytes=") for r in state["requests"]))
                self.assertTrue(target.with_name(target.name + ".drive.json").exists())
                self.assertFalse(target.with_name(target.name + ".part.json").exists())

                # Test 1b: cancel mid-flight, keep v2 .part.json, resume skipping finished segments
                target2 = root / "models" / "diffusion_models" / "test_resume.safetensors"
                cancel_ev = threading.Event()
                state["requests"].clear()
                state["completed_ranges"].clear()
                state["cancel_after"] = 3
                state["cancel_event"] = cancel_ev
                entry_cancel = {
                    "id": "job-2a",
                    "cancel": cancel_ev,
                    "lock": threading.Lock(),
                    "lease": __import__("time").monotonic() + 300,
                    "progress": {
                        "stage": "preparing",
                        "filename": "test_resume.safetensors",
                        "downloaded_bytes": 0,
                        "total_bytes": len(data),
                        "error": None,
                    },
                }
                p2 = {
                    "path": str(target2),
                    "relative": "diffusion_models/test_resume.safetensors",
                    "file_id": "drive-file-2",
                    "download_url": f"http://127.0.0.1:{port}/dl",
                    "size": len(data),
                    "modified_at": "2026-12-03T00:00:00Z",
                    "md5": expected_md5,
                    "token": "tok-secret",
                    "concurrency": 2,
                    "min_parallel_bytes": 64 * 1024,
                    "segment_bytes": 64 * 1024,
                }
                _run_sync_worker(dict(p2), entry_cancel)
                self.assertEqual(entry_cancel["progress"]["stage"], "cancelled")
                meta_file = target2.with_name(target2.name + ".part.json")
                self.assertTrue(meta_file.exists())
                saved_meta = json.loads(meta_file.read_text())
                self.assertEqual(saved_meta["mode"], "segmented")
                already_done = list(saved_meta["completed"])
                self.assertGreaterEqual(len(already_done), 1)

                # Resume without cancelling -> completed segments must not be fetched again
                state["requests"].clear()
                state["completed_ranges"].clear()
                state["cancel_after"] = None
                state["cancel_event"] = None
                entry_resume = {
                    "id": "job-2b",
                    "cancel": threading.Event(),
                    "lock": threading.Lock(),
                    "lease": __import__("time").monotonic() + 300,
                    "progress": {
                        "stage": "preparing",
                        "filename": "test_resume.safetensors",
                        "downloaded_bytes": 0,
                        "total_bytes": len(data),
                        "error": None,
                    },
                }
                _run_sync_worker(dict(p2), entry_resume)
                self.assertEqual(entry_resume["progress"]["stage"], "ready")
                self.assertEqual(target2.read_bytes(), data)
                total_segs = (len(data) + (64 * 1024) - 1) // (64 * 1024)
                expected_remaining = total_segs - len(already_done)
                self.assertEqual(len(state["requests"]), expected_remaining)

                # Test 1c: 200-only server triggers fallback to single-stream download seamlessly
                target3 = root / "models" / "diffusion_models" / "test_fallback.safetensors"
                state["requests"].clear()
                state["force_200"] = True
                entry_fb = {
                    "id": "job-3",
                    "cancel": threading.Event(),
                    "lock": threading.Lock(),
                    "lease": __import__("time").monotonic() + 300,
                    "progress": {
                        "stage": "preparing",
                        "filename": "test_fallback.safetensors",
                        "downloaded_bytes": 0,
                        "total_bytes": len(data),
                        "error": None,
                    },
                }
                p3 = {
                    "path": str(target3),
                    "relative": "diffusion_models/test_fallback.safetensors",
                    "file_id": "drive-file-3",
                    "download_url": f"http://127.0.0.1:{port}/dl",
                    "size": len(data),
                    "modified_at": "2026-12-03T00:00:00Z",
                    "md5": expected_md5,
                    "token": "tok-secret",
                    "concurrency": 3,
                    "min_parallel_bytes": 64 * 1024,
                    "segment_bytes": 64 * 1024,
                }
                _run_sync_worker(p3, entry_fb)
                self.assertEqual(entry_fb["progress"]["stage"], "ready")
                self.assertEqual(target3.read_bytes(), data)

                # Test 1d: legacy sequential .part + .part.json migrates cleanly to segmented Range resume
                state["force_200"] = False
                state["requests"].clear()
                target4 = root / "models" / "diffusion_models" / "test_legacy_mig.safetensors"
                part4 = target4.with_name(target4.name + ".part")
                part4.write_bytes(data[:128 * 1024])
                fp4 = {"file_id": "drive-file-4", "size": len(data), "modified_at": "2026-12-03T00:00:00Z", "md5": expected_md5}
                target4.with_name(target4.name + ".part.json").write_text(json.dumps(fp4))
                entry_leg = {
                    "id": "job-4",
                    "cancel": threading.Event(),
                    "lock": threading.Lock(),
                    "lease": __import__("time").monotonic() + 300,
                    "progress": {
                        "stage": "preparing",
                        "filename": "test_legacy_mig.safetensors",
                        "downloaded_bytes": 0,
                        "total_bytes": len(data),
                        "error": None,
                    },
                }
                p4 = {
                    "path": str(target4),
                    "relative": "diffusion_models/test_legacy_mig.safetensors",
                    "download_url": f"http://127.0.0.1:{port}/dl",
                    "token": "tok-secret",
                    "concurrency": 3,
                    "min_parallel_bytes": 64 * 1024,
                    "segment_bytes": 64 * 1024,
                    **fp4,
                }
                _run_sync_worker(p4, entry_leg)
                self.assertEqual(entry_leg["progress"]["stage"], "ready")
                self.assertEqual(target4.read_bytes(), data)
                # First 2 x 64KB segments were already in legacy .part -> only remaining 3 segments fetched
                self.assertEqual(len(state["requests"]), 3)
            finally:
                srv.shutdown()
                srv.server_close()


class TestIssue3And4And5Async(unittest.IsolatedAsyncioTestCase):
    async def test_comfy_sync_model_retries_transient_poll_timeouts(self):
        poll_count = 0

        class FakeRuntime:
            def __init__(self):
                self.handle = {"endpoint": "ep-1"}

            async def execute(self, source, timeout=120, **kwargs):
                nonlocal poll_count
                m = re.search(r"_payload='([^']+)'", source) or re.search(r", '([^']+)'\)\)$", source)
                # Parse SYNC_CODE wrapper payload
                import base64 as _b64
                b64_match = re.findall(r"'([A-Za-z0-9+/=]{16,})'", source)
                req = json.loads(_b64.b64decode(b64_match[-1]))
                if req["action"] == "start":
                    return {
                        "stdout": "DRAWING_RESULT:" + json.dumps({
                            "job_id": "j1",
                            "stage": "downloading",
                            "filename": "m.safetensors",
                            "downloaded_bytes": 100,
                            "total_bytes": 1000,
                            "download_progress": 0.1,
                            "error": None,
                        })
                    }
                if req["action"] == "poll":
                    poll_count += 1
                    if poll_count <= 2:
                        raise TimeoutError("transient control channel timeout")
                    return {
                        "stdout": "DRAWING_RESULT:" + json.dumps({
                            "job_id": "j1",
                            "stage": "ready",
                            "filename": "m.safetensors",
                            "downloaded_bytes": 1000,
                            "total_bytes": 1000,
                            "download_progress": 1.0,
                            "error": None,
                            "result": {"path": "checkpoints/m.safetensors", "cached": False},
                        })
                    }
                return {"stdout": "DRAWING_RESULT:{}"}

        class FakeDrive:
            async def metadata(self, fid):
                return {"size": "1000", "modifiedTime": "t1", "md5Checksum": "abc"}

            async def access_token(self):
                return "tok"

        rt = FakeRuntime()
        comfy = Comfy(rt)
        comfy.sync_poll_interval = 0.001
        comfy.sync_poll_max_timeouts = 4
        progress_seen = []
        res = await comfy.sync_model(
            {"id": "driveid123", "drive_file_id": "driveid123", "filename": "m.safetensors", "kind": "checkpoints"},
            FakeDrive(),
            on_progress=lambda p: progress_seen.append(p),
        )
        self.assertEqual(res["path"], "checkpoints/m.safetensors")
        self.assertEqual(poll_count, 3)
        self.assertEqual(progress_seen[-1]["stage"], "ready")

        # Exceeding consecutive max timeouts raises AdapterError
        class AlwaysTimeoutRuntime(FakeRuntime):
            async def execute(self, source, timeout=120, **kwargs):
                nonlocal poll_count
                import base64 as _b64
                b64_match = re.findall(r"'([A-Za-z0-9+/=]{16,})'", source)
                req = json.loads(_b64.b64decode(b64_match[-1]))
                if req["action"] == "start":
                    return {
                        "stdout": "DRAWING_RESULT:" + json.dumps({
                            "job_id": "j2", "stage": "downloading", "downloaded_bytes": 200, "total_bytes": 1000, "error": None,
                        })
                    }
                poll_count += 1
                raise TimeoutError("persistent timeout")

        poll_count = 0
        comfy_fail = Comfy(AlwaysTimeoutRuntime())
        comfy_fail.sync_poll_interval = 0.001
        comfy_fail.sync_poll_max_timeouts = 3
        with self.assertRaises(AdapterError):
            await comfy_fail.sync_model(
                {"id": "driveid123", "drive_file_id": "driveid123", "filename": "m.safetensors", "kind": "checkpoints"},
                FakeDrive(),
            )
        self.assertEqual(poll_count, 3)

        # Endpoint change during timeout aborts immediately
        class SwitchRuntime(FakeRuntime):
            async def execute(self, source, timeout=120, **kwargs):
                import base64 as _b64
                b64_match = re.findall(r"'([A-Za-z0-9+/=]{16,})'", source)
                req = json.loads(_b64.b64decode(b64_match[-1]))
                if req["action"] == "start":
                    return {
                        "stdout": "DRAWING_RESULT:" + json.dumps({
                            "job_id": "j3", "stage": "downloading", "downloaded_bytes": 100, "total_bytes": 1000, "error": None,
                        })
                    }
                self.handle["endpoint"] = "ep-2"
                raise TimeoutError()

        comfy_sw = Comfy(SwitchRuntime())
        comfy_sw.sync_poll_interval = 0.001
        with self.assertRaises(AdapterError) as sw_ctx:
            await comfy_sw.sync_model(
                {"id": "driveid123", "drive_file_id": "driveid123", "filename": "m.safetensors", "kind": "checkpoints"},
                FakeDrive(),
            )
        self.assertIn("GPU实例已改变", str(sw_ctx.exception))

    async def test_stale_ready_model_statuses_reset_on_runtime_off_endpoint_change_and_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "studio.sqlite3")
            db.save("settings", {"id": "main", "last_gpu_endpoint": "ep-1"})
            db.save("models", {
                "id": "m1", "drive_file_id": "fid-1", "name": "moss_sft.safetensors",
                "filename": "moss_sft.safetensors", "kind": "diffusion_models",
                "status": "ready", "stage": "ready", "gpu_path": "diffusion_models/moss_sft.safetensors",
                "size": 1000, "modified_time": "2026-01-01", "downloaded_bytes": 1000, "download_progress": 1.0,
            })
            db.save("models", {
                "id": "m2", "drive_file_id": "fid-2", "name": "vae.safetensors",
                "filename": "vae.safetensors", "kind": "vae",
                "status": "downloading", "stage": "downloading", "downloaded_bytes": 500, "total_bytes": 1000,
            })
            db.save("models", {
                "id": "ghost.safetensors",
            })

            class FakeRuntime:
                def __init__(self, state="off", endpoint=""):
                    self.handle = {"state": state, "endpoint": endpoint}

                async def status(self):
                    return dict(self.handle)

                async def stop(self, **kwargs):
                    self.handle["state"] = "off"
                    self.handle["endpoint"] = ""
                    return dict(self.handle)

                async def reset(self):
                    self.handle["state"] = "off"
                    self.handle["endpoint"] = ""
                    return dict(self.handle)

            class FakeDrive:
                async def scan(self, *, init_if_missing=False):
                    return [
                        {
                            "id": "fid-1", "drive_file_id": "fid-1", "name": "moss_sft.safetensors",
                            "filename": "moss_sft.safetensors", "kind": "diffusion_models",
                            "size": 1000, "modified_time": "2026-01-01",
                        }
                    ]

            with patch.object(main, "db", db), \
                 patch.object(main, "runtime", FakeRuntime("off", "")), \
                 patch.object(main, "drive", FakeDrive()), \
                 patch.object(main.auth, "check", return_value="session"):
                main.sync_locks.clear()
                # Endpoint change via emit resets active & syncing models to drive
                main.emit("runtime", {"state": "ready", "endpoint": "ep-2"})
                self.assertEqual(db.get("models", "m1")["status"], "drive")
                self.assertIsNone(db.get("models", "m1").get("gpu_path"))
                self.assertEqual(db.get("models", "m2")["status"], "drive")
                self.assertEqual(db.get("settings", "main")["last_gpu_endpoint"], "ep-2")

                # Re-mark ready, then emit off -> resets to drive
                db.save("models", {"id": "m1", "status": "ready", "gpu_path": "diffusion_models/moss_sft.safetensors"})
                main.emit("runtime", {"state": "off"})
                self.assertEqual(db.get("models", "m1")["status"], "drive")

                # Scan while runtime is off never preserves stale ready status and removes ghost row
                db.save("models", {"id": "m1", "status": "ready", "gpu_path": "diffusion_models/moss_sft.safetensors"})
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                    # GET /api/models also resets stale ready status when handle state is off
                    list_res = await client.get("/api/models")
                    self.assertEqual(list_res.status_code, 200)
                    self.assertEqual(next(r for r in list_res.json() if r["id"] == "m1")["status"], "drive")

                    db.save("models", {"id": "m1", "status": "ready", "gpu_path": "diffusion_models/moss_sft.safetensors"})
                    scan_res = await client.post("/api/models/scan")
                    self.assertEqual(scan_res.status_code, 200)
                    models_after = scan_res.json()
                    self.assertEqual(len(models_after), 1)
                    self.assertEqual(models_after[0]["status"], "drive")
                    self.assertIsNone(db.get("models", "ghost.safetensors"))

                    # While ready on the same endpoint, scan preserves ready, and POST /api/runtime/stop resets it
                    main.runtime.handle = {"state": "ready", "endpoint": "ep-2"}
                    db.save("models", {"id": "m1", "status": "ready", "gpu_path": "diffusion_models/moss_sft.safetensors"})
                    scan_ready = await client.post("/api/models/scan")
                    self.assertEqual(scan_ready.json()[0]["status"], "ready")

                    stop_res = await client.post("/api/runtime/stop")
                    self.assertEqual(stop_res.status_code, 200)
                    self.assertEqual(db.get("models", "m1")["status"], "drive")

                    # POST /api/runtime/reset also resets ready models
                    main.runtime.handle = {"state": "ready", "endpoint": "ep-2"}
                    db.save("models", {"id": "m1", "status": "ready", "gpu_path": "diffusion_models/moss_sft.safetensors"})
                    reset_res = await client.post("/api/runtime/reset")
                    self.assertEqual(reset_res.status_code, 200)
                    self.assertEqual(db.get("models", "m1")["status"], "drive")

    async def test_unindexed_workflow_fails_fast_without_ghost_card_and_preserves_progress_on_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Database(root / "studio.sqlite3")
            store = WorkflowStore(root)
            store.save({
                "id": "moss-unindexed",
                "name": "MOSS Missing Test",
                "workflow": {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "moss_image_sft_int8_convrot.safetensors", "weight_dtype": "default"}}
                },
            })
            sync_calls = []

            async def fake_sync(model, on_progress=None):
                sync_calls.append(model)
                return {"ok": True}

            t = Tasks(db, None, None, None, store, lambda *a: None, sync_model=fake_sync)
            row = await t.submit({"workflow_id": "moss-unindexed"})
            self.assertTrue(row["required_models"][0].get("unindexed"))

            info = {"UNETLoader": {"input": {"required": {"unet_name": ["COMBO", {"options": []}]}}}}
            with self.assertRaises(RuntimeError) as ctx:
                await t._sync(row, info)
            self.assertIn("DrawingStudio/models/diffusion_models/moss_image_sft_int8_convrot.safetensors", str(ctx.exception))
            self.assertIn("扫描新模型", str(ctx.exception))
            self.assertEqual(sync_calls, [])
            self.assertEqual(db.list("models"), [])

            # Direct main.sync_model & Comfy.sync_model reject synthetic/unindexed dicts without ghost DB writes
            class DummyComfyRuntime:
                handle = {"endpoint": "ep-1"}

            with patch.object(main, "db", db):
                with self.assertRaises(RuntimeError) as main_ctx:
                    await main.sync_model({"id": "ghost.safetensors", "filename": "ghost.safetensors", "kind": "loras"})
                self.assertIn("DrawingStudio/models/loras/ghost.safetensors", str(main_ctx.exception))
                self.assertEqual(db.list("models"), [])

            comfy = Comfy(DummyComfyRuntime())
            with self.assertRaises(AdapterError) as comfy_ctx:
                await comfy.sync_model({"id": "ghost.safetensors", "filename": "ghost.safetensors", "kind": "loras"}, None)
            self.assertNotIn("Drive文件ID无效", str(comfy_ctx.exception))
            self.assertIn("未关联 Google Drive 文件", str(comfy_ctx.exception))

            # After scanning/indexing the model, retrying _sync with the old row heals automatically
            db.save("models", {
                "id": "fid-moss", "drive_file_id": "fid-moss", "name": "moss_image_sft_int8_convrot.safetensors",
                "filename": "moss_image_sft_int8_convrot.safetensors", "kind": "diffusion_models", "status": "drive", "size": 5000,
            })
            await t._sync(row, info)
            self.assertEqual(len(sync_calls), 1)
            self.assertEqual(sync_calls[0]["drive_file_id"], "fid-moss")

            # When sync_model fails partway through (without bytes in error update), task keeps downloaded_bytes
            class PartialFailComfy:
                async def sync_model(self, m, drive, on_progress=None):
                    await on_progress({"stage": "downloading", "filename": "moss.safetensors", "downloaded_bytes": 4000, "total_bytes": 5000, "download_progress": 0.8})
                    await on_progress({"stage": "error"})
                    raise AdapterError("控制通道超时")

            t2 = Tasks(db, None, PartialFailComfy(), None, store, lambda *a: None)
            row2 = await t2.submit({"workflow_id": "moss-unindexed"})
            with self.assertRaises(AdapterError):
                await t2._sync(row2, info)
            saved_t2 = db.get("tasks", row2["id"])
            self.assertEqual(saved_t2["downloaded_bytes"], 4000)
            self.assertEqual(saved_t2["total_bytes"], 5000)
            self.assertAlmostEqual(saved_t2["download_progress"], 0.8)

    async def test_drive_scan_initializes_folders_when_missing(self):
        drive = Drive(lambda: {})
        folder_calls = 0

        async def fake_list(query):
            return []

        async def fake_folders():
            nonlocal folder_calls
            folder_calls += 1
            out = {"root": "root-id", "models": "models-id"}
            for i, k in enumerate(KINDS):
                out[k] = f"kind-{i}"
            return out

        drive._list = fake_list
        drive.folders = fake_folders
        self.assertEqual(await drive.scan(init_if_missing=False), [])
        self.assertEqual(folder_calls, 0)
        self.assertEqual(await drive.scan(init_if_missing=True), [])
        self.assertEqual(folder_calls, 1)

    def test_database_connect_closes_connection_on_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "close_check.sqlite3")
            db.save("models", {"id": "m1", "name": "ok"})
            self.assertEqual(db.get("models", "m1")["name"], "ok")
            with db.connect() as conn:
                val = conn.execute("SELECT 1").fetchone()[0]
                self.assertEqual(val, 1)
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
