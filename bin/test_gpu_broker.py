import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BIN_PATH = Path(__file__).with_name("gpu-broker")
loader = importlib.machinery.SourceFileLoader("gpu_broker", str(BIN_PATH))
spec = importlib.util.spec_from_loader("gpu_broker", loader)
gpu_broker = importlib.util.module_from_spec(spec)
sys.modules["gpu_broker"] = gpu_broker
loader.exec_module(gpu_broker)


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


def _http_json(method: str, url: str, payload: dict | None = None, headers: dict | None = None, raw_body: bytes | None = None):
    data = raw_body if raw_body is not None else (json.dumps(payload).encode("utf-8") if payload is not None else None)
    hdrs = dict(headers or {})
    if data is not None and "Content-Type" not in hdrs:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", errors="replace")
        finally:
            exc.close()
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"raw": body}
        return exc.code, parsed, dict(exc.headers)


class MockUpstreamServer:
    """Lightweight localhost HTTP upstream for 0-CU integration tests."""

    def __init__(self, handler_fn):
        self.handler_fn = handler_fn
        parent = self

        class _H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                return

            def _dispatch(self, method: str):
                length = int(self.headers.get("Content-Length", "0") or "0")
                body = self.rfile.read(length) if length > 0 else b""
                code, obj = parent.handler_fn(method, self.path, body, self.headers)
                raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._dispatch("GET")

            def do_POST(self):
                self._dispatch("POST")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class GpuBrokerUnitTest(unittest.TestCase):
    def test_leases_and_queuing(self):
        clk = FakeClock()
        stopped = []
        st = gpu_broker.BrokerState(
            session="grimoire-l4",
            upstream="http://127.0.0.1:18510",
            max_minutes=120.0,
            max_cu=50.0,
            block_seconds=600,
            idle_stop_secs=120,
            now_fn=clk,
            stop_fn=stopped.append,
        )
        st.loaded_models = ["qwen2.5-14b"]

        l1 = st.acquire_lease(owner="agent-a", model="qwen2.5-14b", ttl_secs=60)
        l2 = st.acquire_lease(owner="agent-b", model="gemma-4-26b", ttl_secs=300)
        self.assertEqual(l1.status, "active")
        self.assertEqual(l2.status, "queued")

        # Cannot idle-stop while leases exist
        clk.advance(30)
        self.assertFalse(st.check_idle_stop())
        self.assertEqual(stopped, [])

        # Heartbeat extends l1
        self.assertIsNotNone(st.heartbeat(l1.lease_id))
        clk.advance(40)
        self.assertEqual(st.prune_expired(), 0)

        # Release both -> idle stop triggers after idle_stop_secs
        self.assertTrue(st.release(l1.lease_id))
        self.assertTrue(st.release(l2.lease_id))
        clk.advance(119)
        self.assertFalse(st.check_idle_stop())
        clk.advance(2)
        self.assertTrue(st.check_idle_stop())
        self.assertEqual(stopped, ["grimoire-l4"])

    def test_stale_lease_reaping_and_implicit_dedup(self):
        clk = FakeClock()
        st = gpu_broker.BrokerState(
            session="grimoire-l4",
            upstream="http://127.0.0.1:18510",
            max_minutes=120.0,
            max_cu=50.0,
            block_seconds=60,
            idle_stop_secs=30,
            now_fn=clk,
            stop_fn=lambda _s: None,
        )
        st.loaded_models = ["qwen2.5-14b"]

        # Implicit retries for an unloaded model must deduplicate queued leases
        q1 = st.touch_implicit_lease("agent-q", model="gemma-4-26b", ttl_secs=40)
        q2 = st.touch_implicit_lease("agent-q", model="gemma-4-26b", ttl_secs=40)
        self.assertEqual(q1.status, "queued")
        self.assertEqual(q1.lease_id, q2.lease_id)
        self.assertEqual(len(st.leases), 1)

        # Expired active lease must be reaped before touch_implicit_lease checks
        a1 = st.acquire_lease(owner="agent-a", model="qwen2.5-14b", ttl_secs=20)
        clk.advance(25)
        a2 = st.touch_implicit_lease("agent-a", model="qwen2.5-14b", ttl_secs=20)
        self.assertNotEqual(a1.lease_id, a2.lease_id)
        self.assertGreaterEqual(st.expired_leases_reaped, 1)

        # Advance past all expirations -> all leases reaped
        clk.advance(100)
        reaped = st.prune_expired()
        self.assertEqual(reaped, 2)
        self.assertEqual(len(st.leases), 0)
        self.assertEqual(st.status_dict()["expired_leases_reaped"], 3)

    def test_idle_stop_concurrency_and_retry_on_failure(self):
        clk = FakeClock()
        calls = []
        fail_first = {"flag": True}

        def flaky_stop(session: str):
            calls.append(session)
            if fail_first["flag"]:
                fail_first["flag"] = False
                raise RuntimeError("transient colab stop error")

        st = gpu_broker.BrokerState(
            session="grimoire-l4",
            upstream="http://127.0.0.1:18510",
            max_minutes=120.0,
            max_cu=50.0,
            idle_stop_secs=60,
            now_fn=clk,
            stop_fn=flaky_stop,
        )
        clk.advance(65)
        # First attempt fails -> broker must NOT mark stopped so reaper can retry
        self.assertFalse(st.check_idle_stop())
        self.assertFalse(st.stopped)
        self.assertEqual(st.stop_attempts, 1)
        self.assertIn("transient colab stop error", st.last_stop_error or "")

        # Second attempt succeeds; concurrent calls must not double-stop
        results = []
        barrier = threading.Barrier(4)

        def worker():
            barrier.wait()
            results.append(st.check_idle_stop())

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(results.count(True), 1)
        self.assertTrue(st.stopped)
        self.assertEqual(calls, ["grimoire-l4", "grimoire-l4"])

        # Once stopped, new leases are rejected
        with self.assertRaises(RuntimeError):
            st.acquire_lease(owner="late-agent", model="qwen2.5-14b")

    def test_atomic_state_file_persistence(self):
        scratch_dir = BIN_PATH.parent.parent / "benchmarks" / ".tmp" / "test_gpu_broker_state"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir)
        scratch_dir.mkdir(parents=True, exist_ok=True)
        try:
            state_path = scratch_dir / "broker_state.json"
            clk = FakeClock()
            st = gpu_broker.BrokerState(
                session="grimoire-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=120.0,
                max_cu=50.0,
                now_fn=clk,
                stop_fn=lambda _s: None,
                state_file=str(state_path),
            )
            st.loaded_models = ["qwen2.5-14b"]
            lease = st.acquire_lease(owner="agent-a", model="qwen2.5-14b", ttl_secs=60)
            self.assertTrue(state_path.exists())
            snap = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(len(snap["active_leases"]), 1)
            self.assertEqual(snap["active_leases"][0]["lease_id"], lease.lease_id)
            # Ensure no leftover .tmp files
            self.assertEqual([p.name for p in scratch_dir.iterdir()], ["broker_state.json"])
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def test_parse_backend_spec_and_error_classification(self):
        cfg = gpu_broker.parse_backend_spec(
            "ollama=http://127.0.0.1:11434,kind=ollama,priority=3,max_concurrent=2"
        )
        self.assertEqual(cfg["name"], "ollama")
        self.assertEqual(cfg["kind"], "ollama")
        self.assertEqual(cfg["priority"], 3)
        self.assertEqual(cfg["max_concurrent"], 2)

        with self.assertRaises(ValueError):
            gpu_broker.parse_backend_spec("bad-spec-without-equals")

        kind, retryable, hint = gpu_broker.classify_upstream_error(
            None, status_code=503, body_text="POST /tun/m/assign failed: no GPU capacity"
        )
        self.assertEqual(kind, "colab_assign_503")
        self.assertTrue(retryable)
        self.assertIn("503", hint)

        kind_to, retryable_to, _ = gpu_broker.classify_upstream_error(TimeoutError("timed out"))
        self.assertEqual(kind_to, "upstream_timeout")
        self.assertTrue(retryable_to)

    def test_concurrent_lease_stress(self):
        clk = FakeClock()
        st = gpu_broker.BrokerState(
            session="grimoire-l4",
            upstream="http://127.0.0.1:18510",
            max_minutes=120.0,
            max_cu=50.0,
            now_fn=clk,
            stop_fn=lambda _s: None,
        )
        st.loaded_models = ["qwen2.5-14b"]
        errors = []

        def worker(idx: int):
            try:
                for i in range(25):
                    l = st.acquire_lease(owner=f"w-{idx}", model="qwen2.5-14b", ttl_secs=60)
                    st.heartbeat(l.lease_id)
                    st.status_dict()
                    self.assertTrue(st.release(l.lease_id))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(st.leases), 0)


class GpuBrokerHttpIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.colab_state = {"fail_health": False, "chat_failures_left": 0, "fail_mode": "503_assign"}
        self.ollama_state = {"fail_health": False}

        def colab_handler(method, path, body, headers):
            if path == "/v1/models":
                if self.colab_state["fail_health"]:
                    return 503, {"error": "/tun/m/assign unavailable: G4/H100 capacity exhausted"}
                return 200, {"data": [{"id": "qwen2.5-32b"}]}
            if path == "/v1/chat/completions":
                if self.colab_state["chat_failures_left"] > 0:
                    self.colab_state["chat_failures_left"] -= 1
                    if self.colab_state["fail_mode"] == "400":
                        return 400, {"error": "bad prompt schema"}
                    return 503, {"error": "/tun/m/assign 503 service unavailable"}
                req = json.loads(body.decode("utf-8"))
                return 200, {"backend": "colab", "model": req.get("model"), "choices": [{"message": {"content": "ok-colab"}}]}
            return 404, {"error": "not found"}

        def ollama_handler(method, path, body, headers):
            if self.ollama_state["fail_health"]:
                return 503, {"error": "ollama down"}
            if path == "/v1/models":
                # Exercise Ollama /api/tags fallback
                return 404, {"error": "no v1/models"}
            if path == "/api/tags":
                return 200, {"models": [{"name": "qwen2.5-coder:7b"}]}
            if path == "/v1/chat/completions":
                req = json.loads(body.decode("utf-8"))
                return 200, {"backend": "ollama", "model": req.get("model"), "choices": [{"message": {"content": "ok-ollama"}}]}
            return 404, {"error": "not found"}

        self.colab = MockUpstreamServer(colab_handler)
        self.ollama = MockUpstreamServer(ollama_handler)
        self.sleeps = []
        self.state = gpu_broker.BrokerState(
            session="exp14-l4",
            upstream=self.colab.url,
            max_minutes=120.0,
            max_cu=50.0,
            backends=[
                {
                    "name": "ollama",
                    "url": self.ollama.url,
                    "kind": "ollama",
                    "priority": 5,
                    "max_concurrent": 2,
                }
            ],
            retry_attempts=3,
            retry_backoff_secs=0.25,
            sleep_fn=self.sleeps.append,
            stop_fn=lambda _s: None,
        )
        self.state.refresh_loaded_models()
        self.broker = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gpu_broker.make_handler(self.state))
        self.broker_url = f"http://127.0.0.1:{self.broker.server_address[1]}"
        self.broker_thread = threading.Thread(target=self.broker.serve_forever, daemon=True)
        self.broker_thread.start()

    def tearDown(self):
        self.broker.shutdown()
        self.broker.server_close()
        self.colab.close()
        self.ollama.close()

    def test_multi_backend_routing_and_health_diagnostics(self):
        code, health, _ = _http_json("GET", f"{self.broker_url}/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(set(health["models"]), {"qwen2.5-32b", "qwen2.5-coder:7b"})
        self.assertEqual(set(health["healthy_backends"]), {"primary", "ollama"})

        # Route 32b to primary (Colab) and 7b to local Ollama
        c1, r1, h1 = _http_json(
            "POST",
            f"{self.broker_url}/v1/chat/completions",
            {"model": "qwen2.5-32b", "messages": []},
            headers={"X-Gpu-Owner": "exp14"},
        )
        self.assertEqual(c1, 200)
        self.assertEqual(r1["backend"], "colab")
        self.assertEqual(h1.get("X-Gpu-Backend"), "primary")

        c2, r2, h2 = _http_json(
            "POST",
            f"{self.broker_url}/v1/chat/completions",
            {"model": "qwen2.5-coder:7b", "messages": []},
            headers={"X-Gpu-Owner": "exp18"},
        )
        self.assertEqual(c2, 200)
        self.assertEqual(r2["backend"], "ollama")
        self.assertEqual(h2.get("X-Gpu-Backend"), "ollama")

        # Unloaded model queues with 503
        c3, r3, _ = _http_json(
            "POST",
            f"{self.broker_url}/v1/chat/completions",
            {"model": "gemma-4-26b", "messages": []},
            headers={"X-Gpu-Owner": "exp-future"},
        )
        self.assertEqual(c3, 503)
        self.assertEqual(r3["error_kind"], "model_queued")

        # Colab fails with /tun/m/assign 503 -> /health stays 200 (ollama healthy) but surfaces colab_assign_503
        self.colab_state["fail_health"] = True
        ch, h_degraded, _ = _http_json("GET", f"{self.broker_url}/health")
        self.assertEqual(ch, 200)
        self.assertEqual(h_degraded["healthy_backends"], ["ollama"])
        self.assertEqual(h_degraded["unhealthy_backends"][0]["error_kind"], "colab_assign_503")

        # Both backends fail -> /health MUST return 503 (never stale 200!)
        self.ollama_state["fail_health"] = True
        ch2, h_down, _ = _http_json("GET", f"{self.broker_url}/health")
        self.assertEqual(ch2, 503)
        self.assertFalse(h_down["ok"])

    def test_retry_backoff_and_colab_503_diagnostics(self):
        # Transient 2x 503 -> succeeds on 3rd attempt with exponential backoff
        self.colab_state["chat_failures_left"] = 2
        self.colab_state["fail_mode"] = "503_assign"
        code, body, hdrs = _http_json(
            "POST",
            f"{self.broker_url}/v1/chat/completions",
            {"model": "qwen2.5-32b", "messages": []},
            headers={"X-Gpu-Owner": "exp14"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["backend"], "colab")
        self.assertEqual(hdrs.get("X-Gpu-Attempts"), "3")
        self.assertEqual(self.sleeps, [0.25, 0.5])

        # Persistent 503 -> exhausts retries and returns structured colab_assign_503 diagnostic
        self.sleeps.clear()
        self.colab_state["chat_failures_left"] = 5
        code2, err2, _ = _http_json(
            "POST",
            f"{self.broker_url}/v1/chat/completions",
            {"model": "qwen2.5-32b", "messages": []},
            headers={"X-Gpu-Owner": "exp14"},
        )
        self.assertEqual(code2, 503)
        self.assertEqual(err2["error_kind"], "colab_assign_503")
        self.assertEqual(err2["attempts"], 3)
        self.assertTrue(err2["retryable"])
        self.assertIn("503", err2["hint"])

        # Non-retryable 400 -> passes through immediately without retrying
        self.sleeps.clear()
        self.colab_state["chat_failures_left"] = 1
        self.colab_state["fail_mode"] = "400"
        self.state.refresh_loaded_models()
        code3, err3, hdrs3 = _http_json(
            "POST",
            f"{self.broker_url}/v1/chat/completions",
            {"model": "qwen2.5-32b", "messages": []},
            headers={"X-Gpu-Owner": "exp14"},
        )
        self.assertEqual(code3, 400)
        self.assertEqual(err3["error"], "bad prompt schema")
        self.assertEqual(hdrs3.get("X-Gpu-Attempts"), "1")
        self.assertEqual(self.sleeps, [])

        # /status exposes telemetry counters and recent_errors
        cs, status, _ = _http_json("GET", f"{self.broker_url}/status")
        self.assertEqual(cs, 200)
        self.assertGreaterEqual(status["total_retries"], 4)
        self.assertGreaterEqual(status["total_errors"], 2)
        self.assertTrue(any(e["error_kind"] == "colab_assign_503" for e in status["recent_errors"]))

    def test_malformed_http_inputs_return_400(self):
        c1, r1, _ = _http_json("POST", f"{self.broker_url}/lease", raw_body=b"{not-json")
        self.assertEqual(c1, 400)
        self.assertIn("invalid JSON", r1["error"])

        c2, r2, _ = _http_json("POST", f"{self.broker_url}/lease", {"owner": "a", "ttl_secs": -10})
        self.assertEqual(c2, 400)
        self.assertIn("ttl_secs", r2["error"])

        c3, r3, _ = _http_json("POST", f"{self.broker_url}/lease", {"owner": "a", "backend": "nonexistent"})
        self.assertEqual(c3, 400)
        self.assertIn("unknown backend", r3["error"])

        c4, r4, _ = _http_json("DELETE", f"{self.broker_url}/lease/")
        self.assertEqual(c4, 400)


class GpuBrokerLimitsAndGuardsTest(unittest.TestCase):
    def _run_serve_cli(self, extra_args: list[str], env: dict[str, str] | None = None, timeout: float = 10.0):
        cmd = [sys.executable, "-I", "-B", str(BIN_PATH), "serve", *extra_args]
        run_env = dict(os.environ)
        if env:
            run_env.update(env)
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=run_env,
        )

    def test_serve_refuses_missing_or_invalid_budget_and_time_flags(self):
        # Missing both --max-minutes and --max-cu
        res = self._run_serve_cli(["--session", "exp61-qwen3-l4"])
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("--max-minutes", res.stderr)
        self.assertIn("--max-cu", res.stderr)

        # Missing --max-cu
        res2 = self._run_serve_cli(["--session", "exp61-qwen3-l4", "--max-minutes", "30"])
        self.assertNotEqual(res2.returncode, 0)
        self.assertIn("--max-cu", res2.stderr)

        # Missing --max-minutes
        res3 = self._run_serve_cli(["--session", "exp61-qwen3-l4", "--max-cu", "5"])
        self.assertNotEqual(res3.returncode, 0)
        self.assertIn("--max-minutes", res3.stderr)

        # Zero / negative / non-finite / invalid GPU / conflicting idle flags
        bad_cases = [
            ["--session", "test-l4", "--max-minutes", "0", "--max-cu", "5"],
            ["--session", "test-l4", "--max-minutes", "-10", "--max-cu", "5"],
            ["--session", "test-l4", "--max-minutes", "10", "--max-cu", "0"],
            ["--session", "test-l4", "--max-minutes", "10", "--max-cu", "-2"],
            ["--session", "test-l4", "--max-minutes", "10", "--max-cu", "nan"],
            ["--session", "test-l4", "--max-minutes", "10", "--max-cu", "5", "--idle-minutes", "0"],
            ["--session", "test-l4", "--max-minutes", "10", "--max-cu", "5", "--idle-stop-secs", "0"],
            [
                "--session", "test-l4", "--max-minutes", "10", "--max-cu", "5",
                "--idle-minutes", "15", "--idle-stop-secs", "600",
            ],
            ["--session", "test-l4", "--max-minutes", "10", "--max-cu", "5", "--gpu", "v100"],
            ["--session", "test-l4", "--max-minutes", "10", "--max-cu", "5", "--cu-per-hour", "0"],
        ]
        for argv in bad_cases:
            r = self._run_serve_cli(argv)
            self.assertNotEqual(r.returncode, 0, f"expected refusal for {argv}")

    def test_gpu_rate_resolution_and_state_file_tracking(self):
        self.assertEqual(gpu_broker.resolve_gpu_rate("exp61-qwen3-l4")[:2], ("l4", 4.82))
        self.assertEqual(gpu_broker.resolve_gpu_rate("exp59-a100")[:2], ("a100", 11.77))
        self.assertEqual(gpu_broker.resolve_gpu_rate("smoke_t4")[:2], ("t4", 1.76))
        self.assertEqual(gpu_broker.resolve_gpu_rate("mystery-session")[:2], ("g4", 12.35))
        self.assertEqual(gpu_broker.resolve_gpu_rate("mystery-session", gpu="T4")[:2], ("t4", 1.76))
        self.assertEqual(
            gpu_broker.resolve_gpu_rate("mystery-session", cu_per_hour=2.73)[:2],
            ("custom", 2.73),
        )

        scratch_dir = BIN_PATH.parent.parent / "benchmarks" / ".tmp" / "test_gpu_broker_budget_state"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir)
        scratch_dir.mkdir(parents=True, exist_ok=True)
        try:
            state_path = scratch_dir / "state.json"
            clk = FakeClock(2000.0)
            st = gpu_broker.BrokerState(
                session="exp61-qwen3-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=60.0,
                max_cu=10.0,
                idle_minutes=15.0,
                now_fn=clk,
                stop_fn=lambda _s: None,
                log_fn=lambda _m: None,
                state_file=str(state_path),
            )
            clk.advance(1800.0)  # 30 min = 0.5 hr -> 2.41 CU on L4 (4.82 CU/hr)
            st.persist_state()
            snap = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(snap["gpu"], "l4")
            self.assertAlmostEqual(snap["cu_per_hour"], 4.82, places=3)
            self.assertAlmostEqual(snap["elapsed_minutes"], 30.0, places=3)
            self.assertAlmostEqual(snap["estimated_cu"], 2.41, places=4)
            self.assertAlmostEqual(snap["time_remaining_minutes"], 30.0, places=3)
            self.assertAlmostEqual(snap["cu_remaining"], 7.59, places=4)
            self.assertEqual(snap["max_minutes"], 60.0)
            self.assertEqual(snap["max_cu"], 10.0)
            self.assertEqual(snap["idle_minutes"], 15.0)
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def test_time_limit_80pct_warning_and_exhaustion(self):
        clk = FakeClock(1000.0)
        stopped: list[str] = []
        logs: list[str] = []
        st = gpu_broker.BrokerState(
            session="exp61-qwen3-l4",
            upstream="http://127.0.0.1:18510",
            max_minutes=10.0,
            max_cu=100.0,
            idle_minutes=30.0,
            now_fn=clk,
            stop_fn=stopped.append,
            log_fn=logs.append,
        )
        st.loaded_models = ["qwen3-8b"]
        # Active lease must NOT block hard time cap
        st.acquire_lease(owner="tycho", model="qwen3-8b", ttl_secs=900)

        # 7.9 min -> no warning, still running
        clk.advance(7.9 * 60.0)
        self.assertIsNone(st.check_limits())
        self.assertEqual(logs, [])
        self.assertEqual(stopped, [])

        # 8.0 min -> 80% warning emitted once
        clk.advance(0.1 * 60.0)
        self.assertIsNone(st.check_limits())
        self.assertEqual(len(logs), 1)
        self.assertIn("80% of time limit", logs[0])
        self.assertIn("time_80pct", st.status_dict()["warnings_emitted"])

        # 8.5 min -> warning not duplicated
        clk.advance(0.5 * 60.0)
        self.assertIsNone(st.check_limits())
        self.assertEqual(len(logs), 1)

        # 10.0 min -> hard time limit triggers release even with active lease
        clk.advance(1.5 * 60.0)
        self.assertEqual(st.check_limits(), "time_limit")
        self.assertTrue(st.stopped)
        self.assertEqual(st.stop_reason, "time_limit")
        self.assertEqual(stopped, ["exp61-qwen3-l4"])

        # Subsequent lease refused
        with self.assertRaises(RuntimeError) as ctx:
            st.acquire_lease(owner="late", model="qwen3-8b")
        self.assertIn("time_limit", str(ctx.exception))

    def test_budget_limit_80pct_warning_and_exhaustion(self):
        clk = FakeClock(1000.0)
        stopped: list[str] = []
        logs: list[str] = []
        # A100 @ 11.77 CU/hr -> 2.0 CU is 2.0 / 11.77 * 3600 = 611.7247s (~10.195 min)
        st = gpu_broker.BrokerState(
            session="overnight-a100",
            upstream="http://127.0.0.1:18510",
            max_minutes=180.0,
            max_cu=2.0,
            gpu="a100",
            idle_minutes=60.0,
            now_fn=clk,
            stop_fn=stopped.append,
            log_fn=logs.append,
        )
        budget_secs = (2.0 / 11.77) * 3600.0

        # 79% of CU budget -> no warning
        clk.advance(budget_secs * 0.79)
        self.assertIsNone(st.check_limits())
        self.assertEqual(logs, [])

        # 81% of CU budget -> 80% warning emitted once
        clk.advance(budget_secs * 0.02)
        self.assertIsNone(st.check_limits())
        self.assertEqual(len(logs), 1)
        self.assertIn("80% of CU budget", logs[0])
        self.assertIn("budget_80pct", st.status_dict()["warnings_emitted"])

        # 100.1% of CU budget -> budget limit releases session
        clk.advance(budget_secs * 0.191)
        self.assertEqual(st.check_limits(), "budget_limit")
        self.assertTrue(st.stopped)
        self.assertEqual(st.stop_reason, "budget_limit")
        self.assertEqual(stopped, ["overnight-a100"])

    def test_idle_minutes_releases_when_no_request_proxied(self):
        clk = FakeClock(1000.0)
        stopped: list[str] = []
        logs: list[str] = []

        def ok_handler(method, path, body, headers):
            if path == "/v1/models":
                return 200, {"data": [{"id": "qwen3-8b"}]}
            if path == "/v1/chat/completions":
                return 200, {"choices": [{"message": {"content": "ok"}}]}
            return 404, {"error": "not found"}

        upstream = MockUpstreamServer(ok_handler)
        st = gpu_broker.BrokerState(
            session="idle-test-l4",
            upstream=upstream.url,
            max_minutes=120.0,
            max_cu=50.0,
            idle_minutes=15.0,
            now_fn=clk,
            stop_fn=stopped.append,
            log_fn=logs.append,
        )
        st.refresh_loaded_models()
        broker = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gpu_broker.make_handler(st))
        broker_url = f"http://127.0.0.1:{broker.server_address[1]}"
        t = threading.Thread(target=broker.serve_forever, daemon=True)
        t.start()
        try:
            # Acquiring a lease alone does NOT count as a proxied request
            lease = st.acquire_lease(owner="holder", model="qwen3-8b", ttl_secs=1800)
            clk.advance(10 * 60.0)
            self.assertIsNone(st.check_limits())

            # Proxying a real request resets last_proxy_at
            code, _, _ = _http_json(
                "POST",
                f"{broker_url}/v1/chat/completions",
                {"model": "qwen3-8b", "messages": []},
                headers={"X-Gpu-Owner": "holder"},
            )
            self.assertEqual(code, 200)

            # 14 min after proxy -> still alive
            clk.advance(14 * 60.0)
            st.heartbeat(lease.lease_id)  # heartbeat does NOT reset proxy idle timer
            self.assertIsNone(st.check_limits())
            self.assertEqual(stopped, [])

            # 15.1 min after proxy -> idle_limit releases session even though lease is active
            clk.advance(1.1 * 60.0)
            self.assertEqual(st.check_limits(), "idle_limit")
            self.assertTrue(st.stopped)
            self.assertEqual(st.stop_reason, "idle_limit")
            self.assertEqual(stopped, ["idle-test-l4"])

            # Further HTTP proxy requests are refused with 503
            c_after, r_after, _ = _http_json(
                "POST",
                f"{broker_url}/v1/chat/completions",
                {"model": "qwen3-8b", "messages": []},
            )
            self.assertEqual(c_after, 503)
            self.assertEqual(r_after["stop_reason"], "idle_limit")
        finally:
            broker.shutdown()
            broker.server_close()
            upstream.close()

    def test_http_request_immediately_refuses_and_releases_on_budget_exhaustion(self):
        clk = FakeClock(5000.0)
        stopped: list[str] = []
        upstream_hits = {"count": 0}

        def ok_handler(method, path, body, headers):
            if path == "/v1/models":
                return 200, {"data": [{"id": "qwen3-8b"}]}
            if path == "/v1/chat/completions":
                upstream_hits["count"] += 1
                return 200, {"choices": [{"message": {"content": "ok"}}]}
            return 404, {"error": "not found"}

        upstream = MockUpstreamServer(ok_handler)
        st = gpu_broker.BrokerState(
            session="sync-cap-l4",
            upstream=upstream.url,
            max_minutes=120.0,
            max_cu=1.0,
            gpu="l4",
            idle_minutes=30.0,
            now_fn=clk,
            stop_fn=stopped.append,
            log_fn=lambda _m: None,
        )
        st.refresh_loaded_models()
        broker = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gpu_broker.make_handler(st))
        broker_url = f"http://127.0.0.1:{broker.server_address[1]}"
        t = threading.Thread(target=broker.serve_forever, daemon=True)
        t.start()
        try:
            # Advance past 1.0 CU on L4 (4.82 CU/hr -> ~747s) without running reaper
            clk.advance(800.0)
            code, body, _ = _http_json(
                "POST",
                f"{broker_url}/v1/chat/completions",
                {"model": "qwen3-8b", "messages": []},
            )
            self.assertEqual(code, 503)
            self.assertEqual(body["error_kind"], "limit_exceeded")
            self.assertEqual(body["stop_reason"], "budget_limit")
            self.assertEqual(upstream_hits["count"], 0)
            self.assertEqual(stopped, ["sync-cap-l4"])
            self.assertTrue(st.stopped)
        finally:
            broker.shutdown()
            broker.server_close()
            upstream.close()

    def test_cli_serve_exits_nonzero_and_calls_colab_stop_on_time_limit(self):
        scratch_dir = BIN_PATH.parent.parent / "benchmarks" / ".tmp" / "test_gpu_broker_cli"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir)
        scratch_dir.mkdir(parents=True, exist_ok=True)
        try:
            colab_log = scratch_dir / "colab_calls.log"
            fake_colab = scratch_dir / "fake-colab"
            fake_colab.write_text(
                f"#!/bin/sh\necho \"$@\" >> \"{colab_log}\"\nexit 0\n",
                encoding="utf-8",
            )
            fake_colab.chmod(fake_colab.stat().st_mode | stat.S_IXUSR)

            state_path = scratch_dir / "state.json"
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]

            # 0.008 min = 0.48s wall time cap -> fast deterministic CLI exit
            res = self._run_serve_cli(
                [
                    "--session", "cli-test-l4",
                    "--max-minutes", "0.008",
                    "--max-cu", "10",
                    "--idle-minutes", "5",
                    "--port", str(port),
                    "--state-file", str(state_path),
                ],
                env={"COLAB_BIN": str(fake_colab)},
                timeout=10.0,
            )
            self.assertEqual(res.returncode, 1, f"stderr={res.stderr!r} stdout={res.stdout!r}")
            self.assertIn("time_limit", res.stderr)
            self.assertIn("80% of time limit", res.stderr)
            self.assertTrue(colab_log.exists(), "fake colab CLI was not invoked")
            self.assertEqual(colab_log.read_text(encoding="utf-8").strip(), "stop -s cli-test-l4")

            snap = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(snap["stop_reason"], "time_limit")
            self.assertTrue(snap["stopped"])
            self.assertGreaterEqual(snap["elapsed_minutes"], 0.008)
            self.assertGreater(snap["estimated_cu"], 0.0)
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def test_restart_carries_forward_elapsed_spend_and_idle_and_uses_boottime(self):
        # Verify default_clock uses CLOCK_BOOTTIME when available
        self.assertIs(gpu_broker.BrokerState.__init__.__kwdefaults__["now_fn"], gpu_broker.default_clock)
        if hasattr(time, "CLOCK_BOOTTIME"):
            t_boot = time.clock_gettime(time.CLOCK_BOOTTIME)
            self.assertAlmostEqual(gpu_broker.default_clock(), t_boot, delta=1.0)

        scratch_dir = BIN_PATH.parent.parent / "benchmarks" / ".tmp" / "test_gpu_broker_resume"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir)
        scratch_dir.mkdir(parents=True, exist_ok=True)
        try:
            state_path = scratch_dir / "state.json"
            clk1 = FakeClock(1000.0)
            wall1 = FakeClock(1700000000.0)
            st1 = gpu_broker.BrokerState(
                session="resume-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=60.0,
                max_cu=10.0,
                idle_minutes=15.0,
                now_fn=clk1,
                wall_now_fn=wall1,
                stop_fn=lambda _s: None,
                log_fn=lambda _m: None,
                state_file=str(state_path),
            )
            clk1.advance(20 * 60.0)  # 20 min elapsed, 20 min proxy idle
            wall1.advance(20 * 60.0)
            st1.last_proxy_at = clk1() - (5 * 60.0)  # 5 min proxy idle at save
            st1.persist_state()

            # Restart 5 wall-clock minutes later on the SAME session
            clk2 = FakeClock(50.0)  # fresh monotonic clock
            wall2 = FakeClock(wall1() + 5 * 60.0)
            stopped: list[str] = []
            st2 = gpu_broker.BrokerState(
                session="resume-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=60.0,
                max_cu=10.0,
                idle_minutes=15.0,
                now_fn=clk2,
                wall_now_fn=wall2,
                stop_fn=stopped.append,
                log_fn=lambda _m: None,
                state_file=str(state_path),
            )
            snap2 = st2.status_dict()
            # 20 min prior + 5 min downtime gap = 25 min elapsed
            self.assertAlmostEqual(snap2["elapsed_minutes"], 25.0, places=2)
            # 25 min on L4 (4.82 CU/hr) = 2.0083 CU
            self.assertAlmostEqual(snap2["estimated_cu"], (25.0 / 60.0) * 4.82, places=3)
            # 5 min prior idle + 5 min gap = 10 min proxy idle -> 5.1 more min triggers idle_limit
            self.assertAlmostEqual(snap2["proxy_idle_secs"], 600.0, delta=1.0)
            clk2.advance(5.1 * 60.0)
            self.assertEqual(st2.check_limits(), "idle_limit")
            self.assertEqual(stopped, ["resume-l4"])

            # Different session name must NOT inherit prior session's spend
            st_other = gpu_broker.BrokerState(
                session="brand-new-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=60.0,
                max_cu=10.0,
                idle_minutes=15.0,
                now_fn=FakeClock(10.0),
                wall_now_fn=wall2,
                stop_fn=lambda _s: None,
                log_fn=lambda _m: None,
                state_file=str(state_path),
            )
            self.assertAlmostEqual(st_other.status_dict()["elapsed_minutes"], 0.0, places=3)
            self.assertAlmostEqual(st_other.status_dict()["estimated_cu"], 0.0, places=4)
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def test_state_file_write_error_does_not_crash_reaper_or_stop(self):
        scratch_dir = BIN_PATH.parent.parent / "benchmarks" / ".tmp" / "test_gpu_broker_write_err"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir)
        scratch_dir.mkdir(parents=True, exist_ok=True)
        try:
            # Point state_file at an existing directory so os.replace fails with IsADirectoryError
            bad_state_dir = scratch_dir / "is_a_dir"
            bad_state_dir.mkdir()
            clk = FakeClock(1000.0)
            stopped: list[str] = []
            logs: list[str] = []
            st = gpu_broker.BrokerState(
                session="write-err-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=5.0,
                max_cu=10.0,
                now_fn=clk,
                stop_fn=stopped.append,
                log_fn=logs.append,
                state_file=str(bad_state_dir),
            )
            self.assertFalse(st.persist_state())
            self.assertTrue(any("failed to persist state file" in m for m in logs))

            # Hard cap still triggers and stops Colab cleanly despite persist_state failure
            clk.advance(5.1 * 60.0)
            self.assertEqual(st.check_limits(), "time_limit")
            self.assertTrue(st.stopped)
            self.assertEqual(stopped, ["write-err-l4"])
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def test_sigterm_stops_colab_before_exit(self):
        scratch_dir = BIN_PATH.parent.parent / "benchmarks" / ".tmp" / "test_gpu_broker_sigterm"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir)
        scratch_dir.mkdir(parents=True, exist_ok=True)
        try:
            colab_log = scratch_dir / "colab_calls.log"
            fake_colab = scratch_dir / "fake-colab"
            fake_colab.write_text(
                f"#!/bin/sh\necho \"$@\" >> \"{colab_log}\"\nexit 0\n",
                encoding="utf-8",
            )
            fake_colab.chmod(fake_colab.stat().st_mode | stat.S_IXUSR)

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]

            env = dict(os.environ)
            env["COLAB_BIN"] = str(fake_colab)
            proc = subprocess.Popen(
                [
                    sys.executable, "-I", "-B", str(BIN_PATH), "serve",
                    "--session", "sigterm-test-l4",
                    "--max-minutes", "60",
                    "--max-cu", "10",
                    "--idle-minutes", "15",
                    "--port", str(port),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            try:
                # Wait until broker prints its listening banner
                deadline = time.monotonic() + 5.0
                listening = False
                while time.monotonic() < deadline:
                    line = proc.stdout.readline()
                    if "listening on" in line:
                        listening = True
                        break
                    if proc.poll() is not None:
                        break
                self.assertTrue(listening, "broker did not start listening")
                proc.send_signal(signal.SIGTERM)
                _, stderr = proc.communicate(timeout=10.0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5.0)

            self.assertEqual(proc.returncode, 0, f"stderr={stderr!r}")
            self.assertTrue(colab_log.exists(), "fake colab CLI was not invoked on SIGTERM")
            self.assertEqual(colab_log.read_text(encoding="utf-8").strip(), "stop -s sigterm-test-l4")
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def test_queued_and_retried_requests_recheck_caps_even_after_failed_stop(self):
        # Part A: Queued request behind max_concurrent=1 must get 503 if cap hits while waiting
        clk = FakeClock(1000.0)
        gate_in_flight = threading.Event()
        release_first = threading.Event()
        upstream_calls = {"count": 0}

        def slow_handler(method, path, body, headers):
            if path == "/v1/models":
                return 200, {"data": [{"id": "qwen3-8b"}]}
            if path == "/v1/chat/completions":
                upstream_calls["count"] += 1
                if upstream_calls["count"] == 1:
                    gate_in_flight.set()
                    release_first.wait(timeout=5.0)
                return 200, {"choices": [{"message": {"content": "ok"}}]}
            return 404, {"error": "not found"}

        def always_fail_stop(_session: str):
            raise RuntimeError("colab stop network failure")

        upstream = MockUpstreamServer(slow_handler)
        st = gpu_broker.BrokerState(
            session="queue-cap-l4",
            upstream=upstream.url,
            max_minutes=10.0,
            max_cu=100.0,
            idle_minutes=30.0,
            max_concurrent=1,
            now_fn=clk,
            stop_fn=always_fail_stop,
            log_fn=lambda _m: None,
        )
        st.refresh_loaded_models()
        broker = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gpu_broker.make_handler(st))
        broker_url = f"http://127.0.0.1:{broker.server_address[1]}"
        t = threading.Thread(target=broker.serve_forever, daemon=True)
        t.start()
        try:
            r1_box: dict = {}
            r2_box: dict = {}

            def send_req(box):
                c, b, _ = _http_json(
                    "POST",
                    f"{broker_url}/v1/chat/completions",
                    {"model": "qwen3-8b", "messages": []},
                )
                box["code"] = c
                box["body"] = b

            t1 = threading.Thread(target=send_req, args=(r1_box,))
            t1.start()
            self.assertTrue(gate_in_flight.wait(timeout=5.0))

            # Queue request 2 behind semaphore while request 1 holds slot
            t2 = threading.Thread(target=send_req, args=(r2_box,))
            t2.start()
            time.sleep(0.15)  # allow request 2 to block on semaphore

            # Exceed hard time cap and fail stop_fn while request 2 is queued
            clk.advance(11 * 60.0)
            self.assertIsNone(st.check_limits())  # stop_fn fails -> returns None, but _stop_attempted is sticky
            self.assertFalse(st.stopped)

            release_first.set()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

            self.assertEqual(r1_box["code"], 200)
            self.assertEqual(r2_box["code"], 503)
            self.assertEqual(r2_box["body"]["error_kind"], "limit_exceeded")
            self.assertEqual(upstream_calls["count"], 1, "queued request must not reach upstream after cap")
        finally:
            release_first.set()
            broker.shutdown()
            broker.server_close()
            upstream.close()

        # Part B: Retry backoff must recheck caps before attempt 2
        clk_r = FakeClock(2000.0)
        retry_hits = {"count": 0}

        def flaky_handler(method, path, body, headers):
            if path == "/v1/models":
                return 200, {"data": [{"id": "qwen3-8b"}]}
            if path == "/v1/chat/completions":
                retry_hits["count"] += 1
                if retry_hits["count"] == 1:
                    return 503, {"error": "transient 503"}
                return 200, {"choices": [{"message": {"content": "should-not-run"}}]}
            return 404, {"error": "not found"}

        def advance_on_sleep(_dt):
            clk_r.advance(11 * 60.0)

        upstream_r = MockUpstreamServer(flaky_handler)
        st_r = gpu_broker.BrokerState(
            session="retry-cap-l4",
            upstream=upstream_r.url,
            max_minutes=10.0,
            max_cu=100.0,
            idle_minutes=30.0,
            retry_attempts=3,
            retry_backoff_secs=0.1,
            now_fn=clk_r,
            sleep_fn=advance_on_sleep,
            stop_fn=always_fail_stop,
            log_fn=lambda _m: None,
        )
        st_r.refresh_loaded_models()
        broker_r = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gpu_broker.make_handler(st_r))
        broker_r_url = f"http://127.0.0.1:{broker_r.server_address[1]}"
        tr = threading.Thread(target=broker_r.serve_forever, daemon=True)
        tr.start()
        try:
            c, b, _ = _http_json(
                "POST",
                f"{broker_r_url}/v1/chat/completions",
                {"model": "qwen3-8b", "messages": []},
            )
            self.assertEqual(c, 503)
            self.assertEqual(b["error_kind"], "limit_exceeded")
            self.assertEqual(retry_hits["count"], 1, "retry must not forward after cap hit during backoff")
        finally:
            broker_r.shutdown()
            broker_r.server_close()
            upstream_r.close()

    def test_colab_stop_timeout_and_failed_idle_stop_refuses_work_and_retries(self):
        # Part A: _default_stop enforces stop_timeout
        scratch_dir = BIN_PATH.parent.parent / "benchmarks" / ".tmp" / "test_gpu_broker_stop_timeout"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir)
        scratch_dir.mkdir(parents=True, exist_ok=True)
        try:
            slow_colab = scratch_dir / "slow-colab"
            slow_colab.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
            slow_colab.chmod(slow_colab.stat().st_mode | stat.S_IXUSR)

            old_env = os.environ.get("COLAB_BIN")
            os.environ["COLAB_BIN"] = str(slow_colab)
            try:
                st_to = gpu_broker.BrokerState(
                    session="timeout-l4",
                    upstream="http://127.0.0.1:18510",
                    max_minutes=10.0,
                    max_cu=5.0,
                    stop_timeout=0.2,
                    log_fn=lambda _m: None,
                )
                with self.assertRaises(RuntimeError) as ctx:
                    st_to._default_stop("timeout-l4")
                self.assertIn("timed out", str(ctx.exception))
            finally:
                if old_env is None:
                    os.environ.pop("COLAB_BIN", None)
                else:
                    os.environ["COLAB_BIN"] = old_env
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

        # Part B: After a failed idle stop, new work is refused and stop keeps retrying with logging
        clk = FakeClock(1000.0)
        attempts = {"n": 0}
        logs: list[str] = []

        def flaky_stop(_session: str):
            attempts["n"] += 1
            if attempts["n"] < 2:
                raise RuntimeError("transient stop failure")

        st = gpu_broker.BrokerState(
            session="idle-retry-l4",
            upstream="http://127.0.0.1:18510",
            max_minutes=120.0,
            max_cu=50.0,
            idle_minutes=15.0,
            now_fn=clk,
            stop_fn=flaky_stop,
            log_fn=logs.append,
        )
        st.loaded_models = ["qwen3-8b"]
        clk.advance(16 * 60.0)

        # First idle stop fails -> broker MUST refuse new leases/requests so idle timer cannot reset
        self.assertIsNone(st.check_limits())
        self.assertFalse(st.stopped)
        self.assertEqual(attempts["n"], 1)
        with self.assertRaises(RuntimeError):
            st.acquire_lease(owner="late-caller", model="qwen3-8b")
        with self.assertRaises(RuntimeError):
            st.touch_implicit_lease("late-caller", model="qwen3-8b")

        # Next check_limits retries and succeeds with retry log message
        self.assertEqual(st.check_limits(), "idle_limit")
        self.assertTrue(st.stopped)
        self.assertEqual(attempts["n"], 2)
        self.assertTrue(any("retrying release" in m for m in logs))

    def test_extra_colab_backends_refused_and_library_requires_caps_and_g4_fallback(self):
        # Extra kind=colab backend refused in parse_backend_spec, BrokerState, and CLI
        with self.assertRaises(ValueError):
            gpu_broker.parse_backend_spec("second=http://127.0.0.1:18511,kind=colab")
        with self.assertRaises(ValueError):
            gpu_broker.BrokerState(
                session="primary-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=60.0,
                max_cu=10.0,
                backends=[{"name": "second", "url": "http://127.0.0.1:18511", "kind": "colab"}],
                stop_fn=lambda _s: None,
            )
        cli_res = self._run_serve_cli([
            "--session", "primary-l4",
            "--max-minutes", "60",
            "--max-cu", "10",
            "--backend", "second=http://127.0.0.1:18511,kind=colab",
        ])
        self.assertNotEqual(cli_res.returncode, 0)
        self.assertIn("kind=colab", cli_res.stderr)

        # Unlabeled GPU falls back to highest known rate (G4 = 12.35 CU/hr)
        max_rate = max(gpu_broker.COLAB_GPU_CU_PER_HOUR.values())
        gpu_name, rate, _ = gpu_broker.resolve_gpu_rate("unlabeled-session")
        self.assertEqual(rate, max_rate)
        self.assertEqual(gpu_name, gpu_broker.DEFAULT_UNKNOWN_GPU)
        self.assertEqual(rate, 12.35)

        # Embedded/library BrokerState requires max_minutes and max_cu
        with self.assertRaises(TypeError):
            gpu_broker.BrokerState(session="lib-l4", upstream="http://127.0.0.1:18510")  # type: ignore[call-arg]
        with self.assertRaises(ValueError):
            gpu_broker.BrokerState(
                session="lib-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=0,
                max_cu=5.0,
            )
        with self.assertRaises(ValueError):
            gpu_broker.BrokerState(
                session="lib-l4",
                upstream="http://127.0.0.1:18510",
                max_minutes=10.0,
                max_cu=-1.0,
            )


if __name__ == "__main__":
    unittest.main()
