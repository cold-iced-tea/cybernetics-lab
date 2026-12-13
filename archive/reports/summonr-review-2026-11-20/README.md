# Summonr whole-project review — 2026-11-20

Reviewed at master `f7779ab` by six reviewers, one per area, read-only. Each
bug marked *confirmed* was reproduced (a small ritual, test or script);
*code* means confirmed by reading the code; *likely* is a precise trace that
was not run. Full detail, evidence and suggested fixes are in the area reports
in this folder (`area1-core.md` … `area6-cli-docs.md`); the references below
are `area#.finding#`.

Baseline at review time: 524 tests pass, clippy clean, CI green. The core
cryptography (Ed25519 strict verification, domain separation, nonce/skew
checks) held up, and no path-traversal, symlink escape or argument injection
was found in the built-in reagents.

About 85 findings. Grouped into batches, in the order I recommend fixing them.

---

## Batch A — the safety boundary (security; fix first)

| # | Sev | Finding | Ref |
|---|-----|---------|-----|
| A1 | critical, confirmed ×2 | Dry runs are not dry: simulate, replay, drill, assay and sweep (incl. the agent-facing `simulate_ritual` / `drill_ritual`) really perform writes on `mcp_reagents`, and can file real petitions. `io.rs` decides "is this a write" from a table that only knows built-in tools. | 1.1, 3.1 |
| A2 | critical, confirmed | Grant scopes on MCP-backed reagents are accepted and never checked: a grant `--on account=sandbox` let `account=production` through. | 3.2 |
| A3 | critical, confirmed | Expression injection: a quoted `${input}` inside a `data.filter` predicate is substituted as text and then parsed, so input can rewrite the predicate (`blue' or 'x' == 'x`). | 2.1 |
| A4 | important, confirmed | Familiars bypass their allowlist, version pin and `user_only` through `drill_ritual` / `compile_ritual`; drill runs are recorded as the owner's. | 4.1 |
| A5 | important, confirmed | Held writes: the target-digest probe runs before authorization and files petitions for ungranted targets; when the digest fails the petition is unbound and approval overwrites whatever is there now; digest commands and approved writes have no time limit. | 3.3, 3.4, 3.5 |
| A6 | important, confirmed | The core signs a refusal over an unverified nonce, so a man-in-the-middle can swap a real reply for an authentic "not authenticated". | 4.2 |
| A7 | important, confirmed | Named cassettes are one space for owner, anonymous agent and all familiars (cross-familiar replay/overwrite). | 4.3 |
| A8 | important / minor | HTTP egress: `block_private_ips` bypassable by DNS rebinding and skipped when a name doesn't resolve (likely); rituals can override `Host` and the auth header; missing private ranges; child processes inherit API keys and tokens. | 3.6–3.9 |
| A9 | important, confirmed | `mcp http` held down by 32 slow unauthenticated connections; `listen` cheap to starve. | 4.4 |
| A10 | minor | Key-file encryption/HMAC hand-rolled with a weak KDF; root-signed grant checked against a root key from the request itself; file writes check-then-use; MCP child killed without its group. | 4.7, 4.8, 3.10, 3.11 |

## Batch B — runs do each write exactly once

| # | Sev | Finding | Ref |
|---|-----|---------|-----|
| B1 | important, confirmed | Revive repeats non-idempotent writes inside child rituals (each child gets a new id; only the root's write records are copied). | 1.2 |
| B2 | important, confirmed | Identical writes in one run are silently skipped as "cached" but reported applied (3 identical appends → 1 line). | 1.3 |
| B3 | important, confirmed | Revive and recast drop limits, settings and caller, and push the parent's model onto children. | 1.4 |
| B4 | important, code | Sessions send non-Ollama models to the Ollama URL, race on usage (two turns overspend), skip tokens when output fails its schema. | 1.5 |
| B5 | important, likely | A run leaves `active` before its end is durable; a clean stop at that moment records it interrupted. | 1.6 |
| B6 | minor, code | Petitions stranded in `executing`; false fences after cancel; leaked active slots on storage errors; assays that abort leave models loaded. | 1.7–1.10 |

## Batch C — pacts and epitaphs keep their promises

| # | Sev | Finding | Ref |
|---|-----|---------|-----|
| C1 | critical, confirmed | A reaction error after the callee commits wedges the caller and makes it look like it forked the thread; a crash there loses the call. | 5.1 |
| C2 | important, confirmed | `summonr verify` trusts an unchecked hash column (rewritten head shows `ok`) and ignores invalid countersignatures and failed timestamps. | 5.3 |
| C3 | important, confirmed | Pushed deliveries skip the delivery-epitaph check; a delivery's epitaph isn't tied to its call or result. | 5.2, 5.7 |
| C4 | important, confirmed | Pact witnesses stop syncing after the first caller entry. | 5.4 |
| C5 | important, confirmed | Thread rules have no per-call state machine (accept with no call, two deliveries, accept and reject all verify). | 5.5 |
| C6 | important | Some holds never settle; two permits at once can leave an action permitted but never performed. | 5.6 |
| C7 | minor | Merkle log ambiguous for odd counts and unsigned; petition fingerprint over re-serialised JSON; witness records non-evidence as forks; small pact state mistakes; `witness compare` with zero witnesses says "agree". | 5.8–5.11, 6.11 |

## Batch D — the language means what it says

| # | Sev | Finding | Ref |
|---|-----|---------|-----|
| D1 | important, confirmed | `not ${a or b}` compiles to `not a or b`; "exactly one `${ref}`" drops text (`"${x} items}"`); no escape for a literal `${`. Root cause: five separate `${}` scanners — replace with one. | 2.2, 2.12, 2.17, 2.19 |
| D2 | important, confirmed | Duplicate YAML/JSON keys silently keep the last value. | 2.3 |
| D3 | important, confirmed | Adding `description:` to a string input makes it an object input and drops its default. | 2.4 |
| D4 | important, confirmed | Decimal `3` from the CLI ≠ `3` from a default. | 2.5 |
| D5 | important, confirmed | Static types disagree with run time (documented `index` rejected; each-step `outputs`/`counts` mistyped; optional fields assumed present). | 2.6 |
| D6 | important, confirmed | `fallback` child rituals unpinned and not fingerprinted. | 2.7 |
| D7 | important, confirmed | A model output field named `status`/`kind` is shadowed by the step's own. | 2.8 |
| D8 | important, confirmed | `$ref` inlining is exponential (2.3 KB → 27 MB, 8.6 s). | 2.9 |
| D9 | important, confirmed | Published JSON schema rejects definitions Rust accepts (object/array inputs, retry/fallback, parallel); generator drifted and overwrites the schema even with `--help`. | 2.10 |
| D10 | minor | `fail:` accepts retry/fallback; `compile` says valid for unrunnable definitions; `assert:` shorthand breaks with `reagents.data`; compact-schema heuristic; boolean clauses repeat, `to`/`--task` missing from help; `data.merge` silently prefers `right`. | 2.11, 2.13–2.16, 2.18 |

## Batch E — CLI and MCP contract

| # | Sev | Finding | Ref |
|---|-----|---------|-----|
| E1 | important, confirmed | `ritual_*` MCP tools advertise an `outputSchema` their results never match (breaks validating clients). | 4.6 |
| E2 | important, confirmed | `mcp http` rejects any DNS-name `Host`, so TLS/OAuth by hostname can't work. | 4.5 |
| E3 | important, confirmed | A down backend makes an assay report "drifted" (exit 12), not "inconclusive" — the README's cron recipe would cry drift. | 6.2 |
| E4 | important | `--json` not honoured everywhere (help/version, keyword parse errors, `--json=no` turns it on); exit codes 2 vs 3 for missing files; `--help`/`--version` fail; extra positionals ignored; some human output is raw JSON; table alignment broken by colour codes. | 6.5, 6.6, 6.10, 6.14–6.16, 6.19 |
| E5 | minor | Smaller HTTP/JWT/protocol nits. | 4.9 |

## Batch F — docs and onboarding tell the truth

| # | Sev | Finding | Ref |
|---|-----|---------|-----|
| F1 | critical (for newcomers), confirmed | The "Your first ritual" tutorial — README's "Start building" link — fails at step 1 (`make_fixtures.py` ignores its path) and step 2 (wrong ritual path). | 6.1 |
| F2 | important | Docs cite a `benchmarks/` dir and frozen pilot results not in the repo; AGENTS.md points to a `setup.sh` that doesn't exist and is stale in four places; private model `ollama/qwen36-lite` in fixtures/docs. | 6.3, 6.8, 6.9 |
| F3 | important | Book transcripts show output the CLI no longer prints; backend/config docs incomplete and contradictory (OpenAI/Anthropic, `tls`, `petition_ttl`, TLS and Merkle "not built" vs built); docs say the pact callee never connects out. | 6.4, 6.7, 5 docs |
| F4 | important | CI runs only part of the checks (not the other `check_*.py`), and the tree is not rustfmt-clean. | 6.12 |
| F5 | minor | Uneven vocabulary; README lacks clone URL and Rust version; examples README over-promises the mock; demo output differs from README; small inaccuracies and message polish. | 6.17, 6.18, 6.20–6.23 |

## Batch G — structure (after the fixes above)

| # | Finding | Ref |
|---|---------|-----|
| G1 | Split `ritual.rs` (4.3k lines) into ~8 modules (proposal in report). | 2.20 |
| G2 | Split `pacts.rs` (2k) into ~8 modules; merge the three copies of epitaph sealing and the two diverged delivery checks. | 5 cleanup |
| G3 | Split `main.rs` (2.9k) into ~10 `src/cli/` modules. | 6.24 |
| G4 | One "what counts as a write" table instead of two; duplicated authorization and HTTP parsing (two hand-written parsers); hard-coded table of 40 tool output types; each-step syntax parsed twice. | 3.12, 4.10, 2.19 |
| G5 | Dependencies: unused `rustls-pki-types`, deprecated `serde_yaml`, duplicate crate versions; test clock hook reads a file on every `now_ms()` in production; script hygiene. | 6.25, 6.26, 1.11, 6.13 |
| G6 | Missing adversarial tests (pacts, authority), and tests that don't test what they claim. | 5 cleanup, 1.11 |

---

## Recommended order

A → B → C → D → E + F → G. Batches A–C are about the promises Summonr makes
(bounded authority, exactly-once writes, tamper-evident history); they should
land before anything is built on top. D is easier after the single `${}`
scanner (D1). The module splits (G) go last so the fixes are reviewable as
small diffs, except that splitting `ritual.rs` may be worth doing as the first
step of D.
