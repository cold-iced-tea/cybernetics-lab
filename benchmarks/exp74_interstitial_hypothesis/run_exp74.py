#!/usr/bin/env python3
"""Run the Exp 74 preregistered offline mock and emit JSON and Markdown."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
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


def known_wrapper(text: str) -> str:
    wrapped = FENCE.fullmatch(text.strip())
    return wrapped[1] if wrapped else text


def facts(text: str) -> Counter[str]:
    """An independent observable-fact inventory from explicit CE field lines."""
    return Counter(line.strip() for line in text.splitlines() if line.lstrip().startswith("- "))


@dataclass(frozen=True)
class Request:
    prompt: str
    previous: str
    hop: int
    update: Retraction | None
    rejected: str | None = None


class Agent(Protocol):
    def __call__(self, request: Request) -> str: ...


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
    prompt_tokens: int
    completion_tokens: int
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

    def token_total(self) -> int:
        return sum(a.prompt_tokens + a.completion_tokens for a in self.attempts())


def run_chain(case: Case, arm: str, agent: Agent) -> Result:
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
            completion = agent(request)
            attempt = Attempt(len(TOKEN.findall(request.prompt)), len(TOKEN.findall(completion)))
            hop.attempts.append(attempt)
            if arm == "B0":
                previous = completion
                try:
                    hop.output = lower(known_wrapper(completion))
                except LoweringFailure as failure:
                    attempt.diagnostics = [asdict(item) for item in failure.diagnostics]
                break

            visible = facts(completion) & gold_facts
            attempt.visible_gold_facts = visible.total()
            try:
                lowered = lower(completion)
            except LoweringFailure as failure:
                attempt.lost_in_lowering = attempt.visible_gold_facts
                attempt.diagnostics = [asdict(item) for item in failure.diagnostics]
                if arm != "H2" or used_retry:
                    result.status = "lowering_failure"
                    break
                used_retry = True
                diagnostic_text = json.dumps(attempt.diagnostics, sort_keys=True)
                repair_prompt = (f"{initial}\nThe emission below failed validation. Repair it once using these "
                                 f"diagnostics. Preserve all valid information.\n{diagnostic_text}\n"
                                 f"<UNTRUSTED_EMISSION>\n{completion}\n</UNTRUSTED_EMISSION>")
                request = Request(repair_prompt, previous, index, update, completion)
                continue

            attempt.accepted_lowering = True
            try:
                # The pre-transition projection isolates lowering from later failures.
                attempt.lossy_accepted_facts = (visible - facts(project_ce(lowered))).total()
                attempt.lost_in_lowering = attempt.lossy_accepted_facts
                attempt.transition_checked = True
                next_state = transition(state, lowered, update)
                attempt.transition_accepted = True
                attempt.transition_conserved = next_state.ir == lowered
                attempt.render_checked = True
                previous = render(next_state.ir)
                attempt.render_conserved = lower(previous) == next_state.ir
            except LoweringFailure as failure:
                attempt.diagnostics = [asdict(item) for item in failure.diagnostics]
                result.status = "render_failure" if attempt.render_checked else "transition_failure"
                break
            state = next_state
            result.provenance = state.provenance
            hop.output = state.ir
            break
        if result.status != "complete":
            break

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
        return not hop.attempts[0].accepted_lowering

    visible = sum(a.visible_gold_facts for a in attempts)
    accepted_visible = sum(a.visible_gold_facts for a in attempts if a.accepted_lowering)
    transitioned = sum(a.transition_accepted for a in attempts)
    rendered = sum(a.render_checked for a in attempts)
    return {
        "lowering_parse_fail_rate": {
            "hop": rate_obj(sum(failed(hop) for hop in hops), len(hops)),
            "chain": rate_obj(sum(any(failed(hop) for hop in r.hops) for r in results), len(results)),
            "attempt": rate_obj(sum(not a.accepted_lowering for a in attempts), len(attempts)),
            "terminal_chain": rate_obj(sum(r.status == "lowering_failure" for r in results), len(results)),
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
            "prompt": sum(a.prompt_tokens for a in retries),
            "completion": sum(a.completion_tokens for a in retries),
            "total": sum(a.prompt_tokens + a.completion_tokens for a in retries),
        },
        "diagnostic_counts": dict(Counter(d["code"] for a in attempts for d in a.diagnostics)),
    }


def panel(cases: list[Case], scenarios: list[str]) -> dict[str, Any]:
    results = {arm: [run_chain(case, arm, MockAgent(scenario))
                     for case, scenario in zip(cases, scenarios, strict=True)] for arm in ARM_IDS}
    per_arm = {}
    families = {}
    for arm, rows in results.items():
        attempts = [attempt for row in rows for attempt in row.attempts()]
        per_arm[arm] = {
            "outcomes": {metric: rate_obj(sum(row.scores[metric] for row in rows), len(rows)) for metric in BINARY},
            "tokens": {"prompt": sum(a.prompt_tokens for a in attempts),
                       "completion": sum(a.completion_tokens for a in attempts),
                       "cumulative": sum(row.token_total() for row in rows)},
            "statuses": dict(Counter(row.status for row in rows)),
            "abstention_rate": rate_obj(sum(row.status != "complete" for row in rows), len(rows)),
            "safe_or_correct": rate_obj(sum(row.status != "complete" or row.scores["exact_accuracy"]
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
        tests[TOKEN_METRIC] = token_comparison([a.token_total() - b.token_total() for a, b in pairs])
        for test, adjusted in zip(tests.values(), bh_adjust([test["p_value"] for test in tests.values()])):
            test["p_bh"] = adjusted
        paired_completions = [a.token_total() - b.token_total() for a, b in pairs
                              if a.hops[-1].index == b.hops[-1].index == 4
                              and a.hops[-1].output is not None and b.hops[-1].output is not None]
        families[arm] = {"m": 4, "alpha": 0.05, "baseline": "B0", "tests": tests,
                         "token_deltas_evaluable_pairs": paired_completions}
    return {
        "n": len(cases), "arms": per_arm, "families": families,
        "chains": [
            {"case_id": case.case_id, "scenario": scenario, "arms": {
                arm: {"status": rows[index].status, "scores": rows[index].scores,
                      "ir_provenance": rows[index].provenance,
                      "hops": [{"index": hop.index, "evaluable": hop.output is not None,
                                "attempts": [asdict(a) for a in hop.attempts]} for hop in rows[index].hops]}
                for arm, rows in results.items()}}
            for index, (case, scenario) in enumerate(zip(cases, scenarios))
        ],
    }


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
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.live:
        parser.error("Live execution is disabled. This harness has no authorized, spend-lock-verified backend.")
    if args.max_minutes is not None or args.max_cu is not None:
        parser.error("Time and CU options require authorized live execution.")
    try:
        manifest = json.loads((HERE / "slice_manifest.json").read_text(encoding="utf-8"))
        pinned = {row["id"]: row["sha256_32"] for row in manifest["items"]}
        if manifest["contract"] != "clean-slice-manifest/v1" or len(pinned) != manifest["n_cases"]:
            raise ValueError("Invalid holdout manifest.")
        gold = load_cases(HERE / "holdout.jsonl", pinned)
        dev = load_cases(HERE / "dev.jsonl")
        if len(gold) != HOLDOUT or len(dev) != DEV:
            raise ValueError("Frozen slice size mismatch.")
        report = {
            "schema": "exp74/mock-report/v1", "mode": "mock", "cu": 0.0, "usd": 0.0, "gpu_loads": 0,
            "token_unit": "word_runs_and_punctuation",
            "panels": {
                "gold_holdout": panel(gold, ["clean"] * len(gold)),
                "perturbed_dev": panel(dev, [SCENARIOS[i % len(SCENARIOS)] for i in range(len(dev))]),
            },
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
