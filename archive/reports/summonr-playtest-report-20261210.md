# Summonr Blind Product Usability Test & Market-Research Debrief

- **Date:** 2026-12-10
- **Evaluator:** Antigravity (blind test; no Rust source or internal notes read)
- **Model used in workflow:** `ollama/qwen2.5-coder:7b`
- **Sandbox:** `/tmp/summonr-playtest.OsOqfU`
- **Workflow built:** `triage-inbox` — reads 3 untrusted support emails (including a prompt-injection payload), computes deterministic SHA-256 digests and counts, classifies each via a schema-bound Ollama model step with `abstain_if`, writes `triage-report.json` gated behind `hold: true` + `file.stat` verification, inspects/permits the held write, and verifies the signed receipt and chain (`checked: 3, ok: true`).

---

## 1. Time & Token Waste Breakdown

| Phase | Turns | Main Source of Friction |
|---|---:|---|
| **Discovery & YAML learning** | **5** | Biggest sink. No CLI command explains the ritual YAML format or tool argument/return schemas. `summonr tools --json` omits input/output schemas, so I had to scrape `toc.html` and 4 chapters of the mdBook docs via `curl`. |
| **Syntax guessing & `compile` loop** | **3** | Guessing return shapes of `file.list` (`object` with `.entries[].name`) and `file.read_text` (`object` with `.text`). Static type-checking caught all of them quickly, which saved runtime debugging. |
| **Grants / core / execution** | **4** | `allow` worked cleanly (though `grant_commands` was slightly repetitive). Lost 1 turn because `save` auto-started `summonr core` inside the networkless sandbox, requiring `core stop` and restart outside the sandbox to reach local Ollama. |
| **Approval & receipt verification** | **3** | Smooth mechanically, but noisy in context (`record --json` blew up to 36.6 KB). |
| **Mana / budget tuning** | **0** | Oversized mana on the first try (`requests: 5, tokens: 20000`) and never had to tune it. |

---

## 2. First-Guess Mismatches

1. **`summonr --help` omits `--home`**: I had to test `--home` against `demo --help` to confirm it's a global flag and where it can sit.
2. **Dual vocabulary bleed-through**: Even when I consistently used the plain-English verbs (`rituals`, `approval list`), the CLI replied in arcane terminology (`"The grimoire is empty. To inscribe a ritual, run summonr inscribe ..."`, `"❦ 1 PETITIONS AWAIT"`, `"summonr petition permit ..."`). Pick one dialect per invocation or stick to plain English in output.
3. **`summonr tools --json` has no schemas**: I expected `tools --json` to include parameter and return JSON Schemas for each tool (like an MCP tool list). It only returns `{reagent, tool, description, effect, determinism, provenance}`.
4. **Tool return shapes (`file.list`, `file.read_text`)**: I guessed `file.list` returns `string[]` and `file.read_text` returns `string`. Both return objects (`{entries: [{kind, name}]}` and `{text: ...}`). Worse, when I passed the object where a list/string was expected, `compile` said `has type object, expected a list` *without* listing the object's fields—even though accessing a wrong field (`entry.path`) *did* print `(known fields: kind, name)`.
5. **`each` step output shape**: I expected `steps.triaged.output` with `keep: [digest, classify]` to be `[{digest, classify}, ...]`. Instead it's an array of internal execution wrappers (`{effects, error, interrupted, item, outputs: {digest, classify}, status, steps}`), which leaked Summonr's runtime plumbing straight into my `triage-report.json`.
6. **Held run returns `outcome: "returned"` and exit code `0`**: I expected a distinct outcome like `held` or `pending_approval`. Returning `returned` + `0` means naive automation checking exit code / `outcome` will think the write already happened unless it also checks `data.petitions`.
7. **`grant_commands` omits `--home` and doesn't group scopes**: Returned 4 separate `summonr allow` commands (one per action) instead of 2 grouped by `--on root=...`, and dropped `--home`.
8. **Unlabeled `3` in `approval list`**: Plain `approval list` printed a stray `3` on its own line under `held by:`—which turned out to be `because.file_count` rendered with no key name.

---

## 3. Context Tax

Commands that dumped far too much into my context window:
- **`summonr record <id> --json` — 36.6 KB** for a 3-email run! It repeats the same triage payload **5+ times** across `effects`, `events` (26 raw events), `petitions[].arguments.text`, `petitions[].because.report_json`, and `result`.
- **`summonr tools` — 13.7 KB** of every built-in reagent (`colab.*`, `git.*`, `gh.*`, `data.*`, etc.) with no `--reagent file` filter.
- **`summonr run --wait --json`** — Emitted **17 `\r`-separated arcane spinner frames** (`◔ ⟁▽❖ s-... labours ...`) before the JSON, plus duplicated the full write payload in both `data.effects[].data.arguments.text` and `data.result`.
- **`summonr compile --json`** — Echoed back the entire ~3 KB normalized `definition` on success and duplicated `warnings` in both `data.warnings` and top-level `warnings`.
- **`summonr approval list --json`** — Duplicated the entire file payload in both `arguments.text` and `because.report_json`.

**What ideal agent-facing `--json` / `--brief` should look like:**
- **Zero spinner / stderr noise when `--json` is set** (no `\r` frames, ever).
- **Make `--brief` the default for `--json` on `run` and `record`**, with `--full` / `--events` opt-in. An agent's default `run --wait --json` envelope should be ~500 bytes:
  ```json
  {
    "ok": true,
    "run": "s-...",
    "outcome": "held",
    "usage": {"requests": 3, "tokens": 984, "ms": 2535},
    "result": { ... },
    "petitions": [{"id": "p-...", "op": "file.write_text", "target": "/.../out/triage-report.json", "bytes": 1304, "sha256": "..."}],
    "warnings": []
  }
  ```
- **Never duplicate large payloads** across `arguments`, `because`, `effects`, and `result`—pass a content hash + byte length + short preview in secondary fields.
- **`summonr tools <reagent>` / `summonr tools <reagent.tool> --json`** should return a single tool's exact input & output JSON Schema so agents don't burn turns scraping web docs.

---

## 4. Propensity & Market Fit (Honest Verdict)

- **If a human asked me to solve this exact task tomorrow without forcing Summonr, would I use Summonr or write a Python script?**
  **A Python script, 10 times out of 10.** Writing this in Python with `requests` + `pydantic`/`jsonschema` takes ~40 lines, 1 turn, zero DSL learning curve, zero daemon lifecycle, and clean JSON output. Summonr's DSL (`each`, `data.canonical_json`, `data.sha256`, `requires`, `mana`, `allow`) is way too heavy for one-off or ad-hoc tasks.

- **What specific jobs or threat models *would* make me genuinely prefer Summonr over Python/bash/raw MCP?**
  1. **Untrusted-input → privileged-write pipelines that run unattended or repeatedly** (inbox triage, PR/issue automation, invoice/expense routing, log-to-ticket pipelines) where prompt injection is a real risk and you want **compile-time taint checking** (write-target wards so model output can't pick arbitrary paths/URLs/branches, and model output can't disable `hold`).
  2. **Separating "agent that proposes/runs" from "authority that grants/approves"**: When the agent is isolated over MCP as a `familiar` with no shell access, Summonr's grant scoping + target-digest-bound holds + post-write `verify` actually enforce something a Python script cannot enforce on itself.
  3. **Auditable/regulated batch runs** where signed receipts, deterministic replay (`--record`/`--replay`), and hard token/time/request caps (`mana`) are contractual requirements, not nice-to-haves.

- **Assuming an agent-facing backend + graphical human control plane:**
  - **Missing on the agent-facing side:**
    1. **Introspectable schemas in the CLI**: `summonr tools <name> --json` with full input/output schemas, and a `summonr schema ritual` (or `summonr help ritual`) command so an agent can write valid YAML offline without web access.
    2. **Clean, compact default JSON**: No spinners under `--json`, no 5x payload duplication, and a clean way to project `each` outputs (e.g., `keep:` returning `{digest, classify}` rather than internal runtime wrappers—or a clear `values` field).
    3. **First-class `held` outcome** (or `pending_petitions` prominently flagged) so agents don't misread `outcome: "returned"` as "write completed."
  - **What the human UI should show so the human trusts me faster:**
    1. **Diff-first approval card**: Pretty-printed diff (or formatted JSON/text preview) of the exact bytes about to be written, *not* an escaped single-line JSON blob—plus the bound target state (`new file` vs `replacing sha256:…`) and what `verify` will check after clicking Permit.
    2. **Taint / provenance badge per field**: Visually highlight which inputs were **untrusted** (external files/emails), which values were **model-claimed** vs **deterministic**, and explicitly show "Write target path `out/triage-report.json` was NOT influenced by model output (warded)."
    3. **Side-by-side input → model verdict strip**: For batch runs (`each`), show each source email alongside its structured classification (with a big red pill on `prompt_injection` / `needs_escalation: true`) so the human can spot-check 3–20 items in 5 seconds and click **Permit** (or **Emend** a single row) with confidence.

---

## 5. Top 3 Changes Before Showing This to 100 Other Agents

1. **Make the CLI self-documenting for YAML & tools**: Add input/output JSON Schemas to `summonr tools <reagent|reagent.tool> --json`, include `(known fields: ...)` on *every* object-type mismatch in `compile`, and add `summonr help ritual` with a minimal copy-pasteable example. This alone cuts agent onboarding turns in half.
2. **Fix `--json` hygiene and context bloat**: Suppress all progress spinners when `--json` is passed, make `--brief` the default for `run --json` and `record --json`, and stop duplicating full payloads across `effects`, `because`, `arguments`, and `result`.
3. **Eliminate the dual-dialect leak and clean up `each` output**: When a user invokes plain-English commands (`rituals`, `approval`, `save`), keep all messages and suggested commands in plain English—don't snap back to `grimoire`/`inscribe`/`petition`. And give `each` a clean output mode (or unwrap `keep:` outputs) so writing a loop's results to a file doesn't dump Summonr's internal `{effects, interrupted, steps}` metadata into user artifacts.

---

## Appendix: Real-Time Friction Log (`PLAYTEST-LOG.md`)

- **Initial `--help`**: Very dense command surface (~55+ commands across 9 categories, each with two spellings like `receipt/epitaph`, `record/elegy`). `--home` is not shown in top-level `--help`, nor is the ritual YAML schema/quick-start pointer.
- **`summonr tools` context tax**: Dumped 13.7 KB of every built-in tool (including `colab.*`, `git.*`, `gh.*`, `data.*`) with no grouping or `--brief` hint; got truncated in my tool output.
- **`summonr rituals` inconsistency**: Even when invoked via plain-English `summonr rituals`, the empty-state message drops back into arcane jargon: `"The grimoire is empty. To inscribe a ritual, run summonr inscribe ./ritual.yaml."`
- **`summonr tools --json` lacks parameter schemas**: Only lists `reagent`, `tool`, `description`, `effect`, `determinism`, `provenance`—no input/output argument schemas! And there is no `summonr help tool file.read_text` or `summonr help ritual` in the CLI, forcing a trip to the web docs or trial-and-error against `compile`.
- **Web docs discovery**: `search_web` did not index `cold-iced-tea.github.io/summonr/`, so I had to curl `toc.html` and scrape `<main>` from mdBook pages.
- **First-guess mismatch on tool return shapes (`file.list`, `file.read_text`)**: Guessed `file.list` returns a list and `file.read_text` returns a string. `compile` caught both statically ("has type object, expected a list/string")—nice static typing!—but neither the error message nor `summonr tools --json` lists the actual output fields of `file.list` or `file.read_text`.
- **First-guess mismatch on `file.list` entry field**: Guessed `entry.path`, actual field is `entry.name`. Error message was helpful here (`known fields: kind, name`), unlike the earlier object-vs-list error.
- **`compile --json` context tax**: On success, echoes back the entire normalized `definition` JSON (~3KB for a tiny ritual) and duplicates `warnings` in both `data.warnings` and top-level `warnings`. (The `keep:` warning itself was genuinely helpful.)
- **`grant_commands` ceremony**: Exit code 4 + `data.grant_commands` is helpful, but it emits 4 separate commands (one per action) instead of grouping same-scope actions (`--select list,read_text`), and omits the `--home` flag that was passed to `run`.
- **Progress spinner / stderr noise under `--json`**: `run --wait --json` emits an arcane spinner line (`○ ♂⟁◇ s-... labours · 0 requests · 0 tokens · 00:00` with `\r`) even in `--json` mode, polluting combined stdout/stderr captures.
- **Verbose failure envelope**: `run --wait --json` dumped a huge nested JSON blob (inputs, mana, effects, partial item maps, cleanup array, shadow_cost_microusd, etc.) even for a 1-item connection failure.
- **17 spinner frames printed under `--json`**: `run --wait --json` dumped 17 `\r`-separated progress frames (`◔ ⟁▽❖ s-... labours ...`) before the JSON envelope.
- **Double payload in `run --wait --json`**: The full `triaged` JSON appeared twice—once string-escaped inside `data.effects[4].data.arguments.text` and again in `data.result.triaged`.
- **Surprising `each` output shape**: `steps.triaged.output` is an array of verbose internal step-status envelopes (`{effects, error, interrupted, item, outputs, status, steps}`) rather than just the kept outputs (`{digest, classify}`), leaking Summonr's internal runtime metadata directly into my `triage-report.json` payload.
- **Held run returns `outcome: "returned"` (exit 0)**: The run finishes with `outcome: "returned"` even though the write is still pending approval (`written.held: true`); callers must inspect `data.petitions` rather than `outcome`.
- **`approval list` UX & context tax**: Plain output drops back to arcane `PETITIONS` / `summonr petition permit`, dumps a single-line escaped JSON string for `Arguments:`, and prints a mysterious unlabeled `3` under `held by:` (turns out to be `because.file_count`). `--json` duplicates the entire write payload in both `arguments.text` and `because.report_json`.
- **`record --json` massive context tax**: Dumped **36.6 KB** for a 3-file run—repeating the same triage payload ~5+ times across `effects`, `events`, `petitions.arguments.text`, `petitions.because.report_json`, and `result`.
- **`receipt --json` double-encoded JSON**: `data.body` and `data.link` are JSON-encoded strings inside JSON (necessary for signing canonical bytes, but annoying to query without a second `json.loads`). `verify --json` was refreshingly tiny and clean.
