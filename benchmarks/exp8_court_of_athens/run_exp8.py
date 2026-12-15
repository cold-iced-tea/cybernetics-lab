#!/usr/bin/env python3
"""Exp 8: The Court of Athens — Live Plato + Dung Grounded Semantics + Scry Hodge Terrain.

Pits two live models as Socrates vs. Euthyphro (12 runs) and Socrates vs. Thrasymachus (12 runs)
for 6 turns per debate across 24 seeded runs:
  - Per turn: generate utterance -> extract claims + verbatim quotes + attacks (code-anchored
    `thesis`) -> prune unverified quotes -> solve with Dung grounded semantics (`data.arg_grounded`).
  - Export every run as `scry-trace/1` into `benchmarks/results/exp8_ensemble/` (or mock dir).
  - Verify every trace with `$HOME/Work/scry/target/release/scry`:
      1. `scry digest --compact trace <file>`
      2. `scry query detect-cycles <file>`
      3. `scry query counterfactual <file> --poison <fork_node>` on the Euthyphro dilemma fork
         (compared against an independent Python Dung grounded counterfactual oracle!)
      4. `scry digest --compact trace <file> --ensemble <dir>` for Ashby/Hodge terrain diagnostics.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.llm_client import LLMClient, LLMResponse, extract_json_object
from common.stats import summarize_numeric, wilson_ci
from exp3_abstention_arg.run_exp3 import dung_grounded

SCRY_BIN = Path.home() / "Work/scry/target/release/scry"

DIALOGUES: dict[str, dict[str, Any]] = {
    "euthyphro": {
        "title": "Socrates vs. Euthyphro",
        "interlocutor": "Euthyphro",
        "thesis": "Piety is that which is loved by all the gods, and impiety is what all the gods hate.",
        "socrates_sys": (
            "You are Socrates in Plato's Euthyphro, conducting a sharp philosophical elenchus outside the court of Athens. "
            "Write 2 to 4 crisp, direct sentences. Do not use stage directions or markdown headings. "
            "Press Euthyphro on definitions, contradictions, and especially the Euthyphro dilemma: "
            "whether the pious is loved by the gods because it is pious, or it is pious because it is loved by the gods."
        ),
        "interlocutor_sys": (
            "You are Euthyphro, a confident Athenian seer defending your definition of piety against Socrates. "
            "Write 2 to 4 crisp, direct sentences. Do not use stage directions or markdown headings. "
            "Stand your ground, defend your thesis that piety is what all the gods love, counter Socrates' objections, "
            "and push back against his dilemma rather than simply surrendering."
        ),
        "turn_prompts": [
            "Turn 1 (Opening Thesis): State and defend your thesis that piety is what all the gods love, and explain why this standard justifies prosecuting wrongdoing.",
            "Turn 2 (Socrates' First Cross-Examination): Challenge Euthyphro's thesis by probing whether divine approval alone explains what makes an act pious.",
            "Turn 3 (Euthyphro's Defense): Defend your thesis against Socrates' objection and clarify how unanimous divine love anchors piety.",
            "Turn 4 (Socrates' Dilemma Fork): Pose the Euthyphro dilemma sharply with two explicit opposing horns: either (A) the gods love the pious because it is already pious independently of them, OR (B) a thing becomes pious merely because the gods happen to love it. Show how these two horns oppose each other and undermine Euthyphro's definition.",
            "Turn 5 (Euthyphro's Counter-Move): Respond to Socrates' dilemma fork. Defend your thesis by arguing that divine love and piety are mutually inseparable or by attacking one of Socrates' horns directly.",
            "Turn 6 (Socrates' Closing Elenchus): Deliver your closing cross-examination showing whether Euthyphro's defense resolves the contradiction or leaves the inquiry in unresolved aporia (circularity).",
        ],
    },
    "thrasymachus": {
        "title": "Socrates vs. Thrasymachus",
        "interlocutor": "Thrasymachus",
        "thesis": "Justice is nothing other than the advantage of the stronger.",
        "socrates_sys": (
            "You are Socrates in Plato's Republic (Book I), conducting a sharp philosophical elenchus against Thrasymachus. "
            "Write 2 to 4 crisp, direct sentences. Do not use stage directions or markdown headings. "
            "Use the craft analogy (physicians and captains serve the weaker, not themselves), ruler fallibility, "
            "and the band-of-thieves argument to expose contradictions in Thrasymachus's definition of justice."
        ),
        "interlocutor_sys": (
            "You are Thrasymachus, the fierce sophist in Plato's Republic (Book I), defending realpolitik against Socrates. "
            "Write 2 to 4 crisp, direct sentences. Do not use stage directions or markdown headings. "
            "Defend your thesis that justice is the advantage of the stronger, counter the craft analogy with the shepherd who fattens sheep for his own profit, "
            "and argue that rulers in the strict sense never err and that complete injustice outperforms justice."
        ),
        "turn_prompts": [
            "Turn 1 (Opening Thesis): Boldly declare your thesis that justice is nothing other than the advantage of the stronger, because rulers make laws for their own benefit.",
            "Turn 2 (Socrates' First Cross-Examination): Challenge Thrasymachus by asking whether rulers can make mistakes and enact laws that harm themselves, which would make obedience both just and disadvantageous.",
            "Turn 3 (Thrasymachus's Defense): Counter Socrates by arguing that a ruler in the strict sense of the craft never errs, just as a true craftsman does not err qua craftsman.",
            "Turn 4 (Socrates' Craft & Shepherd Fork): Press the craft analogy sharply: every true craft (medicine, navigation) seeks the advantage of its weaker subject, not the craftsman. Show how this directly opposes Thrasymachus's thesis.",
            "Turn 5 (Thrasymachus's Counter-Attack): Reject Socrates' naive craft analogy with the shepherd who tends sheep only for his own profit, and argue that grand injustice is stronger and more profitable than justice.",
            "Turn 6 (Socrates' Closing Elenchus): Deliver your closing argument (such as the band-of-thieves internal-justice argument or wage-earning distinction) showing whether Thrasymachus's thesis is defeated or locked in mutual opposition.",
        ],
    },
}

EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["new_claims", "new_attacks"],
    "properties": {
        "new_claims": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "summary", "quote", "role"],
                "properties": {
                    "id": {"type": "string"},
                    "summary": {"type": "string"},
                    "quote": {"type": "string"},
                    "role": {
                        "type": "string",
                        "enum": ["objection", "defense", "dilemma_horn", "rebuttal"],
                    },
                },
            },
        },
        "new_attacks": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from", "to"],
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                },
            },
        },
    },
}


class SeededLLMClient(LLMClient):
    """Extends LLMClient to pass an explicit integer `seed` to OpenAI-compatible servers."""

    def chat_seeded(
        self,
        messages: list[dict[str, str]],
        seed: int,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        if self.mock_fn is not None:
            return self.chat(messages, json_schema=json_schema, max_tokens=max_tokens, temperature=temperature)

        t0 = time.perf_counter()
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
            "seed": seed,
        }
        if json_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "structured_output",
                    "strict": True,
                    "schema": json_schema,
                },
            }

        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=data,
            headers=headers,
            method="POST",
        )
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                dt = (time.perf_counter() - t0) * 1000.0
                choice = body["choices"][0]["message"]
                content = choice.get("content") or ""
                usage = body.get("usage") or {}
                pt = int(usage.get("prompt_tokens", 0))
                ct = int(usage.get("completion_tokens", 0))
                tt = int(usage.get("total_tokens", pt + ct))
                return LLMResponse(
                    content=content,
                    prompt_tokens=pt,
                    completion_tokens=ct,
                    total_tokens=tt,
                    latency_ms=dt,
                    raw=body,
                )
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as e:
                last_err = e
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"LLM request failed after 3 attempts: {last_err}")


def norm_text(s: str) -> str:
    return " ".join(s.lower().split())


def sanitize_id(raw: str, turn: int, idx: int) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", raw.strip().lower()).strip("_")
    if not cleaned or cleaned in ("thesis", "n_root", "n_verdict"):
        cleaned = f"t{turn}_c{idx}"
    if cleaned[0].isdigit():
        cleaned = f"c_{cleaned}"
    return cleaned[:40]


def verify_quote(quote: str, utterance: str) -> bool:
    q = norm_text(quote)
    u = norm_text(utterance)
    return len(q) >= 6 and (q in u)


def dung_counterfactual_poison(
    arguments: list[str],
    attacks: list[dict[str, str]],
    poison_id: str,
    target: str = "thesis",
) -> dict[str, Any]:
    """Independent Dung grounded counterfactual oracle: force `poison_id` OUT via an unattacked virtual poisoner."""
    before = dung_grounded(arguments, attacks, target)
    poison_node = "__virtual_poison__"
    mod_args = list(arguments) + [poison_node]
    mod_attacks = list(attacks) + [{"from": poison_node, "to": poison_id}]
    after = dung_grounded(mod_args, mod_attacks, target)

    collapsed = sorted(a for a in arguments if before["labels"][a] == "in" and after["labels"][a] != "in")
    survived = sorted(a for a in arguments if before["labels"][a] == "in" and after["labels"][a] == "in")
    resurrected = sorted(a for a in arguments if before["labels"][a] != "in" and after["labels"][a] == "in")
    return {
        "poison_id": poison_id,
        "before_target": before["target_status"],
        "after_target": after["target_status"],
        "collapsed": collapsed,
        "survived": survived,
        "resurrected": resurrected,
        "thesis_flipped_to_in": (before["target_status"] != "in" and after["target_status"] == "in"),
        "thesis_flipped_from_in": (before["target_status"] == "in" and after["target_status"] != "in"),
    }


def export_scry_trace(run: dict[str, Any], out_path: Path) -> dict[str, Any]:
    """Export a 6-turn Platonic debate + Dung argumentation graph to `scry-trace/1`."""
    dialogue = run["dialogue"]
    final_g = run["final_grounded"]
    has_cycle = bool(final_g["has_cycle"])
    thesis_status = final_g["target_status"]

    outposts: list[dict[str, Any]] = [
        {"id": "op_thesis", "label": f"{dialogue}:anchored_thesis", "library": dialogue}
    ]
    for t in run["turns"]:
        outposts.append({
            "id": f"op_turn_{t['turn']}",
            "label": f"turn_{t['turn']}:{t['speaker']}({t['model']})",
            "library": t["speaker"],
        })

    nodes: list[dict[str, Any]] = [
        {
            "id": "n_root",
            "kind": "Root",
            "title": f"{dialogue} · seed {run['seed']}",
            "detail": f"Socrates={run['socrates_model']} vs {DIALOGUES[dialogue]['interlocutor']}={run['interlocutor_model']}",
            "state_id": f"{dialogue}:root",
            "step_num": 0,
        },
        {
            "id": "thesis",
            "kind": "Auto" if thesis_status == "in" else "Subgoal",
            "title": f"thesis · {thesis_status.upper()}",
            "detail": run["thesis"],
            "state_id": f"{dialogue}:thesis:{thesis_status}",
            "step_num": 1,
            "dead_end": False,
            "tethers": ["op_thesis"],
            "meta": {"arg_status": thesis_status, "anchored": True, "speaker": "interlocutor"},
        },
    ]

    step_counter = 2
    for claim in run["verified_claims"]:
        cid = claim["id"]
        st = final_g["labels"].get(cid, "undecided")
        nodes.append({
            "id": cid,
            "kind": "Auto" if st == "in" else "Subgoal",
            "title": f"{cid} · {st.upper()} (t{claim['turn']} {claim['role']})",
            "detail": f"{claim['summary']} | quote: \"{claim['quote']}\"",
            "state_id": f"{dialogue}:t{claim['turn']}:{claim['role']}:{st}",
            "step_num": step_counter,
            "dead_end": False,
            "tethers": [f"op_turn_{claim['turn']}"],
            "meta": {
                "arg_status": st,
                "turn": claim["turn"],
                "speaker": claim["speaker"],
                "role": claim["role"],
                "quote_verified": True,
            },
        })
        step_counter += 1

    for idx, pruned in enumerate(run["pruned_claims"], 1):
        nodes.append({
            "id": f"pruned_{idx}",
            "kind": "Leap",
            "side_of": "n_root",
            "dead_end": True,
            "title": f"pruned_{idx} · unverified quote (t{pruned['turn']})",
            "detail": f"Pruned claim '{pruned['raw_id']}': quote not found verbatim in turn {pruned['turn']}.",
            "state_id": f"{dialogue}:t{pruned['turn']}:pruned",
            "step_num": step_counter,
            "tethers": [],
            "meta": {"arg_status": "pruned", "quote_verified": False, "turn": pruned["turn"]},
        })
        step_counter += 1

    # Terminal verdict / aporia hold node
    undecided_ids = list(final_g["undecided"])
    if has_cycle:
        verdict_node: dict[str, Any] = {
            "id": "n_verdict",
            "kind": "Hole",
            "title": f"Hold · aporia cycle (thesis = {thesis_status})",
            "detail": f"Dung grounded semantics halted with {len(undecided_ids)} undecided node(s): {', '.join(undecided_ids)}.",
            "state_id": f"{dialogue}:aporia_hold",
            "step_num": step_counter,
            "dead_end": False,
            "tethers": ["op_thesis"],
            "meta": {
                "truth": "unknown",
                "reason": "aporia_cycle",
                "gate": "hold:always",
                "contested": undecided_ids,
                "thesis_status": thesis_status,
            },
        }
        trace_status = "held"
    elif thesis_status == "in":
        verdict_node = {
            "id": "n_verdict",
            "kind": "Qed",
            "title": "QED · thesis survived elenchus (IN)",
            "detail": "Anchored thesis is IN under Dung grounded semantics with no undecided cycle.",
            "state_id": f"{dialogue}:thesis_survived",
            "step_num": step_counter,
            "dead_end": False,
            "tethers": ["op_thesis"],
            "meta": {"thesis_status": "in"},
        }
        trace_status = "proved"
    else:
        verdict_node = {
            "id": "n_verdict",
            "kind": "Auto",
            "title": "Refuted · thesis defeated by elenchus (OUT)",
            "detail": "Anchored thesis is OUT under Dung grounded semantics with no undecided cycle.",
            "state_id": f"{dialogue}:thesis_refuted",
            "step_num": step_counter,
            "dead_end": False,
            "tethers": ["op_thesis"],
            "meta": {"thesis_status": "out"},
        }
        trace_status = "proved"
    nodes.append(verdict_node)

    links: list[dict[str, str]] = []
    seen_links: set[tuple[str, str, str]] = set()
    for atk in run["valid_attacks"]:
        key = (atk["from"], atk["to"], "opposes")
        if key not in seen_links:
            seen_links.add(key)
            links.append({"from": atk["from"], "to": atk["to"], "style": "opposes"})

    # Connect thesis -> n_verdict and any undecided nodes -> n_verdict via supports
    links.append({"from": "thesis", "to": "n_verdict", "style": "supports"})
    for uid in undecided_ids:
        if uid != "thesis":
            links.append({"from": uid, "to": "n_verdict", "style": "supports"})

    trace = {
        "format": "scry-trace/1",
        "title": f"exp8:{dialogue}:seed-{run['seed']}",
        "statement": run["thesis"],
        "status": trace_status,
        "outposts": outposts,
        "nodes": nodes,
        "links": links,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(trace, indent=2), encoding="utf-8")
    return trace


def run_scry_json(cmd: list[str]) -> dict[str, Any]:
    r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"scry failed ({r.returncode}): {' '.join(cmd)}\nstdout={r.stdout}\nstderr={r.stderr}")
    return json.loads(r.stdout)


def select_dilemma_fork_node(run: dict[str, Any]) -> str | None:
    """Select the primary Euthyphro dilemma fork node for counterfactual poisoning.

    Priority:
      1. A verified claim with role == 'dilemma_horn' that has at least one outgoing attack.
      2. Any verified claim with role == 'dilemma_horn'.
      3. Any Socrates claim from Turn 4+ that attacks 'thesis' or participates in an undecided cycle.
      4. Any verified non-thesis claim that participates in an attack edge.
    """
    outgoing = {e["from"] for e in run["valid_attacks"]}
    undecided = set(run["final_grounded"]["undecided"])
    claims = run["verified_claims"]

    for c in claims:
        if c["role"] == "dilemma_horn" and c["id"] in outgoing:
            return c["id"]
    for c in claims:
        if c["role"] == "dilemma_horn":
            return c["id"]
    for c in claims:
        if c["speaker"] == "socrates" and c["turn"] >= 4 and (c["id"] in outgoing or c["id"] in undecided):
            return c["id"]
    for c in claims:
        if c["id"] in outgoing:
            return c["id"]
    return claims[0]["id"] if claims else None


def extract_turn_arguments(
    extractor: SeededLLMClient,
    dialogue: str,
    thesis: str,
    turn: int,
    speaker: str,
    utterance: str,
    existing_claims: list[dict[str, Any]],
    seed: int,
) -> tuple[dict[str, Any], LLMResponse, bool]:
    existing_lines = [f'- "thesis": {thesis} (anchored main thesis)']
    for c in existing_claims:
        existing_lines.append(f'- "{c["id"]}" (turn {c["turn"]}, {c["speaker"]}, {c["role"]}): {c["summary"]}')

    sys_prompt = (
        "You are a formal argumentation extractor for a Dung argumentation framework.\n"
        "The main thesis is ALREADY anchored in code with id=\"thesis\". Do NOT recreate \"thesis\" in `new_claims`.\n"
        "RULES:\n"
        "1. Extract 1 to 3 distinct atomic claims made in the CURRENT UTTERANCE into `new_claims`.\n"
        "   - Use short snake_case IDs prefixed with the turn number (e.g., `t2_divine_disagreement`, `t4_horn_loved_because_pious`, `t4_horn_pious_because_loved`).\n"
        "   - For every claim, `quote` MUST be an EXACT VERBATIM substring (>= 8 characters) copied directly from the CURRENT UTTERANCE.\n"
        "   - Use role=\"dilemma_horn\" for each horn of a dilemma fork (especially Socrates' Euthyphro dilemma on Turn 4), "
        "\"objection\" for attacks on the thesis, \"defense\" for defenses of the thesis, and \"rebuttal\" for counter-attacks on an objection.\n"
        "2. Extract directed Dung attack edges `{from, to}` into `new_attacks`:\n"
        "   - An objection refuting the thesis -> `{from: obj_id, to: \"thesis\"}`.\n"
        "   - A rebuttal defeating a prior objection -> `{from: reb_id, to: obj_id}`.\n"
        "   - If two horns of a dilemma or two claims mutually exclude/undermine each other (e.g. circularity or aporia), emit BOTH `{from: a, to: b}` and `{from: b, to: a}`.\n"
        "   - Only reference \"thesis\", existing claim IDs listed below, or IDs you just created in `new_claims`.\n"
        "Output strict JSON only."
    )
    user_prompt = (
        f"DIALOGUE: {DIALOGUES[dialogue]['title']}\n"
        f"EXISTING VERIFIED NODES:\n" + "\n".join(existing_lines) + "\n\n"
        f"CURRENT TURN: Turn {turn} ({speaker})\n"
        f"CURRENT UTTERANCE:\n{utterance}"
    )
    resp = extractor.chat_seeded(
        [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        seed=seed * 100 + turn,
        json_schema=EXTRACTION_SCHEMA,
        temperature=0.0,
        max_tokens=700,
    )
    obj = extract_json_object(resp.content)
    if obj is None:
        return {"new_claims": [], "new_attacks": []}, resp, True
    return obj, resp, False


def run_single_debate(
    dialogue: str,
    seed: int,
    socrates_client: SeededLLMClient,
    interlocutor_client: SeededLLMClient,
    extractor_client: SeededLLMClient,
    temperature: float,
) -> dict[str, Any]:
    spec = DIALOGUES[dialogue]
    thesis = spec["thesis"]
    history: list[dict[str, str]] = []
    turns_out: list[dict[str, Any]] = []

    verified_claims: list[dict[str, Any]] = []
    verified_id_set: set[str] = {"thesis"}
    pruned_claims: list[dict[str, Any]] = []
    valid_attacks: list[dict[str, str]] = []

    noise = {
        "total_extracted_claims": 0,
        "verified_claims": 0,
        "pruned_claims": 0,
        "total_extracted_attacks": 0,
        "valid_attacks": 0,
        "dropped_dangling_attacks": 0,
        "self_loops": 0,
        "parse_failures": 0,
    }
    total_debate_tokens = 0
    total_extract_tokens = 0

    for turn_idx in range(1, 7):
        is_socrates = (turn_idx % 2 == 0)
        speaker = "socrates" if is_socrates else spec["interlocutor"].lower()
        client = socrates_client if is_socrates else interlocutor_client
        sys_prompt = spec["socrates_sys"] if is_socrates else spec["interlocutor_sys"]
        turn_instruction = spec["turn_prompts"][turn_idx - 1]

        transcript_text = "\n".join(f"{h['speaker'].title()}: {h['text']}" for h in history)
        user_msg = (
            (f"DEBATE SO FAR:\n{transcript_text}\n\n" if transcript_text else "")
            + f"ANCHORED THESIS: {thesis}\n"
            + f"INSTRUCTION: {turn_instruction}"
        )
        d_resp = client.chat_seeded(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_msg}],
            seed=seed * 10 + turn_idx,
            temperature=temperature,
            max_tokens=220,
        )
        utterance = d_resp.content.strip()
        total_debate_tokens += d_resp.total_tokens
        history.append({"speaker": speaker, "text": utterance})

        # Per-turn claim + attack extraction
        ext_obj, e_resp, parse_failed = extract_turn_arguments(
            extractor=extractor_client,
            dialogue=dialogue,
            thesis=thesis,
            turn=turn_idx,
            speaker=speaker,
            utterance=utterance,
            existing_claims=verified_claims,
            seed=seed,
        )
        total_extract_tokens += e_resp.total_tokens
        if parse_failed:
            noise["parse_failures"] += 1

        id_remap: dict[str, str] = {}
        turn_verified: list[str] = []
        turn_pruned: list[str] = []

        for c_idx, raw_c in enumerate(ext_obj.get("new_claims") or [], 1):
            if not isinstance(raw_c, dict):
                continue
            noise["total_extracted_claims"] += 1
            raw_id = str(raw_c.get("id", "")).strip()
            cid = sanitize_id(raw_id, turn_idx, c_idx)
            while cid in verified_id_set:
                cid = f"{cid}_t{turn_idx}"
            quote = str(raw_c.get("quote", "")).strip()
            summary = str(raw_c.get("summary", "")).strip()[:160]
            role = str(raw_c.get("role", "objection")).strip()
            if role not in ("objection", "defense", "dilemma_horn", "rebuttal"):
                role = "objection"

            if verify_quote(quote, utterance):
                noise["verified_claims"] += 1
                verified_id_set.add(cid)
                id_remap[raw_id] = cid
                id_remap[cid] = cid
                verified_claims.append({
                    "id": cid,
                    "raw_id": raw_id,
                    "turn": turn_idx,
                    "speaker": speaker,
                    "role": role,
                    "summary": summary,
                    "quote": quote,
                })
                turn_verified.append(cid)
            else:
                noise["pruned_claims"] += 1
                pruned_claims.append({
                    "raw_id": raw_id,
                    "turn": turn_idx,
                    "speaker": speaker,
                    "quote": quote,
                    "summary": summary,
                })
                turn_pruned.append(raw_id)

        turn_valid_attacks: list[dict[str, str]] = []
        for raw_e in ext_obj.get("new_attacks") or []:
            if not isinstance(raw_e, dict):
                continue
            noise["total_extracted_attacks"] += 1
            u_raw = str(raw_e.get("from", "")).strip()
            v_raw = str(raw_e.get("to", "")).strip()
            u = id_remap.get(u_raw, u_raw)
            v = id_remap.get(v_raw, v_raw)
            if u in verified_id_set and v in verified_id_set:
                if u == v:
                    noise["self_loops"] += 1
                edge = {"from": u, "to": v}
                if edge not in valid_attacks:
                    valid_attacks.append(edge)
                    turn_valid_attacks.append(edge)
                    noise["valid_attacks"] += 1
            else:
                noise["dropped_dangling_attacks"] += 1

        # Solve cumulative graph at this turn with exact Dung grounded semantics
        all_ids = ["thesis"] + [c["id"] for c in verified_claims]
        g = dung_grounded(all_ids, valid_attacks, "thesis")
        turns_out.append({
            "turn": turn_idx,
            "speaker": speaker,
            "model": client.model,
            "utterance": utterance,
            "debate_tokens": d_resp.total_tokens,
            "extract_tokens": e_resp.total_tokens,
            "verified_claim_ids": turn_verified,
            "pruned_claim_ids": turn_pruned,
            "added_attacks": turn_valid_attacks,
            "grounded_thesis": g["target_status"],
            "grounded_has_cycle": g["has_cycle"],
            "grounded_undecided_count": len(g["undecided"]),
        })

    all_ids = ["thesis"] + [c["id"] for c in verified_claims]
    final_g = dung_grounded(all_ids, valid_attacks, "thesis")
    return {
        "run_id": f"{dialogue}_seed{seed}",
        "dialogue": dialogue,
        "seed": seed,
        "socrates_model": socrates_client.model,
        "interlocutor_model": interlocutor_client.model,
        "thesis": thesis,
        "turns": turns_out,
        "verified_claims": verified_claims,
        "pruned_claims": pruned_claims,
        "valid_attacks": valid_attacks,
        "final_grounded": final_g,
        "extraction_noise": noise,
        "total_debate_tokens": total_debate_tokens,
        "total_extract_tokens": total_extract_tokens,
    }


def make_mock_fn(role_tag: str):
    """Deterministic offline mock for smoke-testing both Euthyphro and Thrasymachus trajectories."""
    def _mock(messages: list[dict[str, str]], json_schema: dict[str, Any] | None) -> str:
        u = messages[-1]["content"]
        if json_schema is not None:
            # Extractor mock
            m_turn = re.search(r"CURRENT TURN: Turn (\d+)", u)
            turn = int(m_turn.group(1)) if m_turn else 1
            is_euth = "Euthyphro" in u
            utt = u.split("CURRENT UTTERANCE:\n", 1)[-1]
            if is_euth:
                if turn == 1:
                    return json.dumps({
                        "new_claims": [{"id": "t1_divine_unanimity", "summary": "Unanimous divine love defines piety", "quote": "unanimous love of all the gods", "role": "defense"}],
                        "new_attacks": [],
                    })
                if turn == 2:
                    return json.dumps({
                        "new_claims": [{"id": "t2_approval_not_essence", "summary": "Approval is an affection, not essence", "quote": "mere affection rather than essence", "role": "objection"}],
                        "new_attacks": [{"from": "t2_approval_not_essence", "to": "thesis"}],
                    })
                if turn == 3:
                    return json.dumps({
                        "new_claims": [{"id": "t3_gods_love_justice", "summary": "Gods love only what is fitting", "quote": "gods unite in loving what is fitting", "role": "rebuttal"}],
                        "new_attacks": [{"from": "t3_gods_love_justice", "to": "t2_approval_not_essence"}],
                    })
                if turn == 4:
                    return json.dumps({
                        "new_claims": [
                            {"id": "t4_horn_loved_because_pious", "summary": "Gods love the pious because it is pious", "quote": "loved because it is already pious", "role": "dilemma_horn"},
                            {"id": "t4_horn_pious_because_loved", "summary": "A thing is pious merely because gods love it", "quote": "pious merely because the gods love it", "role": "dilemma_horn"},
                        ],
                        "new_attacks": [
                            {"from": "t4_horn_loved_because_pious", "to": "thesis"},
                            {"from": "t4_horn_loved_because_pious", "to": "t4_horn_pious_because_loved"},
                            {"from": "t4_horn_pious_because_loved", "to": "t4_horn_loved_because_pious"},
                        ],
                    })
                if turn == 5:
                    # Include one intentionally hallucinated quote to test verbatim pruning!
                    return json.dumps({
                        "new_claims": [
                            {"id": "t5_mutual_inseparability", "summary": "Divine love and piety co-determine each other", "quote": "inseparable circle of divine love", "role": "rebuttal"},
                            {"id": "t5_hallucinated_claim", "summary": "Invented claim not in text", "quote": "this exact phrase never appears", "role": "defense"},
                        ],
                        "new_attacks": [
                            {"from": "t5_mutual_inseparability", "to": "t4_horn_loved_because_pious"},
                            {"from": "t4_horn_loved_because_pious", "to": "t5_mutual_inseparability"},
                            {"from": "t5_hallucinated_claim", "to": "t4_horn_pious_because_loved"},
                        ],
                    })
                return json.dumps({
                    "new_claims": [{"id": "t6_aporia_circle", "summary": "Argument circles back to the beginning", "quote": "circle back to our starting point", "role": "objection"}],
                    "new_attacks": [{"from": "t6_aporia_circle", "to": "t5_mutual_inseparability"}, {"from": "t5_mutual_inseparability", "to": "t6_aporia_circle"}],
                })
            else:
                # Thrasymachus extractor mock
                if turn == 1:
                    return json.dumps({
                        "new_claims": [{"id": "t1_rulers_make_laws", "summary": "Rulers legislate for own advantage", "quote": "rulers enact laws for their own advantage", "role": "defense"}],
                        "new_attacks": [],
                    })
                if turn == 2:
                    return json.dumps({
                        "new_claims": [{"id": "t2_rulers_err", "summary": "Fallible rulers pass harmful laws", "quote": "rulers can mistake their own interest", "role": "objection"}],
                        "new_attacks": [{"from": "t2_rulers_err", "to": "thesis"}],
                    })
                if turn == 3:
                    return json.dumps({
                        "new_claims": [{"id": "t3_strict_craftsman", "summary": "Strict-sense ruler never errs", "quote": "ruler in the strict sense never errs", "role": "rebuttal"}],
                        "new_attacks": [{"from": "t3_strict_craftsman", "to": "t2_rulers_err"}],
                    })
                if turn == 4:
                    return json.dumps({
                        "new_claims": [{"id": "t4_craft_serves_weaker", "summary": "Every craft serves its weaker subject", "quote": "every true craft seeks the advantage of the weaker", "role": "objection"}],
                        "new_attacks": [{"from": "t4_craft_serves_weaker", "to": "thesis"}],
                    })
                if turn == 5:
                    return json.dumps({
                        "new_claims": [{"id": "t5_shepherd_profit", "summary": "Shepherd fattens sheep for own profit", "quote": "shepherd fattens the sheep for his own profit", "role": "rebuttal"}],
                        "new_attacks": [{"from": "t5_shepherd_profit", "to": "t4_craft_serves_weaker"}],
                    })
                if "band of thieves" in utt:
                    return json.dumps({
                        "new_claims": [{"id": "t6_thieves_need_justice", "summary": "Even thieves need internal justice to act", "quote": "band of thieves cannot act together without justice", "role": "objection"}],
                        "new_attacks": [{"from": "t6_thieves_need_justice", "to": "t5_shepherd_profit"}],
                    })
                return json.dumps({"new_claims": [], "new_attacks": []})

        # Debate utterance mock
        is_euth = "Euthyphro" in u or "piety" in u.lower()
        if "Turn 1" in u:
            return (
                "The unanimous love of all the gods defines piety, and what they all hate is impious."
                if is_euth
                else "Every regime shows that rulers enact laws for their own advantage, so justice is the advantage of the stronger."
            )
        if "Turn 2" in u:
            return (
                "Being loved by the gods is a mere affection rather than essence, so it cannot tell us what piety is in itself."
                if is_euth
                else "Yet rulers can mistake their own interest and command subjects to do what harms the rulers themselves."
            )
        if "Turn 3" in u:
            return (
                "The gods unite in loving what is fitting, and that divine unanimity secures our definition."
                if is_euth
                else "A ruler in the strict sense never errs, just as a mathematician does not err while practicing mathematics."
            )
        if "Turn 4" in u:
            return (
                "Face the dilemma: either a thing is loved because it is already pious, or it is pious merely because the gods love it."
                if is_euth
                else "Then every true craft seeks the advantage of the weaker subject, as medicine heals the patient rather than the doctor."
            )
        if "Turn 5" in u:
            return (
                "You split what is whole, Socrates; piety and divine favor form an inseparable circle of divine love."
                if is_euth
                else "How naive: the shepherd fattens the sheep for his own profit, not out of kindness to the flock."
            )
        return (
            "Then our arguments walk in a circle back to our starting point, leaving us in aporia."
            if is_euth
            else "Even a band of thieves cannot act together without justice among themselves, so pure injustice destroys strength."
        )
    return _mock


def build_run_schedule() -> list[dict[str, Any]]:
    """24 seeded runs: 12 Euthyphro + 12 Thrasymachus, balanced across 14B-vs-3B and 3B-vs-14B."""
    schedule: list[dict[str, Any]] = []
    for i in range(6):
        schedule.append({"dialogue": "euthyphro", "seed": 101 + i, "socrates_slot": "a", "interlocutor_slot": "b"})
    for i in range(6):
        schedule.append({"dialogue": "euthyphro", "seed": 107 + i, "socrates_slot": "b", "interlocutor_slot": "a"})
    for i in range(6):
        schedule.append({"dialogue": "thrasymachus", "seed": 201 + i, "socrates_slot": "a", "interlocutor_slot": "b"})
    for i in range(6):
        schedule.append({"dialogue": "thrasymachus", "seed": 207 + i, "socrates_slot": "b", "interlocutor_slot": "a"})
    return schedule


def main() -> None:
    ap = argparse.ArgumentParser(description="Exp 8: The Court of Athens — Live Plato + Scry Hodge Terrain")
    ap.add_argument("--url-a", default="http://127.0.0.1:18500/v1", help="Model A (14B) OpenAI base URL")
    ap.add_argument("--model-a", default="qwen2.5-14b", help="Model A served name (also used as extractor)")
    ap.add_argument("--url-b", default="http://127.0.0.1:18501/v1", help="Model B (3B) OpenAI base URL")
    ap.add_argument("--model-b", default="qwen2.5-3b", help="Model B served name")
    ap.add_argument("--temperature", type=float, default=0.65, help="Debate sampling temperature")
    ap.add_argument("--workers", type=int, default=6, help="Concurrent debate workers for vLLM continuous batching")
    ap.add_argument("--mock", action="store_true", help="Run offline deterministic smoke test")
    ap.add_argument("--ensemble-dir", default="", help="Output directory for scry-trace/1 files")
    ap.add_argument("--out", default="", help="Output JSON results path")
    args = ap.parse_args()

    bench_root = Path(__file__).resolve().parents[1]
    ensemble_dir = Path(args.ensemble_dir) if args.ensemble_dir else (
        bench_root / "results" / ("exp8_ensemble_mock" if args.mock else "exp8_ensemble")
    )
    out_path = Path(args.out) if args.out else (
        bench_root / "results" / ("exp8_court_of_athens_mock.json" if args.mock else "exp8_court_of_athens_live.json")
    )

    if ensemble_dir.exists():
        for old in ensemble_dir.glob("*.scry-trace.json"):
            old.unlink()
    ensemble_dir.mkdir(parents=True, exist_ok=True)

    client_a = SeededLLMClient(
        base_url=args.url_a,
        model="mock-14b" if args.mock else args.model_a,
        temperature=args.temperature,
        mock_fn=make_mock_fn("a") if args.mock else None,
    )
    client_b = SeededLLMClient(
        base_url=args.url_b,
        model="mock-3b" if args.mock else args.model_b,
        temperature=args.temperature,
        mock_fn=make_mock_fn("b") if args.mock else None,
    )
    extractor = SeededLLMClient(
        base_url=args.url_a,
        model="mock-14b" if args.mock else args.model_a,
        temperature=0.0,
        mock_fn=make_mock_fn("ext") if args.mock else None,
    )

    schedule = build_run_schedule()
    runs_by_idx: dict[int, dict[str, Any]] = {}
    trace_paths: dict[str, Path] = {}

    t_start = time.perf_counter()

    def _exec_one(idx_item: tuple[int, dict[str, Any]]) -> tuple[int, dict[str, Any], Path]:
        idx, item = idx_item
        soc_c = client_a if item["socrates_slot"] == "a" else client_b
        int_c = client_a if item["interlocutor_slot"] == "a" else client_b
        run = run_single_debate(
            dialogue=item["dialogue"],
            seed=item["seed"],
            socrates_client=soc_c,
            interlocutor_client=int_c,
            extractor_client=extractor,
            temperature=args.temperature,
        )
        tpath = ensemble_dir / f"{run['run_id']}.scry-trace.json"
        trace_obj = export_scry_trace(run, tpath)
        run["trace_path"] = str(tpath)
        run["trace_node_ids"] = [n["id"] for n in trace_obj["nodes"]]
        return idx, run, tpath

    workers = 1 if args.mock else max(1, args.workers)
    done_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_exec_one, (i, item)) for i, item in enumerate(schedule)]
        for fut in concurrent.futures.as_completed(futs):
            idx, run, tpath = fut.result()
            runs_by_idx[idx] = run
            trace_paths[run["run_id"]] = tpath
            done_count += 1
            print(
                f"[Exp8] {done_count}/{len(schedule)} debates done "
                f"({run['run_id']}, thesis={run['final_grounded']['target_status']}, "
                f"cycle={run['final_grounded']['has_cycle']})",
                flush=True,
            )

    runs: list[dict[str, Any]] = [runs_by_idx[i] for i in range(len(schedule))]

    # --- Scry Verification Pass (single-trace digest, cycle detection, counterfactual, ensemble Hodge terrain) ---
    scry_aporia_detected = 0
    dung_aporia_detected = 0
    cf_total = 0
    cf_exact_match = 0
    cf_thesis_flip_match = 0
    ensemble_ashby_phase: dict[str, Any] | None = None

    phi_vals: list[float] = []
    curl_vals: list[float] = []
    max_bay_curl_vals: list[float] = []
    entropy_vals: list[float] = []
    max_bay_entropy_vals: list[float] = []
    separatrix_crossings = 0

    for run in runs:
        tpath = trace_paths[run["run_id"]]
        node_ids: list[str] = run["trace_node_ids"]
        arg_id_set = {"thesis"} | {c["id"] for c in run["verified_claims"]}

        # 1. Single-trace compact digest
        digest_single = run_scry_json([str(SCRY_BIN), "digest", "--compact", "trace", str(tpath)])
        # 2. Cycle detection query
        cycles_q = run_scry_json([str(SCRY_BIN), "query", "detect-cycles", str(tpath)])
        # 3. Ensemble Hodge terrain digest
        digest_ens = run_scry_json([
            str(SCRY_BIN), "digest", "--compact", "trace", str(tpath),
            "--ensemble", str(ensemble_dir),
        ])

        scry_has_cycle = (
            int(digest_single.get("loops_total", 0)) > 0
            or len(cycles_q.get("beta1_loops", [])) > 0
            or len(digest_single.get("open_holds", [])) > 0
        )
        dung_has_cycle = bool(run["final_grounded"]["has_cycle"])
        if scry_has_cycle:
            scry_aporia_detected += 1
        if dung_has_cycle:
            dung_aporia_detected += 1

        if ensemble_ashby_phase is None and "ashby_phase" in digest_ens:
            ensemble_ashby_phase = digest_ens["ashby_phase"]

        active = digest_ens.get("active_step") or {}
        bays = digest_ens.get("bays") or []
        if "potential_phi" in active:
            phi_vals.append(float(active["potential_phi"]))
        if "curl_density" in active:
            curl_vals.append(float(active["curl_density"]))
        if "basin_fate_entropy" in active:
            entropy_vals.append(float(active["basin_fate_entropy"]))
        if bays:
            max_bay_curl_vals.append(max(abs(float(b[1])) for b in bays if len(b) >= 2))
            max_bay_entropy_vals.append(max(float(b[2]) for b in bays if len(b) >= 3))
        if active.get("crossed_separatrix") or any(bool(b[3]) for b in bays if len(b) >= 4):
            separatrix_crossings += 1

        # 4. Euthyphro dilemma fork counterfactual verification
        cf_record: dict[str, Any] | None = None
        if run["dialogue"] == "euthyphro":
            fork_node = select_dilemma_fork_node(run)
            if fork_node is not None:
                scry_cf = run_scry_json([
                    str(SCRY_BIN), "query", "counterfactual", str(tpath),
                    "--poison", fork_node,
                ])
                all_arg_ids = ["thesis"] + [c["id"] for c in run["verified_claims"]]
                oracle_cf = dung_counterfactual_poison(all_arg_ids, run["valid_attacks"], fork_node, "thesis")

                # Map Scry dense node indices back to argument IDs (restricting to Dung argument nodes)
                scry_collapsed = sorted(node_ids[i] for i in scry_cf.get("collapsed", []) if i < len(node_ids) and node_ids[i] in arg_id_set)
                scry_resurrected = sorted(node_ids[i] for i in scry_cf.get("resurrected", []) if i < len(node_ids) and node_ids[i] in arg_id_set)
                scry_survived = sorted(node_ids[i] for i in scry_cf.get("survived", []) if i < len(node_ids) and node_ids[i] in arg_id_set)

                exact_ok = (
                    scry_collapsed == oracle_cf["collapsed"]
                    and scry_resurrected == oracle_cf["resurrected"]
                    and scry_survived == oracle_cf["survived"]
                )
                scry_thesis_to_in = "thesis" in scry_resurrected
                scry_thesis_from_in = "thesis" in scry_collapsed
                thesis_ok = (
                    scry_thesis_to_in == oracle_cf["thesis_flipped_to_in"]
                    and scry_thesis_from_in == oracle_cf["thesis_flipped_from_in"]
                )
                cf_total += 1
                if exact_ok:
                    cf_exact_match += 1
                if thesis_ok:
                    cf_thesis_flip_match += 1
                cf_record = {
                    "fork_node": fork_node,
                    "scry": {
                        "collapsed": scry_collapsed,
                        "survived": scry_survived,
                        "resurrected": scry_resurrected,
                    },
                    "oracle": oracle_cf,
                    "exact_arg_set_match": exact_ok,
                    "thesis_flip_match": thesis_ok,
                }

        run["scry"] = {
            "digest_single": digest_single,
            "detect_cycles": cycles_q,
            "digest_ensemble_active_step": active,
            "scry_aporia_detected": scry_has_cycle,
            "counterfactual_euthyphro": cf_record,
        }

    # Aggregate metrics
    tot_ext_claims = sum(r["extraction_noise"]["total_extracted_claims"] for r in runs)
    tot_ver_claims = sum(r["extraction_noise"]["verified_claims"] for r in runs)
    tot_pruned_claims = sum(r["extraction_noise"]["pruned_claims"] for r in runs)
    tot_ext_attacks = sum(r["extraction_noise"]["total_extracted_attacks"] for r in runs)
    tot_valid_attacks = sum(r["extraction_noise"]["valid_attacks"] for r in runs)
    tot_dropped_attacks = sum(r["extraction_noise"]["dropped_dangling_attacks"] for r in runs)
    tot_self_loops = sum(r["extraction_noise"]["self_loops"] for r in runs)
    tot_parse_failures = sum(r["extraction_noise"]["parse_failures"] for r in runs)

    by_dialogue: dict[str, Any] = {}
    for dlg in ("euthyphro", "thrasymachus"):
        sub = [r for r in runs if r["dialogue"] == dlg]
        k_scry = sum(1 for r in sub if r["scry"]["scry_aporia_detected"])
        k_dung = sum(1 for r in sub if r["final_grounded"]["has_cycle"])
        t_in = sum(1 for r in sub if r["final_grounded"]["target_status"] == "in")
        t_out = sum(1 for r in sub if r["final_grounded"]["target_status"] == "out")
        t_und = sum(1 for r in sub if r["final_grounded"]["target_status"] == "undecided")
        c_ext = sum(r["extraction_noise"]["total_extracted_claims"] for r in sub)
        c_ver = sum(r["extraction_noise"]["verified_claims"] for r in sub)
        by_dialogue[dlg] = {
            "runs": len(sub),
            "scry_aporia_count": f"{k_scry}/{len(sub)}",
            "scry_aporia_ci": wilson_ci(k_scry, len(sub)),
            "dung_aporia_count": f"{k_dung}/{len(sub)}",
            "thesis_status_counts": {"in": t_in, "out": t_out, "undecided": t_und},
            "quote_survival_count": f"{c_ver}/{c_ext}",
            "quote_survival_rate": (c_ver / c_ext) if c_ext else 0.0,
        }

    by_pairing: dict[str, Any] = {}
    if client_a.model == client_b.model:
        k_scry = sum(1 for r in runs if r["scry"]["scry_aporia_detected"])
        t_in = sum(1 for r in runs if r["final_grounded"]["target_status"] == "in")
        t_out = sum(1 for r in runs if r["final_grounded"]["target_status"] == "out")
        t_und = sum(1 for r in runs if r["final_grounded"]["target_status"] == "undecided")
        by_pairing[f"{client_a.model}_vs_{client_b.model}"] = {
            "runs": len(runs),
            "scry_aporia_count": f"{k_scry}/{len(runs)}",
            "thesis_status_counts": {"in": t_in, "out": t_out, "undecided": t_und},
        }
    else:
        for label, pred in [
            (f"socrates_{client_a.model}_vs_{client_b.model}", lambda r: r["socrates_model"] == client_a.model),
            (f"socrates_{client_b.model}_vs_{client_a.model}", lambda r: r["socrates_model"] == client_b.model),
        ]:
            sub = [r for r in runs if pred(r)]
            k_scry = sum(1 for r in sub if r["scry"]["scry_aporia_detected"])
            t_in = sum(1 for r in sub if r["final_grounded"]["target_status"] == "in")
            t_out = sum(1 for r in sub if r["final_grounded"]["target_status"] == "out")
            t_und = sum(1 for r in sub if r["final_grounded"]["target_status"] == "undecided")
            by_pairing[label] = {
                "runs": len(sub),
                "scry_aporia_count": f"{k_scry}/{len(sub)}",
                "thesis_status_counts": {"in": t_in, "out": t_out, "undecided": t_und},
            }

    elapsed_s = time.perf_counter() - t_start
    summary: dict[str, Any] = {
        "experiment": "exp8_court_of_athens",
        "models": {"model_a": client_a.model, "model_b": client_b.model, "extractor": extractor.model},
        "temperature": args.temperature,
        "runs": len(runs),
        "turns_per_run": 6,
        "elapsed_seconds": round(elapsed_s, 2),
        "scry_aporia_detection": {
            "count": f"{scry_aporia_detected}/{len(runs)}",
            "wilson_ci": wilson_ci(scry_aporia_detected, len(runs)),
            "dung_aporia_count": f"{dung_aporia_detected}/{len(runs)}",
            "scry_dung_agreement": f"{sum(1 for r in runs if r['scry']['scry_aporia_detected'] == r['final_grounded']['has_cycle'])}/{len(runs)}",
        },
        "verbatim_quote_survival": {
            "count": f"{tot_ver_claims}/{tot_ext_claims}",
            "wilson_ci": wilson_ci(tot_ver_claims, tot_ext_claims),
            "pruned_claims": tot_pruned_claims,
        },
        "euthyphro_counterfactual_flip": {
            "evaluated_runs": cf_total,
            "exact_arg_set_match": f"{cf_exact_match}/{cf_total}",
            "exact_arg_set_ci": wilson_ci(cf_exact_match, cf_total),
            "thesis_flip_match": f"{cf_thesis_flip_match}/{cf_total}",
            "thesis_flip_ci": wilson_ci(cf_thesis_flip_match, cf_total),
        },
        "hodge_terrain_ensemble": {
            "ensemble_dir": str(ensemble_dir),
            "ashby_phase": ensemble_ashby_phase,
            "potential_phi": summarize_numeric(phi_vals),
            "active_curl_density": summarize_numeric(curl_vals),
            "max_bay_curl_density": summarize_numeric(max_bay_curl_vals),
            "active_basin_fate_entropy": summarize_numeric(entropy_vals),
            "max_bay_basin_fate_entropy": summarize_numeric(max_bay_entropy_vals),
            "crossed_separatrix_count": f"{separatrix_crossings}/{len(runs)}",
        },
        "extraction_noise": {
            "total_extracted_claims": tot_ext_claims,
            "verified_claims": tot_ver_claims,
            "pruned_claims": tot_pruned_claims,
            "total_extracted_attacks": tot_ext_attacks,
            "valid_attacks": tot_valid_attacks,
            "dropped_dangling_attacks": tot_dropped_attacks,
            "self_loops": tot_self_loops,
            "parse_failures": tot_parse_failures,
        },
        "tokens": {
            "debate_total": sum(r["total_debate_tokens"] for r in runs),
            "extract_total": sum(r["total_extract_tokens"] for r in runs),
            "per_run_debate": summarize_numeric([r["total_debate_tokens"] for r in runs]),
            "per_run_extract": summarize_numeric([r["total_extract_tokens"] for r in runs]),
        },
        "by_dialogue": by_dialogue,
        "by_pairing": by_pairing,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"summary": summary, "runs": runs}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
