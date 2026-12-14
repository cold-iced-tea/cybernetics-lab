import http.server
import importlib.machinery
import importlib.util
import json
import shutil
import sys
import threading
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


if __name__ == "__main__":
    unittest.main()
