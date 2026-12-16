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
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import colab_provider as provider
from test_gpu_broker import BIN_PATH, FakeClock, _http_json, gpu_broker

bounded = gpu_broker.load_bounded_module()
PREFLIGHT = os.environ.get("GPU_BROKER_TEST_PREFLIGHT")
REDACTED_HEADER = "<redacted>"
CONTRACT = json.loads((Path(__file__).parent / "fixtures/gpu_broker_bounded_v1_contract.json").read_text())
MODEL = "qwen2.5-coder:32b"
GRANT = {"owner": "approved owner", "gpu": "a100,l4", "model": MODEL, "max_cu": 2, "max_minutes": 10}
EVENT = b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"inspect"}}]}}]}\n\n'
FINAL = b"data: [DONE]\n\n"


class FakeAllocator:
    teardown_reserve = 2
    stop_timeout = 1

    def __init__(self, origin, now):
        self.origin = origin
        self.now = now
        self.allocations = []
        self.stops = []
        self.usage_calls = 0
        self.balance = 200
        self.rates = {"a100": 11.77, "l4": 4.82}
        self.tier = None
        self.count = 0
        self.sample = lambda: None
        self.telemetry_age = 0
        self.no_capacity = set()
        self.no_fit = set()
        self.wrong_gpu = None
        self.provision = lambda: None
        self.lingering = False

    def usage(self, timeout):
        self.usage_calls += 1
        sampled_at = self.now() - self.telemetry_age
        self.sample()
        return bounded.ProviderUsage(self.balance, self.rates[self.tier] if self.count else 0,
                                     self.count, sampled_at)

    def allocate(self, session, tier, pin, remaining):
        self.allocations.append((session, tier))
        if tier in self.no_capacity:
            raise bounded.NoCapacity(tier)
        self.tier = tier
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


def cli(*command, env=None, check=True):
    return subprocess.run(command, check=check, env=env, capture_output=True, text=True, timeout=10)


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
        self.allocator = FakeAllocator(origin, self.clock)
        pin = bounded.Model(("a100", "l4"), 20000, ("approved-bootstrap",), 8000)
        approval = bounded.Approval(GRANT["owner"], {MODEL: pin}, 20, 30, "approved decision")
        self.state = bounded.BoundedBroker(approval, self.allocator, 20, 30,
                                           bounded.RATE_UPPER_BOUNDS, now=self.clock,
                                           max_concurrent=1, retry_backoff=0.01, max_telemetry_age_secs=120)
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
        if not PREFLIGHT:
            self.skipTest("set GPU_BROKER_TEST_PREFLIGHT to the companion orca-preflight.py")
        help_text = cli(str(PREFLIGHT), "colab-offload", "--help").stdout
        token_capable = "--lease-token-env" in help_text or "--lease-token-file" in help_text
        options = ["--broker-url", self.origin, "--model", MODEL, "--max-cu", "2", "--max-minutes", "10"]
        printed = cli(str(PREFLIGHT), "colab-offload", "--print-lease-cmd", "--owner", GRANT["owner"], *options)
        self.assertEqual(self.allocator.usage_calls, 0)
        args = shlex.split(printed.stdout)
        self.assertEqual(args[0], "gpu-broker")
        self.assertIn("a100,l4", args)
        lease = json.loads(cli(str(BIN_PATH), *args[1:]).stdout)
        self.assertEqual(lease["guarantees"], CONTRACT["guarantees"])
        env = os.environ | {"GPU_BROKER_LEASE_TOKEN": lease["lease_token"]}
        for client in ("opencode", "pi"):
            with self.subTest(client=client):
                args = [str(PREFLIGHT), "colab-offload", "--lease-id", lease["lease_id"], "--client", client, *options]
                result = cli(*args, "--check", env=env)
                status, summary = result.stderr.split(" ", 1)
                self.assertEqual(status, "STATUS=PASS")
                summary = json.loads(summary)
                legacy_summary = {"gpu", "model", "remaining_cu", "remaining_minutes"}
                if set(summary) == legacy_summary:
                    self.assertEqual((summary["gpu"], summary["model"]), (lease["gpu"], MODEL))
                    self.assertAlmostEqual(summary["remaining_cu"], lease["remaining_cu"])
                    self.assertAlmostEqual(summary["remaining_minutes"], lease["ttl_remaining_secs"] / 60)
                else:
                    guarantees = CONTRACT["guarantees"]
                    # Early token-capable companions only report this current contract key.
                    early_guarantees = {"provider_cu_consumption": guarantees["provider_cu_consumption"]}
                    self.assertIn(summary["guarantees"], (early_guarantees, guarantees))
                config = json.loads(result.stdout)
                if client == "opencode":
                    self.assertEqual(config["model"], config["small_model"])
                    provider = config["provider"]["gpu-broker"]["options"]
                    self.assertEqual(provider["baseURL"], self.origin + "/v1")
                else:
                    provider = config["providers"]["gpu-broker"]
                    self.assertEqual(provider["baseUrl"], self.origin + "/v1")
                    self.assertEqual(provider["models"][0]["contextWindow"], 16384)
                self.assertEqual(provider["headers"]["X-Gpu-Lease"], lease["lease_id"])
                self.assertNotIn(lease["lease_token"], result.stdout + result.stderr)
                with tempfile.TemporaryDirectory(dir=Path.home() / ".cache") as work:
                    path = Path(work) / f"{client}.json"
                    written = cli(*args, "--out", str(path), env=env)
                    self.assertNotIn(lease["lease_token"], written.stdout + written.stderr)
                    saved = json.loads(path.read_text())
                    saved_provider = (saved["provider"]["gpu-broker"]["options"] if client == "opencode"
                                      else saved["providers"]["gpu-broker"])
                    token_header = "X-Gpu-Lease-Token"
                    if (not token_capable and set(summary) == legacy_summary and token_header not in provider["headers"]
                            and token_header not in saved_provider["headers"]):
                        self.assertEqual(provider["headers"], {"X-Gpu-Lease": lease["lease_id"]})
                    else:
                        self.assertEqual(provider["headers"], {"X-Gpu-Lease": lease["lease_id"],
                                                               token_header: REDACTED_HEADER})
                        self.assertEqual(saved_provider["headers"][token_header], lease["lease_token"])
                        provider["headers"][token_header] = lease["lease_token"]
                    self.assertEqual(saved, config)
        result = cli(str(BIN_PATH), "release", "--broker", self.origin, lease["lease_id"])
        self.assertTrue(json.loads(result.stdout)["released"])

    def test_verified_fields_and_read_only_discovery(self):
        self.assertEqual(self.request("GET", "/status")[1]["lease_policy"], CONTRACT["lease_policy"])
        self.assertEqual(self.request("GET", "/v1/models")[0], 401)
        self.assertEqual(self.allocator.usage_calls, 0)
        lease = self.acquire()
        self.assertEqual([tier for _, tier in self.allocator.allocations], ["a100"])
        self.assertRegex(lease["lease_id"], r"^[a-f0-9]{12}$")
        self.assertEqual(lease["gpu"], "a100")
        count = len(self.calls)
        samples = self.allocator.usage_calls
        status = self.request("GET", "/status")[1]
        self.assertNotIn("lease_token", json.dumps(status))
        self.assertEqual(status["guarantees"], CONTRACT["guarantees"])
        self.assertEqual(lease["guarantees"], CONTRACT["guarantees"])
        self.assertEqual(set(lease), set(CONTRACT["public_lease_fields"] + CONTRACT["grant_only_fields"]))
        self.assertEqual(set(status["active_leases"][0]), set(CONTRACT["public_lease_fields"]))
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

    def test_fit_failure_teardown_does_not_reallocate(self):
        self.allocator.no_fit.add("a100")
        self.allocator.provision = lambda: self.clock.advance(8)
        code, result = self.request("POST", "/lease", GRANT | {"max_minutes": 1})
        self.assertEqual(code, 503, result)
        self.assertEqual(result["error_kind"], "model_does_not_fit")
        self.assertEqual([tier for _, tier in self.allocator.allocations], ["a100"])
        self.assertEqual(self.allocator.stops, [self.allocator.allocations[0][0]])

    def test_no_capacity_does_not_reallocate(self):
        self.allocator.no_capacity.add("a100")
        code, result = self.request("POST", "/lease", GRANT)
        self.assertEqual(code, 503, result)
        self.assertEqual([tier for _, tier in self.allocator.allocations], ["a100"])

    def test_admission_sample_does_not_restart_nine_second_deadline(self):
        self.state.monitoring_buffer_secs = 1
        start = self.clock()
        self.allocator.sample = lambda: self.clock.advance(5) if self.allocator.usage_calls == 1 else None
        lease = self.acquire(max_minutes=9 / 60)
        active = self.state.lease
        self.assertEqual(active.deadline, start + 9)
        self.assertEqual(active.started_at + active.max_minutes * 60, start + 9)
        self.assertEqual(self.clock() + lease["ttl_remaining_secs"], start + 6)
        self.clock.advance(1)
        self.assertEqual(self.request("GET", "/v1/models", lease=lease["lease_id"])[0], 410)
        self.allocator.sample = lambda: self.clock.advance(3)
        self.state.reap()
        self.assertEqual(self.clock(), start + 9)
        self.assertEqual(self.allocator.stops, [lease["session"]])

    def test_fit_failure_teardown_can_exhaust_request_deadline(self):
        self.state.monitoring_buffer_secs = 1
        self.allocator.no_fit.add("a100")
        self.allocator.sample = lambda: self.clock.advance(9) if self.allocator.stops else None
        code, result = self.request("POST", "/lease", GRANT | {"max_minutes": 9 / 60})
        self.assertEqual(code, 410, result)
        self.assertEqual([tier for _, tier in self.allocator.allocations], ["a100"])

    def test_fit_failure_settles_spend_at_approval_cu_ceiling(self):
        self.allocator.no_fit.add("a100")
        self.allocator.provision = lambda: self.clock.advance(0.00654 * 3600 / 12)
        code, result = self.request("POST", "/lease", GRANT | {
            "max_cu": 20, "owner_override": "approved decision"})
        self.assertEqual(code, 503, result)
        self.assertEqual(result["error_kind"], "model_does_not_fit")
        self.assertAlmostEqual(self.state.spent_cu, 0.00654)

    def test_stale_admission_and_runtime_telemetry_fail_closed(self):
        self.state.max_telemetry_age_secs = 2
        self.allocator.telemetry_age = 3
        code, result = self.request("POST", "/lease", GRANT)
        self.assertEqual(code, 503)
        self.assertIn("stale", result["error"])
        self.assertFalse(self.allocator.allocations)
        self.allocator.telemetry_age = 0
        lease = self.acquire()
        self.clock.advance(3)
        self.assertEqual(self.request("GET", "/v1/models", lease=lease["lease_id"])[0], 410)
        self.state.reap()
        self.assertEqual(self.allocator.stops, [lease["session"]])

    def test_runtime_cu_headroom_and_teardown_overshoot(self):
        lease = self.acquire(max_cu=0.2)
        lid = lease["lease_id"]
        self.assertAlmostEqual(lease["remaining_cu"], 0.15)
        self.allocator.balance -= 0.141
        self.state.sample_usage(self.state.lease)
        self.assertEqual(self.request("GET", "/v1/models", lease=lid)[0], 410)
        self.assertEqual(self.request("GET", "/status")[1]["active_leases"], [])
        self.allocator.balance = 200 - 1.2
        with self.assertLogs(level="WARNING") as log:
            self.state.reap()
        status = self.request("GET", "/status")[1]
        event, = status["overshoot_events"]
        self.assertEqual(event["lease_id"], lid)
        self.assertAlmostEqual(event["overshoot_cu"], 1.01)
        self.assertIn(lid, log.output[0])
        self.assertNotIn(lease["lease_token"], json.dumps(status) + "".join(log.output))
        self.assertNotIn("lease_token", json.dumps(status))
        self.acquire()
        self.assertEqual(self.request("GET", "/status")[1]["overshoot_events"], [event])

    def test_reject_unapproved_spend_model_tier_and_rate(self):
        for payload in ({"owner": "someone else"}, {"model": "unverified"}, {"gpu": "t4"},
                        {"gpu": ["a100", "a100"]}, {"max_cu": float("nan")},
                        {"max_cu": True}, {"max_minutes": 0}, {"max_minutes": 31},
                        {"max_cu": 16}, {"max_cu": 16, "owner_override": "forged"},
                        {"backend": "overflow"}):
            with self.subTest(payload=payload):
                self.assertIn(self.request("POST", "/lease", GRANT | payload)[0], (400, 403))
        for rate in (None, 0, -1, float("nan"), float("inf"), 12.01):
            with self.subTest(rate=rate):
                self.state.rates = {"a100": rate}
                self.assertEqual(self.request("POST", "/lease", GRANT)[0], 503)
        self.assertFalse(self.allocator.allocations)
        self.state.rates = bounded.RATE_UPPER_BOUNDS
        self.assertEqual(self.request("POST", "/lease", GRANT | {"require_hard_provider_cap": True})[0], 422)
        self.allocator.balance = 1
        self.assertEqual(self.request("POST", "/lease", GRANT)[0], 503)
        self.assertFalse(self.allocator.allocations)
        self.allocator.balance = 200
        self.allocator.wrong_gpu = "t4"
        self.assertEqual(self.request("POST", "/lease", GRANT)[0], 503)
        self.assertEqual(self.allocator.stops, [self.allocator.allocations[0][0]])

    def test_teardown_settles_before_approval_snapshot(self):
        lease = self.acquire()
        self.clock.advance(60)
        lock = self.state.lock
        state = self.state

        class SettleOnFirstEntry:
            settled = False

            def __enter__(self):
                if not self.settled:
                    self.settled = True
                    state.release(lease["lease_id"])
                lock.acquire()

            def __exit__(self, *args):
                lock.release()

        with patch.object(state, "lock", SettleOnFirstEntry()):
            with self.assertRaises(bounded.LeaseError) as error:
                state.acquire(GRANT | {"max_minutes": 30})
        self.assertEqual(error.exception.code, 403)
        self.assertEqual(len(self.allocator.allocations), 1)
        self.assertEqual(state.spent_seconds, 60)
        self.assertIsNone(state.lease)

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

    def test_heartbeat_cli_reads_token_from_environment_or_file(self):
        lease = self.acquire()
        lid, token = lease["lease_id"], lease["lease_token"]
        command = [str(BIN_PATH), "heartbeat", "--broker", self.origin, lid]
        env = {key: value for key, value in os.environ.items() if key != "GPU_BROKER_LEASE_TOKEN"}
        code, denied, _ = _http_json("POST", self.origin + f"/lease/{lid}/heartbeat", {})
        self.assertEqual(code, 403)
        result = cli(*command, env=env, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stderr), denied)
        for flags, credentials in (([], {"GPU_BROKER_LEASE_TOKEN": token}),
                                  (["--lease-token-env", "TEST_GPU_TOKEN"], {"TEST_GPU_TOKEN": token})):
            result = cli(*command, *flags, env=env | credentials)
            self.assertEqual(json.loads(result.stdout)["lease_id"], lid)
            self.assertNotIn(token, result.stdout + result.stderr)
        with tempfile.TemporaryDirectory(dir=Path.home() / ".cache") as work:
            path = Path(work) / "credential"
            path.write_text(token + "\n")
            result = cli(*command, "--lease-token-file", str(path), env=env)
            self.assertEqual(json.loads(result.stdout)["status"], "active")
            self.assertNotIn(token, result.stdout + result.stderr)

    def test_legacy_broker_and_cli_refuse_hard_provider_cap(self):
        legacy = Mock()
        legacy.status_dict.return_value = {"stopped": False}
        server, origin = serve(gpu_broker.make_handler(legacy))
        self.addCleanup(close, server)
        code, _, _ = _http_json("POST", origin + "/lease", {"require_hard_provider_cap": True})
        self.assertEqual(code, 422)
        result = cli(str(BIN_PATH), "lease", "--broker", origin, "--owner", GRANT["owner"],
                     "--require-hard-provider-cap", check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("requires a bounded-v1 broker", result.stderr)
        self.assertEqual(result.stdout, "")
        legacy.acquire_lease.assert_not_called()

    def test_provisioning_and_observed_usage_count_against_budget(self):
        self.allocator.provision = lambda: self.clock.advance(32)
        lease = self.acquire(max_minutes=1)
        self.assertEqual(lease["ttl_remaining_secs"], 21)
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
        for rate in (0, 12.01):
            self.allocator.rates["a100"] = rate
            self.assertEqual(self.request("POST", "/lease", GRANT)[0], 503)
        self.assertEqual(len(self.allocator.stops), 2)
        self.allocator.rates["a100"] = 11.77
        self.list_model = "wrong model"
        original = self.state.probe

        def probe_then_deadline(lease):
            healthy = original(lease)
            self.clock.advance(60)
            return healthy

        with patch.object(self.state, "probe", side_effect=probe_then_deadline):
            self.assertEqual(self.request("POST", "/lease", GRANT | {"max_minutes": 1})[0], 410)
        self.assertEqual(len(self.allocator.stops), 3)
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
            self.assertAlmostEqual(status["active_leases"][0]["remaining_cu"], 1.95 - 30 * 12 / 3600)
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


class ColabReconciliationTest(unittest.TestCase):
    class Assignment:
        pass

    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        self.client = Mock()
        self.client.list_assignments.return_value = []
        self.ticket = SimpleNamespace(token="ticket")
        self.client._get_assignment.return_value = self.ticket
        self.emit = Mock()
        self.mark = Mock()
        self.sleep = Mock()
        self.args = ("notebook", "gpu", "l4", "standard")

    def assign_bounded(self):
        return provider.assign_bounded(self.client, self.args, self.Assignment, self.emit,
                                    self.mark, self.sleep)

    def test_nested_disconnect_recovers_late_assignment_without_resubmitting(self):
        assignment = self.Assignment()
        self.client._get_assignment.side_effect = [self.ticket] * 6 + [assignment]
        self.client._post_assignment.side_effect = ConnectionError(
            "sensitive message", http.client.RemoteDisconnected("sensitive message"))
        self.assertIs(self.assign_bounded(), assignment)
        self.client._post_assignment.assert_called_once_with("notebook", "ticket", "gpu", "l4", "standard")
        self.emit.assert_called_once_with(provider.diagnostic("assign", "RemoteDisconnected"))
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [3, 10, 15, 30, 45, 60])
        self.mark.assert_not_called()

    def test_http_429_and_503_remain_ambiguous_after_empty_reconciliation(self):
        class ColabRequestError(Exception):
            pass

        for status in (429, 503):
            with self.subTest(status=status):
                error = ColabRequestError("sensitive message")
                error.response = SimpleNamespace(status_code=status)
                self.client._post_assignment.side_effect = error
                with self.assertRaises(provider.AllocationStopped):
                    self.assign_bounded()
                self.client._post_assignment.assert_called_once()
                self.emit.assert_called_once_with(provider.diagnostic("assign", "ColabRequestError", status))
                self.mark.assert_not_called()
                self.assertEqual([c.args[0] for c in self.sleep.call_args_list], list(provider.POLL_DELAYS))
                for mock in (self.client._post_assignment, self.emit, self.mark, self.sleep):
                    mock.reset_mock()

    def test_http_503_with_unread_poll_remains_ambiguous(self):
        error = RuntimeError("sensitive message")
        error.response = SimpleNamespace(status_code=503)
        self.client._post_assignment.side_effect = error
        self.client._get_assignment.side_effect = [self.ticket, TimeoutError("sensitive message"),
                                                   *([self.ticket] * (len(provider.POLL_DELAYS) - 1))]
        with self.assertRaises(provider.AllocationStopped):
            self.assign_bounded()
        self.client._post_assignment.assert_called_once()
        self.emit.assert_any_call(provider.diagnostic("poll_reconcile", "TimeoutError"))
        self.mark.assert_not_called()


class ColabTransportDiagnosticsTest(unittest.TestCase):
    def test_explicit_env_opt_in_and_sanitized_transport_collection(self):
        for fresh in (False, True):
            with self.subTest(fresh=fresh):
                allocator = bounded.ColabAllocator(10, fresh_connection=fresh)
                allocator.binary = bounded.COLAB_WRAPPER
                notebook = "00000000-0000-4000-a000-000000000000"
                transport = f"FOUNDRY_COLAB_TRANSPORT assign http_post RemoteDisconnected none {int(fresh)} 5025"
                stderr = "\n".join((
                    provider.POST, f"{provider.NOTEBOOK} {notebook}",
                    "FOUNDRY_COLAB assign RemoteDisconnected none", transport,
                    transport + " Cookie: secret",
                    transport.replace("http_post", "https://private.invalid/?secret=1"),
                    transport.replace("5025", "5025\u0660"),
                ))
                with patch.dict(os.environ, {provider.FRESH_CONNECTION_ENV: "1"}), \
                        patch.object(bounded.subprocess, "Popen") as spawn:
                    proc = spawn.return_value.__enter__.return_value
                    proc.communicate.return_value = "", stderr
                    proc.returncode = 1
                    with self.assertLogs(level="WARNING"):
                        with self.assertRaises(bounded.ProviderError) as raised:
                            allocator.allocate("original", "l4", None, lambda: 60)
                    spawn.assert_called_once()
                    env = spawn.call_args.kwargs["env"]
                    self.assertEqual(env.get(provider.FRESH_CONNECTION_ENV), "1" if fresh else None)
                    self.assertEqual(env["COLAB_CLI_ASSIGN_RETRIES"], "0")
                self.assertEqual(raised.exception.kind, "allocation_uncertain")
                self.assertEqual(raised.exception.diagnostics, [provider.diagnostic("assign", "RemoteDisconnected")])
                self.assertEqual(allocator.transport_diagnostics, [
                    dict(phase="assign", stage="http_post", category="RemoteDisconnected",
                         http_status=None, fresh_connection=fresh, elapsed_ms=5025, attempt=1),
                ])
                self.assertEqual(allocator.notebooks, {"original": (notebook, "L4")})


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
    print("Usage rate: " + ("11.77" if sessions else "1.0e-5" if (root / "tiny-rate").exists() else "0.00") + "/hr")
    print("Active assignments:", len(sessions) + int((root / "hidden").exists()))
elif args[0] == "sessions":
    if not sessions:
        print("[colab] No active sessions found on server.")
    if (root / "auth-error").exists():
        sys.exit(1)
    for name, tier in sessions.items():
        print(f"[{name}] endpoint-{name} | Hardware: {tier} | Shape: DEFAULT | Variant: GPU")
elif args[0] == "new":
    if (root / "refuse").exists():
        print("[colab] Allocation refused (precondition failed).", file=sys.stderr)
        sys.exit(1)
    sessions[args[2]] = args[4]
    state.write_text(json.dumps(sessions))
elif args[0] == "exec":
    sys.stdin.read()
    print("GPU_BROKER_GPU NVIDIA " + sessions[args[2]] + (", 1" if (root / "no-fit").exists() else ", 40000"))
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
        with self.assertRaisesRegex(RuntimeError, "Active assignments: 1"):
            self.allocator.stop("dedicated")
        self.assertEqual(json.loads(self.sessions.read_text()), {"unrelated": "L4"})
        self.sessions.write_text("{}")
        self.assertEqual(self.allocator.stop("dedicated").count, 0)
        self.assertTrue(all(cmd == ["stop", "-s", "dedicated"] for cmd in
                            map(json.loads, (self.root / "commands").read_text().splitlines()) if cmd[0] == "stop"))

    def test_unidentified_assignment_count_prevents_false_confirmation(self):
        (self.root / "hidden").touch()
        with self.assertRaisesRegex(RuntimeError, "Active assignments: 1"):
            self.allocator.stop("dedicated")

    def test_raw_nonzero_rate_prevents_false_confirmation_with_empty_sessions(self):
        info = SimpleNamespace(paid_compute_units_balance=200.0, consumption_rate_hourly=1e-5,
                               assignments_count=0)
        self.assertIn("Usage rate: 1e-05/hr", provider.raw_usage(info))
        (self.root / "tiny-rate").touch()
        self.assertEqual(self.allocator.usage(1).rate, 1e-5)
        with self.assertRaisesRegex(bounded.ProviderError, "cannot confirm teardown"):
            self.allocator.stop("dedicated")

    def test_session_auth_exit_is_not_an_empty_observation(self):
        state = Mock()
        state.store.list.return_value = {}
        state.client.list_assignments.side_effect = SystemExit(1)
        with self.assertRaisesRegex(RuntimeError, "authenticate"):
            provider.strict_sessions(state)
        (self.root / "auth-error").touch()
        with self.assertRaisesRegex(bounded.ProviderError, "sessions returned exit 1"):
            self.allocator.stop("dedicated")

    def test_exact_notebook_recovery_stops_unnamed_endpoint_only(self):
        self.allocator.binary = bounded.COLAB_WRAPPER
        notebook = "00000000-0000-4000-a000-000000000000"
        live = {"orphan": "[?] orphan | Hardware: A100 | Shape: Standard",
                "other": "[?] other | Hardware: L4 | Shape: Standard"}

        def run(*args, **kwargs):
            if args[0] == "new":
                return subprocess.CompletedProcess(args, 1, "", f"{provider.NOTEBOOK} {notebook}\n{provider.POST}")
            if args[0] == "reconcile":
                self.assertEqual(args, ("reconcile", notebook, "A100"))
                return subprocess.CompletedProcess(args, 0, "", f"{provider.ENDPOINT} orphan")
            if args[0] == "stop-endpoint":
                self.assertEqual(args, ("stop-endpoint", "orphan"))
                live.pop("orphan")
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[0] == "sessions":
                return subprocess.CompletedProcess(args, 0, "\n".join(live.values()), "")
            if args[0] == "usage":
                return subprocess.CompletedProcess(args, 0, "Current balance: 200.00 compute units\n"
                                                   "Usage rate: 0.00/hr\nActive assignments: 1", "")
            self.fail(f"unexpected command {args[0]}")

        with patch.object(self.allocator, "_run", side_effect=run):
            with self.assertRaises(bounded.ProviderError) as created:
                self.allocator.allocate("dedicated", "a100", None, lambda: 5)
            self.assertEqual(created.exception.kind, "allocation_uncertain")
            with self.assertRaisesRegex(bounded.ProviderError, "Active assignments: 1"):
                self.allocator.stop("dedicated")
        self.assertEqual(set(live), {"other"})

    def test_successful_new_with_missing_session_reports_allocation_uncertain(self):
        with patch.object(self.allocator, "sessions", return_value={}):
            with self.assertRaises(bounded.ProviderError) as raised:
                self.allocator.allocate("dedicated", "a100", None, lambda: 5)
        self.assertEqual(raised.exception.kind, "allocation_uncertain")
        self.assertIn("dedicated", self.allocator.uncertain)

    def test_custom_cli_new_runs_once_after_fit_failure_or_legacy_refusal(self):
        pin = bounded.Model(("a100", "l4"), 20000, ("unused",), 8000)
        for flag in ("no-fit", "refuse"):
            with self.subTest(flag=flag):
                marker = self.root / flag
                marker.touch()
                (self.root / "commands").write_text("")
                approval = bounded.Approval(GRANT["owner"], {MODEL: pin}, 2, 10)
                state = bounded.BoundedBroker(approval, self.allocator, 2, 10, bounded.RATE_UPPER_BOUNDS,
                                              now=self.allocator.now)
                with self.assertRaises(bounded.LeaseError):
                    state.acquire(GRANT)
                commands = map(json.loads, (self.root / "commands").read_text().splitlines())
                self.assertEqual([cmd[-1] for cmd in commands if cmd[0] == "new"], ["A100"])
                marker.unlink()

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
