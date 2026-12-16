from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import colab_foundry as f
from test_gpu_broker_bounded import FakeAllocator, serve, close
import http.server


def spec():
    return dict(objective="toy", profile="l4-7b", max_cu=2, minutes=10,
                benchmark=False, slots=2, window=2048, max_tokens=64,
                chains=[dict(id=name, steps=[dict(prompt=name), dict(prompt="use {{previous}}")])
                        for name in ("east","west")])


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.object(f, "STORE", self.home))
        self.enterContext(patch.dict(os.environ, LAB_SPEND_LOCK=str(self.home/"lock")))
        self.args = SimpleNamespace(digest=f.plan(spec())["digest"], approval="test", resume=None)

    def test_invalid_specs(self):
        for change in [dict(slots=17), dict(window=16384,slots=3), dict(max_cu=float("nan")),
                       dict(minutes=-1),dict(profile="t4-32b"),dict(benchmark=True),dict(unknown=True),
                       dict(chains=spec()["chains"]*2), dict(fresh_connection=1),
                       dict(fresh_connection="true"), dict(fresh_connection=None)]:
            with self.assertRaises(ValueError):
                f.prepare(spec() | change)

    def test_fresh_connection_is_explicit_and_pinned(self):
        default = f.plan(spec())
        self.assertIs(default["fresh_connection"], False)
        self.assertEqual(default, f.plan(spec() | dict(fresh_connection=False)))
        opted_in = f.plan(spec() | dict(fresh_connection=True))
        self.assertIs(opted_in["fresh_connection"], True)
        self.assertNotEqual(default["digest"], opted_in["digest"])
        with self.assertRaisesRegex(ValueError, "digest"):
            f.execute(spec() | dict(fresh_connection=True), self.args)

    def test_queue_bundle_records_the_experiment_mode(self):
        chains = self.home / "input.jsonl"
        chains.write_text("\n".join(json.dumps(chain) for chain in spec()["chains"]))
        for fresh in (False, True):
            out = self.home / f"bundle-{fresh}.json"
            cmd = [sys.executable, str(f.ROOT / "foundry_queue.py"), "bundle", str(chains),
                   "--out", str(out), "--profile", "l4-7b", "--objective", "toy", "--slots", "2",
                   "--minutes", "10", "--cu", "2"]
            if fresh:
                cmd.extend(["--fresh-connection", "--max-assign-attempts", "3"])
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            bundled = json.loads(out.read_text())
            self.assertIs(bundled["fresh_connection"], fresh)
            self.assertEqual(bundled["max_assign_attempts"], 3 if fresh else 1)
            self.assertEqual(json.loads(result.stdout), f.plan(bundled))
            for invalid in ("0", "-1", "5", "True", "False", "2.0", '"2"'):
                result = subprocess.run([*cmd, f"--max-assign-attempts={invalid}"],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--max-assign-attempts", result.stderr)

    def test_concurrency_and_order(self):
        barrier = threading.Barrier(2)
        def call(prompt):
            barrier.wait(timeout=2)
            return dict(output=prompt+"!",generated=1,input=1)
        with (self.home/"rows").open("w") as out:
            stats, rows = f.batch(spec(), 2, call, out)
        self.assertEqual(rows["east",1]["output"],"use east!!")
        self.assertEqual(rows["west",1]["output"],"use west!!")
        self.assertEqual(stats["completed"],4)
        self.assertEqual(stats["validated"],0)
        del rows["east",1]
        with (self.home/"retry").open("w") as out:
            stats, _ = f.batch(spec(), 2, lambda p:dict(output=p,generated=1,input=1), out, rows)
        self.assertEqual(stats["completed"],1)
        self.assertEqual(len((self.home/"retry").read_text().splitlines()),4)

    def test_digest_and_lock(self):
        with self.assertRaisesRegex(ValueError,"digest"):
            f.execute(spec() | dict(minutes=9), self.args)
        with patch.object(f.spend_lock.SpendLock,"claim",return_value=(1,{})):
            with self.assertRaisesRegex(ValueError,"occupied"):
                f.execute(spec(), self.args)

    def fixture(self):
        class Endpoint(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def reply(self, obj):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(obj).encode())
            def do_GET(self):
                self.reply(dict(data=[dict(id="qwen2.5-coder:7b")]))
            def do_POST(self):
                doc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.reply(dict(choices=[dict(finish_reason="stop", message=doc["messages"][0])],
                                usage=dict(prompt_tokens=10,completion_tokens=2)))
        server, url = serve(Endpoint)
        self.addCleanup(close, server)
        fake = FakeAllocator(url,time.monotonic)
        fake.sessions = lambda timeout: {}
        fake.uncertain, fake.endpoints = set(), {}
        return fake

    def test_campaign(self):
        fake = self.fixture()
        r = f.execute(spec(), self.args, fake)
        self.assertTrue(r["clear"])
        self.assertEqual(len(fake.allocations),1)
        self.assertEqual(len(fake.stops),1)
        self.assertEqual(r["stages"][0]["completed"],4)
        self.assertFalse(f.spend_lock.SpendLock().status()["active"])
        with self.assertRaisesRegex(ValueError,"already used"):
            f.execute(spec(), self.args, fake)

    def test_cancel(self):
        fake = self.fixture()
        with patch.object(f,"infer",side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError,"interrupted"):
                f.execute(spec(), self.args, fake)
        self.assertEqual(len(fake.stops),1)
        self.assertFalse(f.spend_lock.SpendLock().status()["active"])

    def test_unconfirmed_cleanup_retains_lock(self):
        fake = self.fixture()
        fake.lingering = True
        with self.assertRaisesRegex(ValueError,"unconfirmed"):
            f.execute(spec(), self.args, fake)
        self.assertTrue(f.spend_lock.SpendLock().status()["active"])

    def check_provider_failure(self, category, status, terminal, outcome, *, orphan=None, fresh=False,
                               max_attempts=1, used=0):
        allocator = f.broker.ColabAllocator(1)
        allocator.binary = f.broker.COLAB_WRAPPER
        notebook = "00000000-0000-4000-a000-000000000000"
        sensitive = "synthetic-sensitive-value"
        raw = f"Authorization: Bearer {sensitive}\nCookie: {sensitive}\nX-Colab-XSRF-Token: {sensitive}"
        expected = dict(phase="assign", category=category, http_status=status)
        marker = f"FOUNDRY_COLAB assign {category} {status or 'none'}"
        transport = ""
        if category == "RemoteDisconnected" or used:
            transport = "".join(
                f"\nFOUNDRY_COLAB_TRANSPORT assign http_post {category} {status or 'none'} "
                f"{int(fresh)} 5025 {attempt}" for attempt in range(1, max(used, 1) + 1)
            )
        post_events = "".join(f"\n{f.broker.POST} {attempt}\nFOUNDRY creating 0 0 {attempt}"
                              for attempt in range(1, used + 1))
        stderr = io.StringIO()
        commands = []

        def run(command, *args, **kwargs):
            commands.append(command)
            if command == "usage":
                out = "Current balance: 200.00 compute units\nUsage rate: 0.00/hr\nActive assignments: 0"
            elif command == "sessions":
                out = "[colab] No active sessions found on server."
            elif command == "new":
                self.assertEqual(allocator.settlement_reserve, f.watch.SETTLEMENT_RESERVE_SECONDS)
                self.assertIs(allocator.fresh_connection, fresh)
                self.assertEqual(allocator.watch["max_assign_attempts"], max_attempts)
                err = f"{marker}\n{terminal}\n{raw}{transport}{post_events}"
                if orphan:
                    return subprocess.CompletedProcess([], 1, "",
                                                       f"{err}\n{f.broker.NOTEBOOK} {notebook}")
                return subprocess.CompletedProcess([], 1, "", err)
            elif command == "reconcile" and orphan:
                self.assertEqual(args, (notebook, "L4"))
                match = "" if orphan == "invisible" else f"{f.broker.ENDPOINT} matched-orphan"
                return subprocess.CompletedProcess([], 0, "", match)
            elif command == "stop-endpoint" and orphan:
                self.assertEqual(args, ("matched-orphan",))
                if orphan == "timeout":
                    raise f.broker.ProviderError("colab stop-endpoint timed out",
                                                 [f.broker.diagnostic("teardown", "TimeoutError")])
                return subprocess.CompletedProcess([], int(orphan == "failure"), "", "")
            else:
                self.fail("unexpected provider command")
            return subprocess.CompletedProcess([], 0, out, "")

        workload = spec() | dict(fresh_connection=fresh, max_assign_attempts=max_attempts)
        self.args.digest = f.plan(workload)["digest"]
        with patch.object(allocator, "_run", side_effect=run), redirect_stderr(stderr):
            with self.assertLogs(level="WARNING") as log:
                with self.assertRaises(f.broker.LeaseError) as raised:
                    f.execute(workload, self.args, allocator)
                self.assertEqual(raised.exception.kind, outcome)
        raw_report = (self.home / f"foundry-{self.args.approval}" / "report.json").read_text()
        report = json.loads(raw_report)
        self.assertIs(report["fresh_connection"], fresh)
        self.assertEqual(report["digest"], self.args.digest)
        self.assertEqual(report["max_assign_attempts"], max_attempts)
        self.assertEqual(report["assign_attempts_used"], used)
        self.assertEqual(report["allocation_events"], [
            dict(event="creating", http=None, elapsed_ms=0, attempt=attempt)
            for attempt in range(1, used + 1)
        ])
        if transport:
            self.assertEqual(report["provider_transport_diagnostics"], [
                expected | dict(stage="http_post", fresh_connection=fresh, elapsed_ms=5025, attempt=attempt)
                for attempt in range(1, max(used, 1) + 1)
            ])
        self.assertIn(expected, report["provider_diagnostics"])
        if orphan == "timeout":
            self.assertIn(f.broker.diagnostic("teardown", "TimeoutError"), report["provider_diagnostics"])
        self.assertEqual(report["balance_delta_cu"], 0)
        clear = outcome != "allocation_uncertain" or orphan == "stopped"
        self.assertIs(report["clear"], clear)
        self.assertIs(report["teardown_confirmed"], clear)
        self.assertEqual(report["failure_kind"], outcome)
        self.assertEqual(report["allocation_outcome"], outcome)
        self.assertEqual(bool(f.spend_lock.SpendLock().status()["active"]), not clear)
        self.assertEqual(bool(allocator.uncertain), not clear)
        self.assertEqual(commands.count("new"), 1)
        self.assertEqual(commands.count("reconcile"), int(bool(orphan)))
        if orphan and orphan != "invisible":
            self.assertEqual(commands.count("stop-endpoint"), 1)
            self.assertEqual(commands[commands.index("stop-endpoint")+1:],
                             ["sessions", "usage", "usage", "sessions"])
            self.assertEqual(bool(allocator.endpoints), not clear)
        if clear:
            self.assertNotIn("teardown_error", report)
            self.assertNotIn("orphan_notebook_ids", report)
        else:
            self.assertIn("teardown_error", report)
            if orphan:
                self.assertEqual(report["orphan_notebook_ids"], [notebook])
        rendered = raw_report + stderr.getvalue() + "\n".join(log.output)
        for value in (sensitive, "Authorization:", "Cookie:", "X-Colab-XSRF-Token:"):
            self.assertFalse(value in rendered, "sensitive diagnostic emitted")

    def test_capacity_refusal_clears_when_both_provider_views_are_empty(self):
        self.check_provider_failure("ColabRequestError", 412, f.broker.REFUSAL, "capacity_refused",
                                    max_attempts=3, used=1)

    def test_retry_failures_persist_attempts_and_orphan_while_holding_lock(self):
        for used in (1, 3):
            with self.subTest(used=used):
                self.args.approval = f"retry-{used}"
                self.check_provider_failure("ColabRequestError", 503, f.broker.POST, "allocation_uncertain",
                                            max_attempts=3, used=used, orphan="invisible", fresh=True)
                f.spend_lock.SpendLock().release(run_id=f"foundry-{self.args.approval}", holder="foundry")

    def test_http_429_and_503_retain_lock_even_when_both_views_are_empty(self):
        for status in (429, 503):
            with self.subTest(status=status):
                self.args.approval = f"test-{status}"
                self.check_provider_failure("ColabRequestError", status, f.broker.POST, "allocation_uncertain")
                f.spend_lock.SpendLock().release(run_id=f"foundry-{self.args.approval}", holder="foundry")

    def test_precheck_failure_reports_no_submission(self):
        self.check_provider_failure("TimeoutError", None, f.broker.NO_POST, "allocation_not_submitted")

    def test_transport_disconnect_retains_lock_even_when_both_views_are_empty(self):
        for fresh in (False, True):
            with self.subTest(fresh=fresh):
                self.args.approval = f"disconnect-{fresh}"
                self.check_provider_failure("RemoteDisconnected", None, f.broker.POST,
                                            "allocation_uncertain", orphan="invisible", fresh=fresh)
                f.spend_lock.SpendLock().release(run_id=f"foundry-{self.args.approval}", holder="foundry")

    def test_http_503_matched_orphan_stop_error_retains_lock_after_empty_views(self):
        for stop in ("timeout", "failure"):
            with self.subTest(stop=stop):
                self.args.approval = f"test-stop-{stop}"
                self.check_provider_failure("ColabRequestError", 503, f.broker.POST,
                                            "allocation_uncertain", orphan=stop)
                f.spend_lock.SpendLock().release(run_id=f"foundry-{self.args.approval}", holder="foundry")

    def test_http_503_matched_orphan_confirmed_stop_releases_lock(self):
        self.check_provider_failure("ColabRequestError", 503, f.broker.POST,
                                    "allocation_uncertain", orphan="stopped")

    def test_http_503_invisible_orphan_persists_notebook_and_primary_failure(self):
        self.check_provider_failure("ColabRequestError", 503, f.broker.POST,
                                    "allocation_uncertain", orphan="invisible")

    def test_example_sweep_complete_and_comparable(self):
        workload = spec() | dict(slots=16, benchmark=True, chains=list(f.examples()))
        workload = f.prepare(workload)
        self.args.digest = f.plan(workload)["digest"]
        fake = self.fixture()
        with patch.object(f,"infer",side_effect=lambda state, lease, spec, prompt:
                          dict(output="trial", generated=4, input=24)):
            result = f.execute(workload, self.args, fake)
        self.assertEqual([s["width"] for s in result["stages"]],[1,4,8,16])
        self.assertTrue(all(s["validated"] == 32 and s["correct"] == 0 for s in result["stages"]))
        self.assertEqual(len(fake.stops),1)

    def test_profile_pins_and_bootstrap(self):
        import base64, zlib
        import foundry_bootstrap as guest
        for profile, (slots, _) in f.PROFILES.items():
            tier, model, config = f.config(f.prepare(spec() | dict(profile=profile,slots=slots)))
            command = config.models[model].argv
            data = command[3].split("'")[1]
            self.assertEqual(zlib.decompress(base64.b64decode(data)),Path(guest.__file__).read_bytes())
            self.assertEqual(config.models[model].tiers,(tier,))
            self.assertEqual(command[-2],str(slots))
        for sha in [*guest.ARCHIVES.values(), *(d[1] for d in guest.WEIGHTS.values())]:
            self.assertRegex(sha, r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
