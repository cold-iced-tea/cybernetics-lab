"""Offline tests for the bounded-v1 Colab broker and preflight handshake."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import http.client
import http.server
import json
import os
from pathlib import Path
import select
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gpu_broker import BIN_PATH, FakeClock, _http_json, gpu_broker

bounded = gpu_broker.load_bounded_module()
PREFLIGHT = Path.home() / ".local/bin/orca-preflight"
MODEL = "qwen2.5-coder:32b"
GRANT = {"owner": "approved owner", "gpu": "a100,l4", "model": MODEL, "max_cu": 2, "max_minutes": 10}
EVENT = b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"inspect"}}]}}]}\n\n'
FINAL = b"data: [DONE]\n\n"


class FakeAllocator:
    teardown_reserve = 2
    stop_timeout = 1

    def __init__(self, origin):
        self.origin = origin
        self.allocations = []
        self.stops = []
        self.usage_calls = 0
        self.balance = 200
        self.rate = 11.77
        self.count = 0
        self.no_capacity = set()
        self.no_fit = set()
        self.wrong_gpu = None
        self.provision = lambda: None
        self.lingering = False

    def usage(self, timeout):
        self.usage_calls += 1
        return bounded.ProviderUsage(self.balance, self.rate if self.count else 0, self.count)

    def allocate(self, session, tier, pin, remaining):
        self.allocations.append((session, tier))
        if tier in self.no_capacity:
            raise bounded.NoCapacity(tier)
        self.count = 1
        self.provision()
        remaining()
        if tier in self.no_fit:
            raise bounded.NoFit("free VRAM did not fit")
        url = urlsplit(self.origin)
        return bounded.Assignment(self.wrong_gpu or tier, (url.hostname, url.port))

    def stop(self, session):
        self.stops.append(session)
        if self.lingering:
            raise RuntimeError("Active assignments: 1")
        self.count = 0
        return self.usage(1)


def serve(handler):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    worker.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def close(server):
    server.shutdown()
    server.server_close()


def cli(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True, timeout=10)


class BoundedHTTPTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.calls = []
        self.post_seen = threading.Event()
        self.finish_stream = threading.Event()
        self.stream = False
        self.stream_finished = threading.Event()
        self.retry = False
        self.on_post = lambda: None
        self.list_model = MODEL
        test = self

        class Upstream(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_GET(self):
                test.calls.append(("GET", self.path))
                self.reply(200, {"data": [{"id": test.list_model}]})

            def reply(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.calls.append(("POST", self.path, dict(self.headers), body))
                test.post_seen.set()
                test.on_post()
                with suppress(ConnectionError):
                    if test.retry:
                        self.reply(503, {"error": "retry"})
                    elif test.stream:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        self.close_connection = True
                        self.wfile.write(EVENT)
                        self.wfile.flush()
                        test.finish_stream.wait(4)
                        self.wfile.write(FINAL)
                        test.stream_finished.set()
                    else:
                        self.reply(200, {"model": body["model"]})

        upstream, origin = serve(Upstream)
        self.addCleanup(close, upstream)
        self.allocator = FakeAllocator(origin)
        pin = bounded.Model(("a100", "l4"), 20000, ("approved-bootstrap",), 8000)
        approval = bounded.Approval(GRANT["owner"], {MODEL: pin}, 20, 30, "approved decision")
        self.state = bounded.BoundedBroker(approval, self.allocator, 20, 30,
                                           gpu_broker.COLAB_GPU_CU_PER_HOUR, now=self.clock,
                                           max_concurrent=1, retry_backoff=0.01)
        handler = bounded.make_handler(self.state, gpu_broker.make_handler(self.state),
                                       gpu_broker._LengthRequiredError, gpu_broker._BodyLimitError,
                                       gpu_broker.MAX_CONTROL_BODY_BYTES, gpu_broker.MAX_PROXY_BODY_BYTES,
                                       gpu_broker.TRANSIENT_HTTP_CODES)
        server, self.origin = serve(handler)
        self.addCleanup(close, server)
        self.addCleanup(self.state.shutdown)
        self.addCleanup(self.finish_stream.set)

    def request(self, method, path, data=None, *, lease=None, headers=None):
        if getattr(self, "token", None) and path != "/lease":
            headers = ({"X-Gpu-Lease-Token": self.token} | (headers or {}))
        return _http_json(method, self.origin + path, data,
                          ({"X-Gpu-Lease": lease} if lease else {}) | (headers or {}))[:2]

    def acquire(self, **overrides):
        code, result = self.request("POST", "/lease", GRANT | overrides)
        self.assertEqual(code, 200, result)
        self.token = result.get("lease_token")
        return result

    def stream_request(self, lid):
        url = urlsplit(self.origin)
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", "/v1/chat/completions", json.dumps({"model": MODEL, "stream": True}),
                     {"X-Gpu-Lease": lid, "X-Gpu-Lease-Token": self.token, "Content-Type": "application/json"})
        return conn.getresponse()

    def test_preflight_round_trip_both_clients_and_printed_cli(self):
        if not PREFLIGHT.is_file():
            self.skipTest("installed orca-preflight required for this round trip")
        options = ["--broker-url", self.origin, "--model", MODEL, "--max-cu", "2", "--max-minutes", "10"]
        printed = cli(str(PREFLIGHT), "colab-offload", "--print-lease-cmd", "--owner", GRANT["owner"], *options)
        self.assertEqual(self.allocator.usage_calls, 0)
        args = shlex.split(printed.stdout)
        self.assertEqual(args[0], "gpu-broker")
        self.assertIn("a100,l4", args)
        lease = json.loads(cli(str(BIN_PATH), *args[1:]).stdout)
        for client in ("opencode", "pi"):
            with self.subTest(client=client):
                args = [str(PREFLIGHT), "colab-offload", "--lease-id", lease["lease_id"], "--client", client, *options]
                result = cli(*args, "--check")
                self.assertIn("STATUS=PASS", result.stderr)
                config = json.loads(result.stdout)
                if client == "opencode":
                    self.assertEqual(config["model"], config["small_model"])
                    provider = config["provider"]["gpu-broker"]["options"]
                    self.assertEqual(provider["baseURL"], self.origin + "/v1")
                else:
                    provider = config["providers"]["gpu-broker"]
                    self.assertEqual(provider["baseUrl"], self.origin + "/v1")
                    self.assertEqual(provider["models"][0]["contextWindow"], 16384)
                self.assertEqual(provider["headers"], {"X-Gpu-Lease": lease["lease_id"]})
                with tempfile.TemporaryDirectory(dir=Path.home() / ".cache") as work:
                    path = Path(work) / f"{client}.json"
                    cli(*args, "--out", str(path))
                    self.assertEqual(json.loads(path.read_text()), config)
        result = cli(str(BIN_PATH), "release", "--broker", self.origin, lease["lease_id"])
        self.assertTrue(json.loads(result.stdout)["released"])

    def test_ordered_fallback_verified_fields_and_read_only_discovery(self):
        self.assertEqual(self.request("GET", "/status")[1]["lease_policy"], "bounded-v1")
        self.assertEqual(self.request("GET", "/v1/models")[0], 401)
        self.assertEqual(self.allocator.usage_calls, 0)
        self.allocator.no_capacity.add("a100")
        lease = self.acquire()
        self.assertEqual([tier for _, tier in self.allocator.allocations], ["a100", "l4"])
        self.assertRegex(lease["lease_id"], r"^[a-f0-9]{12}$")
        self.assertEqual(lease["gpu"], "l4")
        count = len(self.calls)
        samples = self.allocator.usage_calls
        status = self.request("GET", "/status")[1]
        self.assertNotIn("lease_token", json.dumps(status))
        self.assertEqual(status["guarantees"]["best_effort_bounded"], ["provider_cu_consumption"])
        self.assertFalse(status["stopped"])
        self.assertTrue(status["active_leases"][0]["authorized"])
        self.assertGreater(status["active_leases"][0]["remaining_cu"], 0)
        backend = status["backends"][0]
        self.assertEqual(backend["kind"], "colab")
        self.assertTrue(backend["healthy"])
        self.assertEqual(backend["loaded_models"], [MODEL])
        self.assertEqual(self.request("GET", "/v1/models", lease=lease["lease_id"])[1]["data"][0]["id"], MODEL)
        self.assertEqual(len(self.calls), count)
        self.assertEqual(self.allocator.usage_calls, samples)
        self.assertEqual(self.request("POST", "/lease", GRANT)[0], 409)

    def test_fit_failure_teardown_falls_back_under_one_cumulative_deadline(self):
        self.allocator.no_fit.add("a100")
        self.allocator.provision = lambda: self.clock.advance(8)
        lease = self.acquire(max_minutes=1)
        self.assertEqual([tier for _, tier in self.allocator.allocations], ["a100", "l4"])
        self.assertEqual(self.allocator.stops, ["gpu-broker-" + self.allocator.allocations[0][0].split("gpu-broker-")[-1]])
        self.assertLess(lease["ttl_remaining_secs"], 52)

    def test_reject_unapproved_spend_model_tier_and_rate(self):
        for payload in ({"owner": "someone else"}, {"model": "unverified"}, {"gpu": "t4"},
                        {"gpu": ["a100", "a100"]}, {"max_cu": float("nan")},
                        {"max_cu": True}, {"max_minutes": 0}, {"max_minutes": 31},
                        {"max_cu": 16}, {"max_cu": 16, "owner_override": "forged"},
                        {"backend": "overflow"}):
            with self.subTest(payload=payload):
                self.assertIn(self.request("POST", "/lease", GRANT | payload)[0], (400, 403))
        self.state.rates = {"a100": None}
        self.assertEqual(self.request("POST", "/lease", GRANT)[0], 503)
        self.assertFalse(self.allocator.allocations)
        self.state.rates = gpu_broker.COLAB_GPU_CU_PER_HOUR
        self.assertEqual(self.request("POST", "/lease", GRANT | {"require_hard_provider_cap": True})[0], 422)
        self.allocator.balance = 1
        self.assertEqual(self.request("POST", "/lease", GRANT)[0], 503)
        self.assertFalse(self.allocator.allocations)
        self.allocator.balance = 200
        self.allocator.wrong_gpu = "t4"
        self.assertEqual(self.request("POST", "/lease", GRANT)[0], 503)
        self.assertEqual(self.allocator.stops, [self.allocator.allocations[0][0]])

    def test_skip_unfitting_tier_and_conserve_approval_across_leases(self):
        self.state.approval.models[MODEL] = bounded.Model(("a100",), 24000, ("bootstrap",), 8000)
        lease = self.acquire(gpu=["l4", "a100"], max_cu=16, owner_override="approved decision")
        self.assertEqual(lease["gpu"], "a100")
        self.clock.advance(60)
        self.assertEqual(self.request("DELETE", "/lease/" + lease["lease_id"])[0], 200)
        self.assertEqual(self.request("POST", "/lease", GRANT | {"max_minutes": 30})[0], 403)
        self.assertEqual(self.request("POST", "/lease", GRANT | {"max_cu": 20,
                                                  "owner_override": "approved decision"})[0], 403)

    def test_lease_auth_model_backend_and_heartbeat_cutoff(self):
        lease = self.acquire(max_minutes=1)
        lid = lease["lease_id"]
        route = "/v1/chat/completions"
        self.assertEqual(self.request("POST", route, {"model": MODEL})[0], 401)
        self.assertEqual(self.request("POST", route, {"model": MODEL}, lease=lid,
                                     headers={"X-Gpu-Lease-Token": "wrong"})[0], 403)
        self.assertEqual(self.request("POST", route, {"model": MODEL}, lease="f" * 12)[0], 403)
        self.assertEqual(self.request("POST", route, {"model": "other"}, lease=lid)[0], 403)
        self.assertEqual(self.request("POST", route, {"model": MODEL}, lease=lid,
                                      headers={"X-Gpu-Backend": "overflow"})[0], 403)
        self.assertEqual(self.request("POST", route, {}, lease=lid)[0], 400)
        self.clock.advance(25)
        _, heartbeat = self.request("POST", f"/lease/{lid}/heartbeat", {"ttl_secs": 6000})
        self.assertEqual(heartbeat["ttl_remaining_secs"], lease["ttl_remaining_secs"] - 25)
        self.clock.advance(34)
        self.assertEqual(self.request("POST", route, {"model": MODEL}, lease=lid)[0], 410)
        self.state.reap()
        self.assertEqual(self.allocator.stops, [lease["session"]])
        self.assertEqual(self.request("GET", "/status")[1]["active_leases"], [])
        self.assertFalse(any(c[0] == "POST" for c in self.calls))

    def test_provisioning_and_observed_usage_count_against_budget(self):
        self.allocator.provision = lambda: self.clock.advance(32)
        lease = self.acquire(max_minutes=1)
        self.assertEqual(lease["ttl_remaining_secs"], 26)
        self.assertLess(lease["remaining_cu"], GRANT["max_cu"])
        self.allocator.balance -= 2
        self.state.sample_usage(self.state.lease)
        self.assertEqual(self.request("GET", "/v1/models", lease=lease["lease_id"])[0], 410)
        self.state.reap()
        self.assertEqual(self.allocator.stops, [lease["session"]])
        self.allocator.provision = lambda: self.clock.advance(60)
        self.assertEqual(self.request("POST", "/lease", GRANT | {"max_minutes": 1})[0], 410)
        self.assertEqual(len(self.allocator.stops), 2)

    def test_unverified_provider_usage_or_bootstrap_model_stops_assignment(self):
        self.allocator.rate = 0
        self.assertEqual(self.request("POST", "/lease", GRANT)[0], 503)
        self.assertEqual(len(self.allocator.stops), 1)
        self.allocator.rate = 11.77
        self.list_model = "wrong model"
        original = self.state.probe

        def probe_then_deadline(lease):
            healthy = original(lease)
            self.clock.advance(60)
            return healthy

        with patch.object(self.state, "probe", side_effect=probe_then_deadline):
            self.assertEqual(self.request("POST", "/lease", GRANT | {"max_minutes": 1})[0], 410)
        self.assertEqual(len(self.allocator.stops), 2)
        self.assertEqual(self.request("GET", "/status")[1]["active_leases"], [])

    def test_concurrent_proxy_requests_share_one_metered_assignment(self):
        self.state.max_concurrent = 2
        self.stream = True
        lease = self.acquire()
        lid = lease["lease_id"]
        open_streams = 0
        try:
            for _ in range(2):
                response = self.stream_request(lid)
                self.addCleanup(response.close)
                self.assertEqual(response.read(len(EVENT)), EVENT)
                open_streams += 1
            self.clock.advance(30)
            status = self.request("GET", "/status")[1]
            self.assertEqual(status["in_flight"], open_streams)
            self.assertEqual(len(self.allocator.allocations), 1)
            self.assertAlmostEqual(status["active_leases"][0]["remaining_cu"], 2 - 30 * 11.77 / 3600)
        finally:
            self.finish_stream.set()

    def test_live_sse_tool_calls_passthrough_and_header_stripping(self):
        self.stream = True
        lease = self.acquire()
        with self.stream_request(lease["lease_id"]) as resp:
            self.assertEqual(resp.status, 200)
            self.assertTrue(resp.getheader("Content-Type").startswith("text/event-stream"))
            self.assertEqual(resp.read(len(EVENT)), EVENT)
            self.assertFalse(self.stream_finished.is_set())
            call = self.calls[-1]
            self.assertEqual(call[3], {"model": MODEL, "stream": True})
            self.assertNotIn("x-gpu-lease", {header.lower() for header in call[2]})
            self.assertNotIn("x-gpu-lease-token", {header.lower() for header in call[2]})
            self.finish_stream.set()
            self.assertEqual(resp.read(), FINAL)

    def test_expiry_cancels_stream_and_queued_request_never_reaches_upstream(self):
        self.stream = True
        lease = self.acquire(max_minutes=1)
        lid = lease["lease_id"]
        upstream_posts = lambda: sum(c[0] == "POST" for c in self.calls)
        with self.stream_request(lid) as resp, ThreadPoolExecutor(max_workers=1) as executor:
            self.assertEqual(resp.read(len(EVENT)), EVENT)
            admitted = threading.Event()
            validate = self.state.validate

            def observe_validation(*args, **kwargs):
                result = validate(*args, **kwargs)
                if args[2] == MODEL:
                    admitted.set()
                return result

            with patch.object(self.state, "validate", side_effect=observe_validation):
                queued = executor.submit(self.request, "POST", "/v1/chat/completions", {"model": MODEL}, lease=lid)
                self.assertTrue(admitted.wait(2))
                self.clock.advance(60)
                self.state.reap()
                self.assertIn(queued.result(timeout=2)[0], (403, 410))
            with self.assertRaises(http.client.IncompleteRead):
                resp.read()
        self.assertEqual(upstream_posts(), 1)
        self.assertEqual(self.allocator.stops, [lease["session"]])

    def test_retry_rechecks_lease_and_health_snapshot_recovers_without_status_probe(self):
        lease = self.acquire(max_minutes=1)
        lid = lease["lease_id"]
        self.retry = True
        code, _ = self.request("POST", "/v1/chat/completions", {"model": MODEL}, lease=lid)
        self.assertEqual(code, 503)
        self.assertEqual(sum(c[0] == "POST" for c in self.calls), 3)
        def expire_during_backoff(_timeout):
            self.clock.advance(59)

        with patch.object(self.state.lease.cancelled, "wait", side_effect=expire_during_backoff):
            self.assertEqual(self.request("POST", "/v1/chat/completions", {"model": MODEL}, lease=lid)[0], 410)
        self.assertEqual(sum(c[0] == "POST" for c in self.calls), 4)
        self.state.reap()
        self.retry = False
        self.on_post = lambda: None
        lease = self.acquire()
        lid = lease["lease_id"]
        self.list_model = "wrong model"
        self.assertFalse(self.state.probe(self.state.lease))
        self.assertFalse(self.request("GET", "/status")[1]["backends"][0]["healthy"])
        self.assertEqual(self.request("GET", "/v1/models", lease=lid)[0], 503)
        self.list_model = MODEL
        self.assertTrue(self.state.probe(self.state.lease))
        self.assertEqual(self.request("GET", "/v1/models", lease=lid)[0], 200)

    def test_release_with_lingering_provider_assignment_reports_and_blocks(self):
        lease = self.acquire()
        lid = lease["lease_id"]
        self.allocator.lingering = True
        code, result = self.request("DELETE", "/lease/" + lid)
        self.assertEqual(code, 503)
        self.assertEqual(result["error_kind"], "teardown_unconfirmed")
        status = self.request("GET", "/status")[1]
        self.assertEqual(status["teardown_pending"], lease["session"])
        self.assertIn("Active assignments: 1", status["teardown_error"])
        self.assertEqual(status["active_leases"], [])
        self.assertEqual(self.request("POST", "/lease", GRANT)[0], 409)
        self.allocator.lingering = False
        self.clock.advance(2)
        self.state.reap()
        self.assertIsNone(self.request("GET", "/status")[1]["teardown_pending"])


class ColabAllocatorTest(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(dir=Path.home() / ".cache")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.colab = self.root / "colab"
        self.colab.write_text(f"#!{sys.executable}\n" + """\
import json, pathlib, sys
root = pathlib.Path(__file__).parent
state = root / "sessions"
sessions = json.loads(state.read_text())
args = sys.argv[1:]
with (root / "commands").open("a") as log:
    log.write(json.dumps(args) + "\\n")
if args[0] == "usage":
    print("Current balance: 200.00 compute units")
    print("Usage rate: " + ("11.77" if sessions else "0.00") + "/hr")
    print("Active assignments:", len(sessions) + int((root / "hidden").exists()))
elif args[0] == "sessions":
    if not sessions:
        print("[colab] No active sessions found on server.")
    for name, tier in sessions.items():
        print(f"[{name}] endpoint-{name} | Hardware: {tier} | Shape: DEFAULT | Variant: GPU")
elif args[0] == "new":
    sessions[args[2]] = args[4]
    state.write_text(json.dumps(sessions))
elif args[0] == "exec":
    sys.stdin.read()
    print("GPU_BROKER_GPU NVIDIA " + sessions[args[2]] + ", 40000")
elif args[0] == "stop":
    if not (root / "linger").exists():
        sessions.pop(args[2], None)
        state.write_text(json.dumps(sessions))
else:
    sys.exit(9)
""")
        self.colab.chmod(0o700)
        self.mock_ssh = self.root / "ssh"
        self.mock_ssh.write_text(f"#!{sys.executable}\n" + """\
import http.server, json, pathlib, socketserver, sys
root = pathlib.Path(__file__).parent
args = sys.argv[1:]
(root / "ssh_args").write_text(json.dumps(args))
address = args[args.index("-L") + 1].split(":")[0]
class Models(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"data": [{"id": "qwen2.5-coder:32b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *_args):
        pass
with socketserver.UnixStreamServer(address, Models) as server:
    server.serve_forever()
""")
        self.mock_ssh.chmod(0o700)
        self.sessions = self.root / "sessions"
        self.sessions.write_text("{}")
        self.env = {"COLAB_BIN": str(self.colab), "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
                    "XDG_RUNTIME_DIR": str(self.root)}
        ctx = patch.dict(os.environ, self.env)
        ctx.start()
        self.addCleanup(ctx.stop)
        self.allocator = bounded.ColabAllocator(0.5)

    def test_cli_usage_sessions_and_guarded_dedicated_teardown(self):
        self.assertEqual(self.allocator.usage(1).count, 0)
        pin = bounded.Model(("a100",), 20000, ("approved-bootstrap", "--model", "immutable revision"), 8000)
        result = self.allocator.allocate("dedicated", "a100", pin, lambda: 5)
        self.addCleanup(self.allocator.stop, "dedicated")
        self.assertEqual(result.gpu, "a100")
        ssh_args = self.root / "ssh_args"
        deadline = gpu_broker.default_clock() + 2
        while not ssh_args.exists() and gpu_broker.default_clock() < deadline:
            threading.Event().wait(0.01)
        argv = json.loads(ssh_args.read_text())
        self.assertIn("--colab-internal-mode cmd", str(argv))
        self.assertEqual(shlex.split(argv[-1]), ["timeout", "--signal=KILL", "5", *pin.argv])
        self.sessions.write_text(json.dumps({"dedicated": "A100", "unrelated": "L4"}))
        (self.root / "linger").touch()
        with self.assertRaisesRegex(RuntimeError, "Active assignments: 2"):
            self.allocator.stop("dedicated")
        (self.root / "linger").unlink()
        self.assertEqual(self.allocator.stop("dedicated").count, 1)
        self.assertEqual(json.loads(self.sessions.read_text()), {"unrelated": "L4"})
        self.assertTrue(all(cmd == ["stop", "-s", "dedicated"] for cmd in
                            map(json.loads, (self.root / "commands").read_text().splitlines()) if cmd[0] == "stop"))

    def test_unidentified_assignment_count_prevents_false_confirmation(self):
        (self.root / "hidden").touch()
        with self.assertRaisesRegex(RuntimeError, "Active assignments: 1"):
            self.allocator.stop("dedicated")

    def approval_file(self):
        manifest = self.root / "approval.json"
        manifest.write_text(json.dumps({
            "owner": GRANT["owner"], "max_cu": 3, "max_minutes": 15, "models": {
                MODEL: {"gpu": ["a100"], "vram_mib": 22000, "port": 8000,
                        "argv": ["approved-launcher"], "context_tokens": 16384, "output_tokens": 4096}
            }
        }))
        return manifest

    def test_serve_cli_allocates_via_mock_colab_and_tears_down_on_sigterm(self):
        import ast
        import signal

        manifest = self.approval_file()
        broker = subprocess.Popen([str(BIN_PATH), "serve", "--bounded-approval", str(manifest),
                                   "--max-cu", "3", "--max-minutes", "15", "--stop-timeout", "1",
                                   "--port", "0"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        with broker:
            try:
                self.assertTrue(select.select([broker.stdout], [], [], 5)[0], "serve did not bind")
                line = broker.stdout.readline()
                self.assertIn("(bounded-v1)", line)
                host, port = ast.literal_eval(line.split("listening on ", 1)[1].rsplit(" ", 1)[0])
                origin = f"http://{host}:{port}"
                result = cli(str(BIN_PATH), "lease", "--broker", origin, "--gpu", "a100,l4",
                             "--model", MODEL, "--owner", GRANT["owner"], "--max-cu", "2", "--max-minutes", "10")
                lease = json.loads(result.stdout)
                self.assertEqual(json.loads(self.sessions.read_text()), {lease["session"]: "A100"})
                status = json.loads(cli(str(BIN_PATH), "status", "--broker", origin).stdout)
                self.assertIn(lease["lease_id"], {row["lease_id"] for row in status["active_leases"]})
                broker.send_signal(signal.SIGTERM)
                _, stderr = broker.communicate(timeout=10)
                self.assertEqual(broker.returncode, 0, stderr)
                self.assertEqual(json.loads(self.sessions.read_text()), {})
            finally:
                if broker.poll() is None:
                    broker.terminate()
                    broker.communicate(timeout=10)

    def test_pinned_approval_and_serve_caps_are_mandatory(self):
        manifest = self.approval_file()
        config = json.loads(manifest.read_text())
        self.assertEqual(bounded.Approval.from_file(manifest).models[MODEL].vram_mib, 22000)
        args = [str(BIN_PATH), "serve", "--bounded-approval", str(manifest)]
        for flags in (["--max-cu", "1"], ["--max-minutes", "10"],
                      ["--max-cu", "4", "--max-minutes", "10"]):
            result = subprocess.run(args + flags, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2, result.stderr)
        config["models"][MODEL]["vram_mib"] = 50000
        manifest.write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError, "verified GPU footprint"):
            bounded.Approval.from_file(manifest)


if __name__ == "__main__":
    unittest.main()
