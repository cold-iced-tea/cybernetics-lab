"""No provider access. Real pairing, accounting, and checkpoint boundaries."""
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from benchmarks.exp74_interstitial_hypothesis import slice_runner as runner
from benchmarks.exp74_interstitial_hypothesis import run_exp74 as exp
from benchmarks.exp74_interstitial_hypothesis.serving import Agent


class SliceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = exp.load_cases(exp.HERE / "holdout.jsonl")

    def setUp(self):
        self.case = self.cases[0]
        self.request = exp.Request(self.case.prompt, exp.render(self.case.initial), 1, None)
        self.events = []
        self.lease = SimpleNamespace(started_at=time.monotonic(), model="qwen2.5-coder:7b")
        self.agent = Agent(None, self.lease, 3, self.events.append)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)

    def test_serving(self):
        def respond(path, body):
            if path == "/apply-template":
                self.assertEqual(body["messages"], self.request.messages)
                return {"prompt": "system + user + assistant prefix"}
            if path == "/tokenize":
                self.assertEqual(body, dict(content="system + user + assistant prefix",
                                            add_special=True, parse_special=True))
                return {"tokens": [1, 2]}
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(body, dict(model=self.lease.model, messages=self.request.messages,
                                        temperature=0, top_p=1.0, stop=exp.DECODING["stop"],
                                        max_tokens=2048, stream=False, seed=42))
            return dict(choices=[dict(message=dict(content="ABSTAIN"), finish_reason="stop")],
                        usage=dict(prompt_tokens=2, completion_tokens=1, prompt_tokens_details=dict(cached_tokens=1)))
        self.agent.post = respond
        _, attempt = exp._request(self.agent, self.request, self.agent.tokenize)
        self.assertIsNone(attempt.failure_receipt)
        self.assertEqual((attempt.prompt_tokens, attempt.cached_tokens), (2, 1))
        with self.assertRaises(ValueError):
            self.agent(self.request)

    def test_oversize(self):
        with patch.object(self.agent, "post", side_effect=[{"prompt":"x"}, {"tokens":[4]*6145}]) as post:
            _, attempt = exp._request(self.agent, self.request, self.agent.tokenize)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(attempt.failure_receipt, "context_fit_error")

    def test_stop_on_first_timeout(self):
        with patch.object(self.agent, "post", side_effect=[{"prompt":"x"}, {"tokens":[4]}, TimeoutError()]):
            with self.assertRaisesRegex(ValueError, "timeout"):
                exp.paired_chain(self.case, "live", 0, {a:self.agent for a in exp.ARM_IDS},
                                 serving_tokenizer={a:self.agent.tokenize for a in exp.ARM_IDS})
        self.assertIsNone(self.events[-1]["receipt"]["cu_micros"])

    def test_missing_cache_or_count_drift_or_truncation(self):
        for count, cached, finish in [(2, None, "stop"), (4, 1, "stop"), (2, 0, "length")]:
            doc = dict(choices=[dict(message=dict(content="ABSTAIN"), finish_reason=finish)],
                       usage=dict(prompt_tokens=count, completion_tokens=2,
                                  prompt_tokens_details=dict(cached_tokens=cached)))
            with patch.object(self.agent, "post", side_effect=[{"prompt":"x"}, {"tokens":[4, 5]}, doc]):
                _, attempt = exp._request(self.agent, self.request, self.agent.tokenize)
            self.assertTrue(attempt.failure_receipt)

    def test_global_safety_gate(self):
        p = exp._initial_progress()
        def reject(agent, request):
            return exp.ServingReceipt("bad", 1, 1, 0, 1, 1, finish_reason="stop")
        with patch.object(Agent, "tokenize", return_value=1), patch.object(Agent, "__call__", reject), \
                patch.object(runner, "seal"), self.assertRaisesRegex(ValueError, "safety_gate_failed"):
            runner.run_pairs(self.path, runner.plan(1, []), self.cases, p,
                             SimpleNamespace(_time_left=lambda _: 500), self.lease, 3)
        self.assertEqual(p["next_chain"], 8)
        self.assertEqual(p["accounting"]["repairs"], 8)
        self.assertFalse((self.path/"chain-008.json").exists())

    def test_budget_before_dispatch(self):
        with patch.object(runner, "seal"), self.assertRaisesRegex(ValueError, "projected"):
            runner.run_pairs(self.path, runner.plan(1, []), self.cases, exp._initial_progress(),
                             SimpleNamespace(_time_left=lambda _: 30), self.lease, 3)
        self.assertEqual((self.path/"attempts.jsonl").stat().st_size, 0)

    def test_full_schedule(self):
        def serve(agent, request):
            return exp.ServingReceipt(exp.MockAgent("clean")(request), 1, 1, 0, 1, 1, finish_reason="stop")
        def supervised(_, path, receipt, cases, progress):
            receipt.update(clear=True, seconds=7000, before=100, after=90, balance_delta_cu=10)
            return runner.run_pairs(path, receipt["plan"], cases, progress,
                                    SimpleNamespace(_time_left=lambda _: 500), self.lease, 3)
        with patch.object(Agent, "tokenize", return_value=1), patch.object(Agent, "__call__", serve), \
                patch.object(runner, "preflight"), patch.object(runner, "seal"), \
                patch.object(runner, "supervised", supervised):
            for number, end in enumerate([75, 150, 224], 1):
                rows, prior, progress = runner.restore(self.path, self.cases, number)
                report = runner.execute(None, self.path, runner.plan(number, prior), str(number),
                                        self.cases, rows, progress)
                self.assertEqual(report["pairs"], end)
        self.assertTrue((self.path / "3/analysis.json").exists())
        receipt = self.path / "1/receipt.json"
        record = exp._read_json(receipt)
        record["balance_delta_cu"] = 0
        exp._atomic_json(receipt, record)
        with self.assertRaises(ValueError):
            runner.restore(self.path, self.cases, 2)

    def test_drift_in_offline_slice_receipt(self):
        path = self.path / "check"
        exp.checkpoint_holdout(path, self.cases, exp.pins(), resume=False, slice_id="a", max_chains=1)
        state = exp._read_json(path/"state.json")
        state["slices"][0]["accounting"]["attempts"] += 1
        exp._atomic_json(path/"state.json", state)
        with self.assertRaisesRegex(ValueError, "slice accounting"):
            exp.checkpoint_holdout(path, self.cases, exp.pins(), resume=True, slice_id="b", max_chains=1)

    def test_broker_lifecycle_offline(self):
        # Optional integration with the exact Git-pinned runtime. No live account.
        import shutil
        import subprocess
        if not shutil.which("summonr") or subprocess.run(
                ["git", "cat-file", "-e", runner.BROKER], cwd=exp.REPO, capture_output=True).returncode:
            self.skipTest("local broker revision and Summonr required")
        with runner.runtime() as fw:
            broker = fw.broker
            for clean in (True, False):
                with self.subTest(clean=clean):
                    lock = fw.spend_lock.SpendLock(self.path / ("lock-" + str(clean)))
                    active = False
                    balance = 100
                    def usage(*_, **kwargs):
                        return broker.ProviderUsage(balance, 3 if active else 0, int(active), time.monotonic())

                    def allocate(_, session, tier, model, remaining):
                        nonlocal active
                        self.assertEqual(tier, "l4")
                        self.assertGreater(remaining(), 0)
                        active = True
                        return broker.Assignment("l4", "unused")

                    def stop(*_):
                        nonlocal active, balance
                        if not clean:
                            raise RuntimeError("mock provider")
                        active = False
                        balance -= 1
                        return usage()

                    def probe(_, lease):
                        lease.healthy = True
                        return True

                    receipt = dict(plan=runner.plan(1, []), approval="test", clear=False)
                    cls = broker.ColabAllocator
                    with patch.object(fw.spend_lock, "SpendLock", return_value=lock), \
                            patch.object(cls, "_run", side_effect=AssertionError("unexpected CLI")), \
                            patch.object(cls, "usage", usage), patch.object(cls, "sessions", return_value=[]), \
                            patch.object(cls, "allocate", allocate), patch.object(cls, "stop", stop), \
                            patch.object(broker.BoundedBroker, "probe", probe), \
                            patch.object(runner, "run_pairs", return_value=[]):
                        if clean:
                            runner.supervised(fw, self.path, receipt, [], {})
                            self.assertEqual(receipt["balance_delta_cu"], 1)
                        else:
                            with self.assertRaisesRegex(ValueError, "lock held"):
                                runner.supervised(fw, self.path, receipt, [], {})
                        self.assertEqual(receipt["clear"], clean)
                        self.assertEqual(bool(lock.status("colab")["active"]), not clean)
