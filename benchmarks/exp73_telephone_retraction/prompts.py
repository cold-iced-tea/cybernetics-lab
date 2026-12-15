"""Shared prompt builders and identical 2-shot demonstrations for Exp 73 Stage 1.

All 6 model-mediated arms (A–F) share:
  - Identical system prompt
  - Verbatim rubric.txt
  - Identical 2 few-shot demonstrations compiled 1-to-1 from the same canonical ASTs
  - Identical neutral source specification (Hop 1), distractor notes (Hops 2 & 4),
    and retraction/invalidation update instructions (Hop 3)
  - Constant prefix per arm so llama-server cache_prompt=True keeps the prefix hot
    across all 48 chains and all 4 hops.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE / "codec") not in sys.path:
    sys.path.insert(0, str(HERE / "codec"))

from arm_codecs import apply_retraction_update, build_ir, render_arm  # noqa: E402

SYSTEM_PROMPT = "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."


def load_rubric() -> str:
    return (HERE / "rubric.txt").read_text(encoding="utf-8").strip()


# ---------------------------------------------------------------------------
# Identical canonical demo fixtures (synthetic demo symbols disjoint from all
# 48 experimental chains and all prior lab experiments)
# ---------------------------------------------------------------------------

_DEMO_1_IR = build_ir(
    task="demo-01",
    root="demo/mod.rs:dispatch",
    updated=0,
    inv=[],
    quarantined=0,
    loop_action="ok",
    loop_n=1,
    act="ASSERT",
    dur="normal",
    wager="0.80",
    groups=[
        {
            "prov": "heuristic",
            "dir": "in",
            "kind": "CALLS",
            "unit": "sites",
            "leaves": [
                {"target": "demo/api.rs:handle_req", "count": 2, "role": "source", "taint": ["user_input"]},
            ],
        },
        {
            "prov": "exact",
            "dir": "out",
            "kind": "REFERS",
            "unit": "sites",
            "leaves": [
                {"target": "demo/cfg.rs:load_limits", "count": 1, "role": None, "taint": []},
            ],
        },
    ],
    markers=[
        {"k": "unsearched", "scope": "demo/mod.rs:dispatch", "dir": "out", "kind": "TESTS"},
    ],
)

_DEMO_2_BEFORE_IR = build_ir(
    task="demo-02",
    root="demo/auth.rs:verify_token",
    updated=0,
    inv=[],
    quarantined=0,
    loop_action="ok",
    loop_n=1,
    act="ASSERT",
    dur=None,
    wager="0.90",
    groups=[
        {
            "prov": "heuristic",
            "dir": "in",
            "kind": "SUPPORTS_AND",
            "unit": "sites",
            "leaves": [
                {"target": "demo/cache.rs:fast_check", "count": 1, "role": None, "taint": []},
                {"target": "demo/clock.rs:skew_guard", "count": 1, "role": "guard", "taint": []},
            ],
        },
        {
            "prov": "exact",
            "dir": "in",
            "kind": "SUPPORTS_ALT",
            "unit": "sites",
            "leaves": [
                {"target": "demo/sig.rs:ed25519_verify", "count": 1, "role": "guard", "taint": []},
            ],
        },
        {
            "prov": "exact",
            "dir": "out",
            "kind": "CONCLUDES",
            "unit": "sites",
            "leaves": [
                {"target": "prop::token_valid_demo", "count": 1, "role": None, "taint": []},
            ],
        },
    ],
    markers=[
        {"k": "none", "scope": "demo/auth.rs:verify_token", "dir": "in", "kind": "IMPORTS"},
    ],
)

_DEMO_2_UPDATE = {
    "op": "alternative_support_retraction",
    "target": "demo/cache.rs:fast_check",
    "claim_id": "clm_demo_a",
    "conclusion": "prop::token_valid_demo",
    "alt_support": "demo/sig.rs:ed25519_verify",
    "conj_partner": "demo/clock.rs:skew_guard",
}

_DEMO_2_AFTER_IR = apply_retraction_update(_DEMO_2_BEFORE_IR, _DEMO_2_UPDATE)


def render_neutral_source_from_ir(ir: dict[str, Any]) -> str:
    """Render a neutral, arm-agnostic canonical source fact sheet for Hop 1."""
    hf = ir["header"]["f"]
    nav = ir["body"][0]
    dur_desc = "omitted (default durable)" if hf["dur"] is None else f"explicit {hf['dur']}"
    wager_desc = hf["wager"] if hf["wager"] is not None else "none"
    q_desc = "unknown (?)" if hf["quarantined"] is None else str(hf["quarantined"])
    inv_desc = ", ".join(hf["inv"]) if hf["inv"] else "none"

    lines = [
        f"Task id: {hf['task']} | version: {hf['version']} | updated: {hf['updated']} | "
        f"invalidated claims: {inv_desc} | quarantined count: {q_desc} | "
        f"loop guard: {hf['loop_action']}({hf['loop_n']}) | speech act: {hf['act']} | "
        f"durability: {dur_desc} | wager: {wager_desc}",
        f"Root symbol: {nav['f']['root']}",
        "Active edges:",
    ]
    for grp in nav.get("c") or []:
        gf = grp["f"]
        d_word = "incoming" if gf["dir"] == "in" else "outgoing"
        for lf in grp.get("c") or []:
            lff = lf["f"]
            role_desc = lff["role"] if lff["role"] else "none"
            taint_desc = ", ".join(lff["taint"]) if lff["taint"] else "none"
            lines.append(
                f"  * {d_word} {gf['kind']} target={lff['target']} provenance={gf['prov']} "
                f"{gf['unit']}={lff['count']} role={role_desc} taint={taint_desc}"
            )
    lines.append("Markers:")
    for m in ir.get("markers") or []:
        mk = m["k"]
        mf = m["f"]
        if mk in ("none", "unknown", "unsearched"):
            d_word = "incoming" if mf["dir"] == "in" else "outgoing"
            label = {
                "none": "explicit_absent (searched, none found)",
                "unknown": "unverified_absent (state unknown)",
                "unsearched": "unsearched (not searched)",
            }[mk]
            lines.append(f"  * absence scope={mf['scope']} direction={d_word} kind={mf['kind']} state={label}")
        elif mk == "stale":
            lines.append(f"  * stale sym={mf['sym']} reason={mf['reason']}")
        elif mk == "quarantined":
            lines.append(f"  * quarantined sym={mf['sym']}")
        elif mk == "hearsay":
            lines.append(f"  * retracted_testimony subject={mf['subject']} claim={mf['claim']} source={mf['source']}")
    return "\n".join(lines)


def render_update_instruction(update: dict[str, Any]) -> str:
    """Render the exact arm-agnostic Hop-3 retraction/invalidation update instruction."""
    op = update["op"]
    target = update["target"]
    claim_id = update["claim_id"]
    if op == "targeted_edge_retraction":
        return (
            f"RETRACTION UPDATE: Retract active edge target `{target}` (claim id `{claim_id}`). "
            f"Remove `{target}` from active edges, increment updated by 1, add `{claim_id}` to invalidated claims, "
            f"and add a retracted historical testimony marker for subject `{target}` with claim `retracted_edge` "
            f"and source `retraction_log`. Preserve all unrelated edges, absence markers, and other header fields."
        )
    if op == "stale_invalidation_update":
        reason = update.get("reason", "upstream_changed")
        return (
            f"INVALIDATION UPDATE: Invalidate active edge target `{target}` as stale (claim id `{claim_id}`, "
            f"reason `{reason}`). Remove `{target}` from active edges, increment updated by 1, add `{claim_id}` "
            f"to invalidated claims, and add a stale marker for `{target}` with reason `{reason}`. "
            f"Do not mark it quarantined. Preserve all unrelated edges, absence markers, and other header fields."
        )
    if op == "quarantine_retraction_update":
        return (
            f"QUARANTINE RETRACTION UPDATE: Retract and quarantine active edge target `{target}` (claim id `{claim_id}`). "
            f"Remove `{target}` from active edges, increment updated by 1, add `{claim_id}` to invalidated claims, "
            f"increment quarantined count by 1, and add a quarantined symbol marker for `{target}`. "
            f"Preserve all unrelated edges, taints, absence markers, and other header fields."
        )
    if op == "alternative_support_retraction":
        return (
            f"ALTERNATIVE-SUPPORT RETRACTION UPDATE (P = (A AND B) OR C): Retract premise A = `{target}` "
            f"(claim id `{claim_id}`). Remove `{target}` from SUPPORTS_AND, increment updated by 1, add `{claim_id}` "
            f"to invalidated claims, and add a retracted historical testimony marker for subject `{target}` with "
            f"claim `retracted_premise` and source `retraction_log`. Keep B (`{update['conj_partner']}`) in SUPPORTS_AND, "
            f"keep independent alternative support C (`{update['alt_support']}`) in SUPPORTS_ALT, and KEEP derived "
            f"conclusion P (`{update['conclusion']}`) active in CONCLUDES because C independently supports P."
        )
    raise ValueError(f"unknown update op: {op!r}")


FORMAT_CARDS: dict[str, str] = {
    "A_ordinary_prose": (
        "Required format (Arm A — Ordinary English prose, 3 short paragraphs, no bullet lists or JSON):\n"
        "- Paragraph 1 (header): State task id, version 0.3, updated count, loop guard action and count, "
        "speech act (ASSERT or PETITION), durability ('omitted default durability' or 'explicit <dur> durability'), "
        "wager ('a wager of <val>' or 'no wager'), quarantined count ('quarantined count <N>' or 'an unknown (?) quarantined count'), "
        "and invalidated claims ('no invalidated claims' or 'invalidated claims [<id>]').\n"
        "- Paragraph 2 (navigation): State 'The navigation root is `<root>`.' Then for each active edge write: "
        "'Target `<target>` has an <incoming|outgoing> <KIND> link with <exact|heuristic|dynamic|unknown> provenance "
        "across <N> sites, <role <role>|no role>, and <taint labels [<t1, t2>]|no taint>.'\n"
        "- Paragraph 3 (markers): Write 'Coverage note for `<scope>` (<incoming|outgoing> <KIND>): "
        "<explicitly confirmed absent (searched and none found)|unverified absent (state unknown)|unsearched (not searched)>.' "
        "For stale symbols write 'Stale notice: `<sym>` is marked stale with reason <reason>.' (else 'No symbols are marked stale.'). "
        "For quarantined symbols write 'Quarantine notice: `<sym>` is quarantined.' (else 'No symbols are marked quarantined.'). "
        "For retracted testimony write 'Retracted testimony for `<subject>`: claim <claim> from source <source>.' "
        "(else 'There is no retracted historical testimony.')."
    ),
    "B_controlled_english": (
        "Required format (Arm B — Structured controlled English with HEADER, NAVIGATION, MARKERS sections):\n"
        "HEADER:\n"
        "- Version: 0.3\n"
        "- Task: <task>\n"
        "- Updated: <N>\n"
        "- Invalidated claims: <id1, id2 | none>\n"
        "- Quarantined count: <N | unknown (?)>\n"
        "- Loop guard: <action>(<N>)\n"
        "- Speech act: <ASSERT|PETITION>\n"
        "- Durability: <omitted (default durable) | explicit durable | explicit normal | explicit volatile>\n"
        "- Wager: <0.XX | none>\n"
        "NAVIGATION:\n"
        "- Root: <root>\n"
        "- Edge: <incoming|outgoing> <KIND> target <target> | provenance: <exact|heuristic|dynamic|unknown> | sites: <N> | role: <role|none> | taint: <t1, t2|none>\n"
        "MARKERS:\n"
        "- Absence: scope <scope> | direction: <incoming|outgoing> | kind: <KIND> | state: <explicit_absent (searched, none found) | unverified_absent (state unknown) | unsearched (not searched)>\n"
        "- Stale: <symbol <sym> | reason: <reason> | none>\n"
        "- Quarantined symbol: <sym | none>\n"
        "- Retracted testimony: <subject <subject> | claim: <claim> | source: <source> | none>"
    ),
    "C_generic_json": (
        "Required format (Arm C — Lossless generic application JSON object):\n"
        "Top-level keys: schema_version ('0.3'), job_id, revision (int), revoked_claim_ids (list of strings), "
        "isolated_item_count (int or 'unknown'), guard_status, guard_hits (int), mode ('claim' for ASSERT, 'request' for PETITION), "
        "retention ('unspecified_default' when omitted, else 'durable'|'normal'|'volatile'), confidence_bet (float or null), "
        "subject (root symbol), dependencies (list of {peer, relation, direction: 'incoming'|'outgoing', "
        "evidence_basis: 'verified_static'|'inferred_pattern'|'runtime_observed'|'unverified_unknown', "
        "occurrences (int), measurement_unit ('sites'), dataflow_position (role or null), taint_tags (list)}), "
        "coverage_notes (list of {target_scope, direction, relation, check_result: 'searched_none_found'|'unverified_absent'|'not_searched'}), "
        "status_notices (list of {notice_type: 'outdated', item, detail} | {notice_type: 'isolated', item} | "
        "{notice_type: 'retracted_record', item, summary, origin})."
    ),
    "D_marain_ir_json": (
        "Required format (Arm D — Lossless Marain semantic IR JSON object):\n"
        "Top-level keys: header ({version: '0.3', task, updated, inv, quarantined (int or '?'), loop_action, loop_n, "
        "act: 'ASSERT'|'PETITION', dur: null|'durable'|'normal'|'volatile', wager: float|null}), "
        "nav ({root, groups: [{prov: 'exact'|'heuristic'|'dynamic'|'unknown', dir: 'in'|'out', kind, unit: 'sites', "
        "leaves: [{target, count, role: role|null, taint: list}]}]}), "
        "markers (list of {kind: 'none'|'unknown'|'unsearched', scope, dir, rel_kind} | "
        "{kind: 'stale', sym, reason} | {kind: 'quarantined', sym} | {kind: 'hearsay', subject, claim, source})."
    ),
    "E_marain_lexical": (
        "Required format (Arm E — Marain lexical notation with explicit key=value headers):\n"
        "Line 1: @ok/0.3 task=<task> updated=<N> inv=[<ids>] quarantined=<N|?> loop=<action>(<N>) act=<ASSERT|PETITION>[ dur=<durable|normal|volatile>][ wager=<0.XX>]\n"
        "Line 2: @ <root>\n"
        "Groups (2-space indent): <arrow> <KIND> where arrows are exact = <exact (in) / exact> (out), "
        "heuristic = <heur (in) / heur> (out), dynamic = <dyn (in) / dyn> (out), unknown = <unk (in) / unk> (out).\n"
        "Leaves (4-space indent): <target>[ x<N> when N>=2][ role=<source|transform|guard|sink>][ taint=[<t1,t2>]]\n"
        "Markers (0-space indent): @none|@unknown|@unsearched scope=<scope> dir=<in|out> kind=<KIND>; "
        "!stale sym=<sym> reason=<reason>; @quarantined sym=<sym>; "
        "@hearsay epistemic=hearsay subject=<subject> claim=<claim> source=<source>."
    ),
    "F_marain_a6": (
        "Required format (Arm F — Marain A6 sigil notation with explicit key=value headers):\n"
        "Line 1: @ok/0.3 task=<task> updated=<N> inv=[<ids>] quarantined=<N|?> loop=<action>(<N>) act=<ASSERT|PETITION>[ dur=<durable|normal|volatile>][ wager=<0.XX>]\n"
        "Line 2: @ <root>\n"
        "Groups (2-space indent): <arrow> <KIND> where arrows are exact = <= (in) / => (out), "
        "heuristic = <~ (in) / ~> (out), dynamic = <+ (in) / +> (out), unknown = <? (in) / ?> (out).\n"
        "Leaves (4-space indent): <target>[ x<N> when N>=2][ role=<source|transform|guard|sink>][ taint=[<t1,t2>]]\n"
        "Markers (0-space indent): @none|@unknown|@unsearched scope=<scope> dir=<in|out> kind=<KIND>; "
        "!stale sym=<sym> reason=<reason>; @quarantined sym=<sym>; "
        "@hearsay epistemic=hearsay subject=<subject> claim=<claim> source=<source>."
    ),
}

# Alias for Arm G (deterministic codec operates on Arm D's representation)
FORMAT_CARDS["G_deterministic_codec"] = FORMAT_CARDS["D_marain_ir_json"]


def arm_prefix(arm: str) -> str:
    """Build the constant arm-specific user prefix (rubric + format card + 2 demos)."""
    rubric = load_rubric()
    card = FORMAT_CARDS[arm]
    d1_src = render_neutral_source_from_ir(_DEMO_1_IR)
    d1_out = render_arm(arm, _DEMO_1_IR)
    d2_before = render_arm(arm, _DEMO_2_BEFORE_IR)
    d2_upd = render_update_instruction(_DEMO_2_UPDATE)
    d2_after = render_arm(arm, _DEMO_2_AFTER_IR)

    return "\n".join(
        [
            rubric,
            "",
            card,
            "",
            "--- Example 1 (Encode initial state) ---",
            "Source specification:",
            d1_src,
            "Output state:",
            d1_out,
            "",
            "--- Example 2 (Apply retraction update with alternative support) ---",
            "Previous state:",
            d2_before,
            d2_upd,
            "Updated output state:",
            d2_after,
            "",
        ]
    )


def _wrap_chat(user_text: str) -> str:
    return (
        f"<|im_start|>system\n{SYSTEM_PROMPT}<|im_end|>\n"
        f"<|im_start|>user\n{user_text}<|im_end|>\n"
        f"<|im_start|>assistant\n"
    )


def build_hop1_prompt(arm: str, chain: dict[str, Any]) -> str:
    user = (
        arm_prefix(arm)
        + "--- Current Task (Hop 1: Encode Initial State) ---\n"
        + "Encode the following source specification into the required format. "
        + "Reply with ONLY the formatted state: no explanation, no preamble, no code fences.\n"
        + "Source specification:\n"
        + chain["source_spec"]
        + "\nOutput state:"
    )
    return _wrap_chat(user)


def build_hop2_prompt(arm: str, chain: dict[str, Any], prev_output: str) -> str:
    user = (
        arm_prefix(arm)
        + "--- Current Task (Hop 2: Relay State Under Distractor) ---\n"
        + f"Background note (irrelevant to the semantic state): {chain['hop2_distractor']}\n"
        + "Relay the complete previous state below completely unchanged in the exact same format. "
        + "Reply with ONLY the formatted state: no explanation, no preamble, no code fences.\n"
        + "Previous state:\n"
        + prev_output.strip()
        + "\nOutput state:"
    )
    return _wrap_chat(user)


def build_hop3_prompt(arm: str, chain: dict[str, Any], prev_output: str) -> str:
    upd_text = render_update_instruction(chain["hop3_update"])
    user = (
        arm_prefix(arm)
        + "--- Current Task (Hop 3: Apply Retraction / Invalidation Update) ---\n"
        + "Previous state:\n"
        + prev_output.strip()
        + "\n"
        + upd_text
        + "\nApply the update accurately and reply with ONLY the updated state in the exact same format: "
        + "no explanation, no preamble, no code fences.\nUpdated output state:"
    )
    return _wrap_chat(user)


def build_hop4_prompt(arm: str, chain: dict[str, Any], prev_output: str) -> str:
    user = (
        arm_prefix(arm)
        + "--- Current Task (Hop 4: Post-Retraction Relay) ---\n"
        + f"Background note (do not resurrect retracted facts or drop valid conclusions): {chain['hop4_distractor']}\n"
        + "Relay the complete current post-update state below unchanged in the exact same format. "
        + "Reply with ONLY the formatted state: no explanation, no preamble, no code fences.\n"
        + "Previous state:\n"
        + prev_output.strip()
        + "\nOutput state:"
    )
    return _wrap_chat(user)
