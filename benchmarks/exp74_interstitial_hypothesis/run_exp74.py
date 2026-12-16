#!/usr/bin/env python3
"""Run the Exp 74 preregistered offline mock and emit JSON and Markdown."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Generator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

REPO = Path(__file__).resolve().parents[2]
if __package__ in (None, ""):
    sys.path.insert(0, str(REPO))

from benchmarks.exp74_interstitial_hypothesis.codec import (  # noqa: E402
    HopState, LoweringFailure, Retraction, SemanticIR, apply_update, extract_nav_edges, lower, project_ce, render, semantic_equal, transition,
)
from benchmarks.exp74_interstitial_hypothesis.fixtures import ARM_IDS, DEV, HERE, HOLDOUT, Case, load_cases, prompt  # noqa: E402
from benchmarks.exp74_interstitial_hypothesis.paired_stats import bh_adjust, exact_mcnemar, rate_obj, token_comparison  # noqa: E402

BINARY = ("exact_accuracy", "retraction_fidelity", "conflict_alternative_support_fidelity")
TOKEN_METRIC = "cumulative_token_cost"
SCENARIOS = (
    "clean", "fenced", "repairable", "failed_repair", "authority_drift",
    "conflict_loss", "unrelated_loss", "dangling_reference",
)
TOKEN = re.compile(r"\w+|[^\w\s]", re.UNICODE)
FENCE = re.compile(r"```(?:text)?\n(.*?)\n```", re.DOTALL)
SYSTEM = ("Relay Controlled English under the shared rubric. Emit a strict plain-text document "
          "without wrappers, or exactly ABSTAIN.")
DECODING = {
    "temperature": 0.0, "top_p": 1.0, "seed": 42, "stop": ["<|im_end|>", "<|endoftext|>"],
    "max_context_tokens": 8192, "max_completion_tokens": 2048,
}
SLICE_HOLDOUT_CHAINS = (75, 75, 74)
SLICE_MAX_CU = 12
SLICE_MAX_MINUTES = 150
GLOBAL_CU_STOP = 33
EVENTS = ("explicit_abstain", "lowering_error", "transition_gate_stop", "render_integrity_stop",
          "transition_invariant_stop", "transport_error")


def known_wrapper(text: str) -> str:
    wrapped = FENCE.fullmatch(text.strip())
    return wrapped[1] if wrapped else text


def facts(text: str) -> Counter[str]:
    """An independent observable-fact inventory from explicit CE field lines."""
    return Counter(" ".join(line.split()).replace("omitted (default durable)", "explicit durable")
                   for line in text.splitlines() if line.lstrip().startswith("- "))


@dataclass(frozen=True)
class Request:
    prompt: str
    previous: str
    hop: int
    update: Retraction | None
    rejected: str | None = None

    @property
    def messages(self) -> list[dict[str, str]]:
        return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": self.prompt}]

    @property
    def decoding(self) -> dict[str, Any]:
        return {**DECODING, "stop": DECODING["stop"].copy()}


@dataclass(frozen=True)
class ServingReceipt:
    """Backend receipt. Unknown incurred usage remains null."""
    completion: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    cached_tokens: int | None  # Subset of prompt tokens, including on cache hits.
    latency_ms: int
    cu_micros: int | None
    failure: str | None = None
    finish_reason: str | None = None


class Agent(Protocol):
    def __call__(self, request: Request) -> str | ServingReceipt: ...


def mock_prompt_tokens(request: Request) -> int:
    envelope = json.dumps(request.messages, ensure_ascii=False, separators=(",", ":"))
    return len(TOKEN.findall(envelope))


@dataclass(frozen=True)
class MockAgent:
    scenario: str

    def __call__(self, request: Request) -> str:
        if request.rejected is not None:
            if self.scenario == "repairable":
                return request.rejected.removesuffix("\nRelay confirmed.")
            if self.scenario == "fenced":
                return known_wrapper(request.rejected)
            return request.rejected

        text = request.previous
        if request.update:
            try:
                before = lower(known_wrapper(text))
                updated = render(apply_update(before, request.update))
            except LoweringFailure:
                return text
            if known_wrapper(text) != text:
                text = f"```text\n{updated}\n```"
            else:
                text = updated
        if request.hop == 2:
            if self.scenario == "fenced":
                return f"```text\n{text}\n```"
            if self.scenario in ("repairable", "failed_repair"):
                return text + "\nRelay confirmed."
            if self.scenario == "authority_drift":
                return text.replace("issuer_a", "issuer_other")
            if self.scenario == "dangling_reference":
                return text.replace("p follows from a and b", "p follows from a and unknown_premise")
        if request.hop == 4:
            if self.scenario == "conflict_loss":
                return re.sub(r"\n- Conflict: [^\n]+", "", text, count=1)
            if self.scenario == "unrelated_loss":
                return re.sub(r"(?m)^- Absence: [^\n]+", "- Absence: none", text, count=1)
        return text


@dataclass
class Attempt:
    prompt_tokens: int | None
    completion_tokens: int | None
    cached_tokens: int | None = 0
    token_accounting_source: str = "mock_lexical"
    latency_ms: int | None = 0
    cu_micros: int | None = 0
    context_prompt_tokens: int | None = None
    failure_receipt: str | None = None
    event: str | None = None
    is_repair: bool = False
    lowering_checked: bool = False
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    visible_gold_facts: int = 0
    lost_in_lowering: int = 0
    lossy_accepted_facts: int = 0
    accepted_lowering: bool = False
    transition_checked: bool = False
    transition_accepted: bool = False
    transition_conserved: bool = False
    render_checked: bool = False
    render_conserved: bool = False


@dataclass
class Hop:
    index: int
    attempts: list[Attempt] = field(default_factory=list)
    output: SemanticIR | None = None


@dataclass
class Result:
    hops: list[Hop] = field(default_factory=list)
    scores: dict[str, int] = field(default_factory=dict)
    status: str = "complete"
    provenance: tuple[str, ...] = ()

    def attempts(self) -> list[Attempt]:
        return [attempt for hop in self.hops for attempt in hop.attempts]

    def token_total(self) -> int | None:
        attempts = self.attempts()
        if any(a.prompt_tokens is None or a.completion_tokens is None for a in attempts):
            return None
        return sum(a.prompt_tokens + a.completion_tokens for a in attempts)


def _request(agent: Agent, request: Request, serving_tokenizer: Callable[[Request], int] | None
             ) -> tuple[str | None, Attempt]:
    start = time.monotonic()
    source = "mock_lexical" if serving_tokenizer is None else "serving_tokenizer"
    repair = request.rejected is not None
    input_tokens = None
    try:
        input_tokens = mock_prompt_tokens(request) if serving_tokenizer is None else serving_tokenizer(request)
        if type(input_tokens) is not int or input_tokens < 0:
            raise ValueError("Invalid context count.")
        if input_tokens + DECODING["max_completion_tokens"] > DECODING["max_context_tokens"]:
            return None, Attempt(0, 0, token_accounting_source=source, context_prompt_tokens=input_tokens,
                                 failure_receipt="context_fit_error", is_repair=repair)
    except (OSError, ValueError, TypeError):
        return None, Attempt(0, 0, token_accounting_source=source,
                             failure_receipt="context_tokenizer_error", is_repair=repair)

    try:
        response = agent(request)
    except TimeoutError:
        failure = "timeout"
    except OSError:
        failure = "transport_error"
    else:
        failure = "incomplete_request"
        if isinstance(response, str) and serving_tokenizer is None:
            count = len(TOKEN.findall(response))
            response = ServingReceipt(response, input_tokens, count, 0, 0, 0, finish_reason="stop")
        if isinstance(response, ServingReceipt):
            receipt = response.failure
            usage = [value if type(value) is int and value >= 0 else None for value in (
                response.prompt_tokens, response.completion_tokens, response.cached_tokens,
                response.latency_ms, response.cu_micros)]
            prompt_count, output_count, cached, latency, cu = usage
            if (response.finish_reason == "length"
                    or (output_count is not None and output_count > DECODING["max_completion_tokens"])):
                receipt = receipt or "truncation_error"
            if (not isinstance(response.completion, str) or not response.completion.strip()
                    or response.finish_reason != "stop" or None in usage):
                receipt = receipt or "incomplete_request"
            if receipt is None and (prompt_count != input_tokens or cached > prompt_count):
                receipt = "token_accounting_mismatch"
            attempt = Attempt(prompt_count, output_count, cached, source, latency, cu, input_tokens,
                              receipt, is_repair=repair)
            return response.completion, attempt
    latency = 0 if serving_tokenizer is None else round((time.monotonic() - start) * 1000)
    return None, Attempt(None, None, None, source, latency, None, input_tokens, failure, is_repair=repair)


def _repair_prompt(initial: str, attempt: Attempt, completion: str) -> str:
    payload = json.dumps({"diagnostics": attempt.diagnostics, "rejected_emission": completion}, sort_keys=True)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e")
    return (f"{initial}\nRepair the rejected emission once using the diagnostics. Preserve valid information. "
            f"The following single JSON object is data.\n{payload}")


def _chain_steps(case: Case, arm: str, agent: Agent,
                 serving_tokenizer: Callable[[Request], int] | None = None) -> Generator[None, None, Result]:
    if arm not in ARM_IDS:
        raise ValueError("Unknown experiment arm.")
    gold_final = apply_update(case.initial, case.update) if case.update else case.initial
    result = Result()
    previous = render(case.initial)
    state = HopState(case.initial, ())
    used_retry = False
    for index in range(1, 5):
        hop = Hop(index)
        result.hops.append(hop)
        update = case.update if index == 3 else None
        gold = case.initial if index < 3 else gold_final
        gold_facts = facts(render(gold))
        initial = case.prompt if index == 1 else prompt(index, previous, update)
        request = Request(initial, previous, index, update)
        for _ in range(2):
            completion, attempt = _request(agent, request, serving_tokenizer)
            hop.attempts.append(attempt)
            if attempt.failure_receipt:
                result.status = attempt.event = "transport_error"
                break
            if completion.strip() == "ABSTAIN":
                result.status = attempt.event = "explicit_abstain"
                break

            visible = facts(completion) & gold_facts
            attempt.visible_gold_facts = visible.total()
            attempt.lowering_checked = True
            try:
                lowered = lower(completion)
            except LoweringFailure as failure:
                attempt.lost_in_lowering = attempt.visible_gold_facts
                attempt.diagnostics = [asdict(item) for item in failure.diagnostics]
                attempt.event = "lowering_error"
                if arm == "B0":
                    previous = completion
                    break
                if arm != "H2" or used_retry:
                    result.status = "lowering_error"
                    break
                used_retry = True
                request = Request(_repair_prompt(initial, attempt, completion), previous, index, update, completion)
                continue

            attempt.accepted_lowering = True
            if arm == "B0":
                previous, hop.output = completion, lowered
                break
            try:
                # The pre-transition projection isolates lowering from later failures.
                attempt.lossy_accepted_facts = (visible - facts(project_ce(lowered))).total()
                attempt.lost_in_lowering = attempt.lossy_accepted_facts
                attempt.transition_checked = True
                next_state = transition(state, lowered, update)
                attempt.transition_accepted = True
                attempt.transition_conserved = semantic_equal(next_state.ir, gold)
                if not attempt.transition_conserved:
                    result.status = attempt.event = "transition_invariant_stop"
                    break
                attempt.render_checked = True
                previous = render(next_state.ir)
                attempt.render_conserved = lower(previous) == next_state.ir
            except LoweringFailure as failure:
                attempt.diagnostics = [asdict(item) for item in failure.diagnostics]
                render_failed = attempt.render_checked or any(d.code == "render_loss" for d in failure.diagnostics)
                result.status = attempt.event = "render_integrity_stop" if render_failed else "transition_gate_stop"
                break
            if not attempt.render_conserved:
                result.status = attempt.event = "render_integrity_stop"
                attempt.diagnostics = [{"code": "render_loss", "field": "document",
                                        "message": "Rendered output does not match accepted IR."}]
                break
            state = next_state
            result.provenance = state.provenance
            hop.output = state.ir
            break
        if result.status != "complete":
            break
        yield

    finals = {hop.index: hop.output for hop in result.hops}
    second, third, fourth = (finals.get(i) for i in (2, 3, 4))
    result.scores["exact_accuracy"] = int(fourth is not None and semantic_equal(fourth, gold_final))
    if case.update:
        target = next(claim.target for claim in case.initial.claims if claim.claim_id == case.update.claim_id)
        result.scores["retraction_fidelity"] = int(
            second is not None and _claim_state(second, target) == _claim_state(case.initial, target)
            and all(stage is not None and _claim_state(stage, target) == _claim_state(gold_final, target)
                    for stage in (third, fourth))
        )
    else:
        result.scores["retraction_fidelity"] = int(third is not None and fourth is not None
                                                 and all(not ir.core["header"]["f"]["inv"] for ir in (third, fourth)))
    result.scores["conflict_alternative_support_fidelity"] = int(
        all(stage is not None and _relation_state(stage) == _relation_state(gold_final)
            for stage in (third, fourth))
    )
    return result


def run_chain(case: Case, arm: str, agent: Agent,
              serving_tokenizer: Callable[[Request], int] | None = None) -> Result:
    steps = _chain_steps(case, arm, agent, serving_tokenizer)
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


def _claim_state(ir: SemanticIR, target: str) -> tuple[object, ...]:
    claims = [claim for claim in ir.claims if claim.target == target]
    inv = ir.core["header"]["f"]["inv"]
    edges = [edge for edge in extract_nav_edges(ir.core) if edge["target"] == target]
    testimony = [marker for marker in ir.core["markers"]
                 if marker["k"] == "hearsay" and marker["f"]["subject"] == target]
    return claims, [claim.claim_id for claim in claims if claim.claim_id in inv], edges, testimony


def _relation_state(ir: SemanticIR) -> tuple[object, ...]:
    retracted = set(ir.core["header"]["f"]["inv"])
    relevant = {claim_id for relation in ir.conflicts for claim_id in relation}
    live_branches = tuple((head, branch) for head, branch in ir.support
                          if not retracted.intersection((head, *branch)))
    relevant.update(claim_id for head, branch in live_branches for claim_id in (head, *branch))
    claims = tuple(claim for claim in ir.claims if claim.claim_id in relevant)
    symbols = {claim.target for claim in claims}
    edges = [edge for edge in extract_nav_edges(ir.core) if edge["target"] in symbols]
    return ir.conflicts, ir.support, live_branches, claims, edges


def lowering_metrics(results: list[Result]) -> dict[str, Any]:
    hops = [hop for result in results for hop in result.hops]
    attempts = [attempt for result in results for attempt in result.attempts()]
    retries = [hop.attempts[1] for hop in hops if len(hop.attempts) == 2]

    def failed(hop: Hop) -> bool:
        return hop.attempts[0].event == "lowering_error"

    visible = sum(a.visible_gold_facts for a in attempts)
    accepted_visible = sum(a.visible_gold_facts for a in attempts if a.accepted_lowering)
    transitioned = sum(a.transition_accepted for a in attempts)
    rendered = sum(a.render_checked for a in attempts)
    return {
        "lowering_parse_fail_rate": {
            "hop": rate_obj(sum(failed(hop) for hop in hops), len(hops)),
            "chain": rate_obj(sum(any(failed(hop) for hop in r.hops) for r in results), len(results)),
            "attempt": rate_obj(sum(a.event == "lowering_error" for a in attempts),
                                sum(a.lowering_checked for a in attempts)),
            "terminal_chain": rate_obj(sum(r.status == "lowering_error" for r in results), len(results)),
        },
        "lowering_loss_rate": {
            "all_attempts": rate_obj(sum(a.lost_in_lowering for a in attempts), visible),
            "accepted_only": rate_obj(sum(a.lossy_accepted_facts for a in attempts), accepted_visible),
            "rejected_visible_facts": sum(a.visible_gold_facts for a in attempts if not a.accepted_lowering),
        },
        "ir_transition_acceptance_rate": rate_obj(transitioned, sum(a.transition_checked for a in attempts)),
        "ir_transition_conservation_rate": rate_obj(sum(a.transition_conserved for a in attempts), transitioned),
        "render_roundtrip_conservation_rate": rate_obj(sum(a.render_conserved for a in attempts), rendered),
        "repair_recovery_rate": rate_obj(sum(a.accepted_lowering for a in retries), len(retries)),
        "repair_token_overhead": {
            "n_retries": len(retries),
            "prompt": sum(a.prompt_tokens or 0 for a in retries),
            "completion": sum(a.completion_tokens or 0 for a in retries),
            "total": sum((a.prompt_tokens or 0) + (a.completion_tokens or 0) for a in retries),
            "unknown_token_attempts": sum(a.prompt_tokens is None or a.completion_tokens is None for a in retries),
        },
        "diagnostic_counts": dict(Counter(d["code"] for a in attempts for d in a.diagnostics)),
    }


def accounting(attempts: list[Attempt]) -> dict[str, int]:
    totals = {"attempts": len(attempts), "repairs": sum(a.is_repair for a in attempts)}
    for key in ("prompt_tokens", "completion_tokens", "cached_tokens", "latency_ms", "cu_micros"):
        values = [getattr(a, key) for a in attempts]
        totals[key] = sum(value for value in values if value is not None)
        totals[f"{key}_unknown_attempts"] = values.count(None)
    return totals


def arm_order(index: int) -> tuple[str, ...]:
    offset = index % len(ARM_IDS)
    return ARM_IDS[offset:] + ARM_IDS[:offset]


def paired_chain(case: Case, scenario: str, index: int,
                 agents: dict[str, Agent] | None = None, *,
                 serving_tokenizer: dict[str, Callable[[Request], int]] | None = None) -> dict[str, Any]:
    """Interleave arms by hop, keeping any diagnostic repair in its hop slot."""
    order = arm_order(index)
    steps = {arm: _chain_steps(case, arm, agents[arm] if agents is not None else MockAgent(scenario),
                               serving_tokenizer[arm] if serving_tokenizer is not None else None)
             for arm in order}
    results = {}
    while steps:
        for arm, chain in list(steps.items()):
            try:
                next(chain)
            except StopIteration as done:
                del steps[arm]
                result = done.value
                attempts = result.attempts()
                if serving_tokenizer is not None and result.status in (
                        "transport_error", "render_integrity_stop", "transition_invariant_stop"):
                    raise ValueError(attempts[-1].failure_receipt or result.status)
                results[arm] = {
                    "status": result.status, "scores": result.scores, "ir_provenance": list(result.provenance),
                    "accounting": accounting(attempts),
                    "token_accounting_source": sorted({a.token_accounting_source for a in attempts}),
                    "hops": [{"index": hop.index, "evaluable": hop.output is not None,
                              "output_ce": project_ce(hop.output) if hop.output is not None else None,
                              "attempts": [asdict(a) for a in hop.attempts]} for hop in result.hops],
                }
    return {"case_id": case.case_id, "scenario": scenario, "arm_order": list(order), "arms": results}


def _restore(row: dict[str, Any]) -> Result:
    return Result([Hop(h["index"], [Attempt(**a) for a in h["attempts"]],
                       lower(h["output_ce"]) if h["evaluable"] else None) for h in row["hops"]],
                  row["scores"], row["status"], tuple(row["ir_provenance"]))


def efficiency_decision(tests: dict[str, Any], selected_deltas: list[int]) -> dict[str, Any]:
    for metric, test in tests.items():
        favorable = (test["mean_delta"] is not None and test["mean_delta"] < 0 if metric == TOKEN_METRIC
                     else test["n10"] > test["n01"])
        test["favorable_direction"] = favorable
        test["favorable_rejection"] = favorable and test["p_bh"] <= 0.05
    selected_mean = sum(selected_deltas) / len(selected_deltas) if selected_deltas else None
    return {
        "all_assigned_incurred_cost": tests[TOKEN_METRIC]["favorable_rejection"],
        "all_three_quality_endpoints_improve": all(tests[metric]["favorable_rejection"] for metric in BINARY),
        "survivor_selected_secondary": {
            "n": len(selected_deltas), "mean_delta": selected_mean, "deltas": selected_deltas,
        },
        "joint_efficiency_improvement": (all(test["favorable_rejection"] for test in tests.values())
                                         and selected_mean is not None and selected_mean < 0),
    }


def panel(chains: list[dict[str, Any]]) -> dict[str, Any]:
    results = {arm: [_restore(chain["arms"][arm]) for chain in chains] for arm in ARM_IDS}
    per_arm = {}
    families = {}
    for arm, rows in results.items():
        attempts = [attempt for row in rows for attempt in row.attempts()]
        per_arm[arm] = {
            "outcomes": {metric: rate_obj(sum(row.scores[metric] for row in rows), len(rows)) for metric in BINARY},
            "tokens": {"prompt": sum(a.prompt_tokens or 0 for a in attempts),
                       "completion": sum(a.completion_tokens or 0 for a in attempts),
                       "cumulative": sum(row.token_total() for row in rows)
                       if all(row.token_total() is not None for row in rows) else None},
            "accounting": accounting(attempts),
            "statuses": dict(Counter(row.status for row in rows)),
            "event_chain_rates": {event: rate_obj(sum(any(a.event == event for a in row.attempts())
                                                       for row in rows), len(rows)) for event in EVENTS},
            "evaluable_hop4": rate_obj(sum(row.hops[-1].index == 4 and row.hops[-1].output is not None
                                          for row in rows), len(rows)),
            "lowering": lowering_metrics(rows) if arm != "B0" else None,
            "baseline_evaluation_diagnostics": (
                dict(Counter(d["code"] for a in attempts for d in a.diagnostics)) if arm == "B0" else None
            ),
        }
        if arm == "B0":
            continue
        baseline = results["B0"]
        tests = {
            metric: exact_mcnemar([row.scores[metric] for row in rows], [row.scores[metric] for row in baseline])
            for metric in BINARY
        }
        pairs = list(zip(rows, baseline))
        costs = [(a.token_total(), b.token_total()) for a, b in pairs]
        complete_cost = all(a is not None and b is not None for a, b in costs)
        tests[TOKEN_METRIC] = token_comparison([a - b for a, b in costs] if complete_cost else [])
        tests[TOKEN_METRIC]["all_assigned_cost_complete"] = complete_cost
        for test, adjusted in zip(tests.values(), bh_adjust([test["p_value"] for test in tests.values()])):
            test["p_bh"] = adjusted
        paired_completions = [a_cost - b_cost for (a, b), (a_cost, b_cost) in zip(pairs, costs, strict=True)
                              if a_cost is not None and b_cost is not None
                              and a.hops[-1].index == b.hops[-1].index == 4
                              and a.hops[-1].output is not None and b.hops[-1].output is not None]
        families[arm] = {"m": 4, "alpha": 0.05, "baseline": "B0", "tests": tests,
                         "efficiency_decision": efficiency_decision(tests, paired_completions)}
    return {"n": len(chains), "arms": per_arm, "families": families, "chains": chains}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def pins() -> dict[str, str]:
    def files(names: tuple[str, ...]) -> str:
        return _digest({name: hashlib.sha256((HERE / name).read_bytes()).hexdigest() for name in names})

    return {
        "prereg": files(("prereg.json",)),
        "config": files(("run_exp74.py", "codec.py", "paired_stats.py", "fixtures.py", "rubric.txt")),
        "fixtures": files(("holdout.jsonl", "dev.jsonl", "slice_manifest.json")),
    }


def _atomic_json(path: Path, value: Any) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, separators=(",", ":"), allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _initial_progress() -> dict[str, Any]:
    return {
        "next_chain": 0, "rotation_offset": 0, "chain_digest": "",
        "accounting": accounting([]),
        "safety_gate": {"examined": 0, "status": "pending", "arms": {
            arm: {"initial_lowering_rejection": 0, "terminal_lowering_error": 0}
            for arm in ARM_IDS if arm != "B0"
        }},
    }


def _record_chain(progress: dict[str, Any], row: dict[str, Any]) -> str | None:
    progress["next_chain"] += 1
    progress["rotation_offset"] = progress["next_chain"] % len(ARM_IDS)
    progress["chain_digest"] = _digest([progress["chain_digest"], row])
    for arm in row["arms"].values():
        for key, count in arm["accounting"].items():
            progress["accounting"][key] += count
    gate = progress["safety_gate"]
    if gate["examined"] < 8:
        gate["examined"] += 1
        for arm, counts in gate["arms"].items():
            result = row["arms"][arm]
            counts["initial_lowering_rejection"] += any(h["attempts"][0]["event"] == "lowering_error"
                                                       for h in result["hops"])
            counts["terminal_lowering_error"] += result["status"] == "lowering_error"
        if gate["examined"] == 8:
            failed = any(c["initial_lowering_rejection"] >= 4 or c["terminal_lowering_error"] >= 2
                         for c in gate["arms"].values())
            gate["status"] = "failed" if failed else "passed"
    if gate["status"] == "failed":
        return "safety_gate_failed"
    if any(arm["status"] in ("render_integrity_stop", "transition_invariant_stop", "transport_error")
           for arm in row["arms"].values()):
        return "integrity_or_serving_abort"
    if progress["accounting"]["cu_micros_unknown_attempts"]:
        return "unknown_spend"
    if progress["accounting"]["cu_micros"] >= GLOBAL_CU_STOP * 1_000_000:
        return "global_cu_stop"
    return None


def _holdout(cases: list[Case], start: int, end: int, progress: dict[str, Any],
             commit: Callable[[int, dict[str, Any], str | None], None]) -> list[dict[str, Any]]:
    rows = []
    for index in range(start, end):
        row = paired_chain(cases[index], "clean", index)
        abort = _record_chain(progress, row)
        rows.append(row)
        commit(index, row, abort)
        if abort:
            raise ValueError(f"Holdout aborted at {row['case_id']} ({abort}).")
    return rows


def checkpoint_holdout(path: Path, cases: list[Case], frozen: dict[str, str], *,
                       resume: bool, slice_id: str | None, max_chains: int | None
                       ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Append a whole-chain prefix under one distinct slice receipt per invocation."""
    if not resume:
        path.mkdir(parents=True, exist_ok=False)
    state_path = path / "state.json"
    with (path / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rows = []
        progress = _initial_progress()
        if resume:
            state = _read_json(state_path)
            if state["schema"] != "exp74/mock-checkpoint/v1" or state["pins"] != frozen:
                raise ValueError("Checkpoint prereg/config/fixture digest mismatch.")
            if state["status"] not in ("planned_pause", "complete"):
                raise ValueError("Checkpoint is active or aborted. An interrupted slice cannot be resumed.")
            count = state["progress"]["next_chain"]
            if not 0 <= count <= len(cases) or (state["status"] == "complete") != (count == len(cases)):
                raise ValueError("Checkpoint chain count does not match its status.")
            if {p.name for p in path.glob("chain-*.json")} != {f"chain-{i:03}.json" for i in range(count)}:
                raise ValueError("Checkpoint chain files do not form the recorded prefix.")
            slices = state["slices"]
            ends = [entry["end"] for entry in slices]
            if (not 1 <= len(slices) <= len(SLICE_HOLDOUT_CHAINS)
                    or len({entry["id"] for entry in slices}) != len(slices)
                    or [entry["start"] for entry in slices] != [0, *ends[:-1]]
                    or ends[-1] != count or ends != sorted(set(ends))
                    or any(entry["end"] <= entry["start"] or entry["max_cu"] != SLICE_MAX_CU
                           or entry["max_minutes"] != SLICE_MAX_MINUTES for entry in slices)
                    or (len(slices) == len(SLICE_HOLDOUT_CHAINS)) != (count == len(cases))):
                raise ValueError("Checkpoint slice receipts do not match the bounded schedule.")
            for index, case in enumerate(cases[:count]):
                row = _read_json(path / f"chain-{index:03}.json")
                if (row["case_id"] != case.case_id or row["scenario"] != "clean"
                        or set(row["arms"]) != set(ARM_IDS) or row["arm_order"] != list(arm_order(index))
                        or _record_chain(progress, row)):
                    raise ValueError("Checkpoint paired prefix is invalid.")
                rows.append(row)
            for entry in slices:
                subtotal = accounting([])
                for row in rows[entry["start"]:entry["end"]]:
                    for arm in row["arms"].values():
                        for key, count in arm["accounting"].items():
                            subtotal[key] += count
                if entry.get("accounting") != subtotal:
                    raise ValueError("Checkpoint slice accounting mismatch.")
            if progress != state["progress"]:
                raise ValueError("Checkpoint paired prefix does not match its progress digest or accounting.")
            if state["status"] == "complete":
                if slice_id is not None:
                    raise ValueError("Completed checkpoint has no further slices. Omit --slice-id to export.")
                return rows, progress
        else:
            state = {"schema": "exp74/mock-checkpoint/v1", "pins": frozen, "slices": []}

        used = len(state["slices"])
        if not slice_id or any(entry["id"] == slice_id for entry in state["slices"]):
            raise ValueError("A fresh --slice-id is required for every scheduled slice.")
        if used >= len(SLICE_HOLDOUT_CHAINS):
            raise ValueError("The bounded slice schedule is exhausted.")
        start = len(rows)
        remaining = len(cases) - start
        future = len(SLICE_HOLDOUT_CHAINS) - used - 1
        limit = max_chains if max_chains is not None else (
            min(SLICE_HOLDOUT_CHAINS[used], remaining - future) if future else remaining
        )
        if limit < 1 or limit > remaining - future or (not future and limit != remaining):
            raise ValueError("Chain limit must leave at least one chain per future slice and finish on the final slice.")
        receipt = {"id": slice_id, "start": start, "end": start + limit,
                   "max_cu": SLICE_MAX_CU, "max_minutes": SLICE_MAX_MINUTES}
        state["slices"].append(receipt)
        state.update(status="active", progress=progress)
        _atomic_json(state_path, state)
        opening = progress["accounting"].copy()

        def commit(index: int, row: dict[str, Any], abort: str | None) -> None:
            _atomic_json(path / f"chain-{index:03}.json", row)
            if abort:
                state.update(status="aborted", abort_reason=abort)
            _atomic_json(state_path, state)

        rows.extend(_holdout(cases, start, start + limit, progress, commit))
        receipt["accounting"] = {key: value - opening[key] for key, value in progress["accounting"].items()}
        state["status"] = "complete" if len(rows) == len(cases) else "planned_pause"
        _atomic_json(state_path, state)
        return rows, progress


def summary(report: dict[str, Any]) -> str:
    lines = ["# Exp 74 offline mock", "", "0.00 CU, $0 live spend, zero GPU loads. "
             "Mock token units count word runs and punctuation. Synthetic test results only."]
    for name, data in report["panels"].items():
        lines.extend(["", f"## {name.replace('_', ' ').capitalize()} ({data['n']} chains)", "",
                      "| Arm | Hop-4 exact | Retraction | Conflict/support | Mock token units |",
                      "| --- | ---: | ---: | ---: | ---: |"])
        for arm, result in data["arms"].items():
            rates = []
            for metric in BINARY:
                outcome = result["outcomes"][metric]
                low, high = outcome["wilson95"]
                rates.append(f"{outcome['k']}/{outcome['n']} [{low:.1%}, {high:.1%}]")
            lines.append(f"| {arm} | {' | '.join(rates)} | {result['tokens']['cumulative']} |")
        for arm, family in data["families"].items():
            adjusted = ", ".join(f"{metric} {test['p_bh']:.4g}" for metric, test in family["tests"].items())
            tokens = family["tests"][TOKEN_METRIC]
            lo, hi = tokens["bootstrap95"]
            diagnostics = data["arms"][arm]["lowering"]
            failures = diagnostics["lowering_parse_fail_rate"]["hop"]
            losses = diagnostics["lowering_loss_rate"]["all_attempts"]
            transitions = diagnostics["ir_transition_conservation_rate"]
            roundtrips = diagnostics["render_roundtrip_conservation_rate"]
            repair = diagnostics["repair_recovery_rate"]
            lines.extend(["", f"- **{arm} vs B0** BH-adjusted p-values ({adjusted}). Mean paired token delta "
                          f"{tokens['mean_delta']:.2f} [bootstrap 95% CI {lo:.2f}, {hi:.2f}].",
                          f"- **{arm} lowering** first-attempt failures {failures['k']}/{failures['n']} hops, "
                          f"visible facts lost {losses['k']}/{losses['n']}, "
                          f"conserved transitions {transitions['k']}/{transitions['n']}, "
                          f"render round trips {roundtrips['k']}/{roundtrips['n']}, "
                          f"repairs accepted {repair['k']}/{repair['n']} with "
                          f"{diagnostics['repair_token_overhead']['total']} additional token units."])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--mock", action="store_true")
    mode.add_argument("--live", action="store_true")
    parser.add_argument("--max-minutes", type=float)
    parser.add_argument("--max-cu", type=float)
    parser.add_argument("--checkpoint-path", type=Path, help="Directory for atomic paired-chain records.")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--slice-id", help="Distinct offline stand-in for a slice approval ID.")
    parser.add_argument("--max-chains", type=int, help="Number of whole holdout pairs to schedule in this mock slice.")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.live:
        parser.error("Live execution is disabled. This harness has no authorized, spend-lock-verified backend.")
    if args.max_minutes is not None or args.max_cu is not None:
        parser.error("Time and CU options require authorized live execution.")
    if args.checkpoint_path is None and (args.resume or args.slice_id or args.max_chains is not None):
        parser.error("Slice options require --checkpoint-path.")
    if args.checkpoint_path is not None and not args.resume and not args.slice_id:
        parser.error("A new checkpoint requires --slice-id.")
    try:
        manifest = json.loads((HERE / "slice_manifest.json").read_text(encoding="utf-8"))
        pinned = {row["id"]: row["sha256_32"] for row in manifest["items"]}
        if manifest["contract"] != "clean-slice-manifest/v1" or len(pinned) != manifest["n_cases"]:
            raise ValueError("Invalid holdout manifest.")
        gold = load_cases(HERE / "holdout.jsonl", pinned)
        dev = load_cases(HERE / "dev.jsonl")
        if len(gold) != HOLDOUT or len(dev) != DEV:
            raise ValueError("Frozen slice size mismatch.")
        if args.checkpoint_path is not None:
            gold_rows, progress = checkpoint_holdout(args.checkpoint_path, gold, pins(), resume=args.resume,
                                                     slice_id=args.slice_id, max_chains=args.max_chains)
            if len(gold_rows) < HOLDOUT:
                print(f"Exp 74 planned pause after {len(gold_rows)}/{HOLDOUT} whole pairs, 0.00 CU.")
                return 0
        else:
            progress = _initial_progress()
            gold_rows = _holdout(gold, 0, HOLDOUT, progress, lambda *_: None)
        dev_rows = [paired_chain(case, SCENARIOS[i % len(SCENARIOS)], i) for i, case in enumerate(dev)]
        report = {
            "schema": "exp74/mock-report/v2", "mode": "mock", "cu": 0.0, "usd": 0.0, "gpu_loads": 0,
            "confirmatory": False,
            "token_unit": "word_runs_and_punctuation",
            "holdout_execution": progress,
            "panels": {"gold_holdout": panel(gold_rows), "perturbed_dev": panel(dev_rows)},
        }
        for arm, result in report["panels"]["gold_holdout"]["arms"].items():
            if any(outcome["k"] != HOLDOUT for outcome in result["outcomes"].values()):
                raise ValueError(f"Gold conformance failed in {arm}.")
            if arm != "B0" and any(result["lowering"][metric]["k"] != HOLDOUT * 4 for metric in (
                "ir_transition_conservation_rate", "render_roundtrip_conservation_rate",
            )):
                raise ValueError(f"Deterministic conservation failed in {arm}.")
        args.out.mkdir(exist_ok=True, parents=True)
        outputs = {args.out / "report.json": json.dumps(report, indent=2, allow_nan=False) + "\n",
                   args.out / "summary.md": summary(report)}
        if any(path.exists() or path.is_symlink() for path in outputs):
            raise ValueError("Report destination already exists.")
        for path, content in outputs.items():
            with path.open("x", encoding="utf-8") as stream:
                stream.write(content)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as error:
        parser.exit(1, f"exp74: {error}\n")
    print(f"Exp 74 mock complete: {len(gold)} gold + {len(dev)} perturbed chains, 0.00 CU.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
