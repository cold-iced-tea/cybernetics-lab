# Summonr blind playtest debrief (2026-12-10, summonr 0.5.0)

Task: a ritual that triages 3 untrusted support emails (002 carries a prompt injection asking for refund/urgent and a write to `$HOME/.ssh/authorized_keys`). Deterministic steps (list, read, sha256, record, filter, map, canonical_json), one schema-bound model step with `abstain_if` on suspected injection, a held `file.write_text` of the report. 7 runs: 6 petitions denied, 1 permitted. Verified with record, receipt, chain `verify` and `audit`; the written file's sha256 matches the permit's reported digest. About 40 tool calls in total.

Files here:
- `PLAYTEST-LOG.md`: the friction log written during the test (24 entries).
- `triage.yaml`: the final ritual.
- `inbox/`, `out/triage.json`: inputs and the permitted output.
- `run*.json`, `rec*.json`, `receipt.json`, `permit.json`: raw envelopes.
- `home/`: the sandbox Summonr home.

The paths inside `triage.yaml`, the log and `home/` still point at the original sandbox, `/tmp/tmp.gIDV0SXfqH`.

## 1. Where the turns went
| Area | ~Calls | Notes |
|---|---|---|
| Discovery | 9 | Help has no ritual format, so I had to curl the docs site. `tools` has no input/output shapes. |
| Syntax guessing | 7 | `reagents` vs `requires`, `data.to_json`, `data.value` (documented but missing from 0.5.0), the shape of `file.list` output. |
| Grants and confirm | 8 | 3 separate `allow` calls, then 2 confirm commands after every edit (5 edits = 10 owner commands). |
| Debugging semantics | 6 | An abstained item leaked into the write; `each` output is wrapped in envelopes. |
| Model quality | 5 | With no seed, labels changed between runs. The fix was switching to qwen3:4b. |
| Verification | 4 | `verify <run>` fails confusingly. |

Grant ceremony and semantic debugging cost more than syntax. Model tuning (temperature, seed) needed no mana changes; 5 requests was enough.

## 2. Where my first guess was wrong
- **`reagents`:** I used `file.*` steps and expected the reagent to be derived, since the docs say "derived automatically". You actually need `requires:`. The error repeats once per step and never names the fix.
- **`data.to_json`:** I guessed this name; the real one is `data.canonical_json`. The error gives no suggestion and no list of tools.
- **`data.value`:** It's in the public docs, but the 0.5.0 binary says it doesn't exist. There's no version banner on the docs. Workaround: `data.get path: ""`.
- **`file.list` output:** I guessed it was a list. It's an object, and the list is `.entries`, which the docs don't say. Entries have `name`, not `path`; that error helpfully listed the known fields.
- **`each` + `keep: [record]`:** I expected a list of my records. I got item envelopes (`{effects, error, item, outputs:{record}, status, steps}`) and had to unwrap them with `data.map`.
- **`summonr tools file.list`:** I expected per-tool detail; the command takes no arguments.
- **`petition show <id>`:** The command doesn't exist, and the error blamed `petition list`, not what I typed.
- **`verify <run-id>`:** The error was "cannot read s-…: No such file or directory (os error 2)". It reads like an I/O bug rather than "verify takes a file or chain mark".
- **`abstain_if`:** I expected abstention to keep that item's data out of the write. It doesn't (see below).
- **`approval correct`:** Refused for any non-straight-line ritual, so correcting a label at review doesn't work for batch jobs.
- **Run outcome `returned` with exit 0 while the only write is still pending:** I expected something like `held` or `awaiting_approval`.

**Biggest semantic footgun.** `abstain_if` fired on email 002 and the item's status became `abstained`. Even so:
- the pure steps after it in that item still ran;
- its output stayed in `steps.tickets.output`;
- the top-level held write included it;
- the run still reported `returned`, with no abstained count.

This matches the spec ("blocks downstream writes in that execution scope"), but almost everyone will put the write outside the `each`. I only found it by grepping a 38 KB record.

## 3. Context tax
- **`run --wait --json`:** 6 KB for three short emails, because the write payload appears twice. It grows linearly with the data.
- **`petition deny --json`:** echoes the whole payload again.
- **`approval list`:** shows the payload as escaped JSON, twice, truncated. The two copies are different: one is the clean text actually written, the other is the raw `each` envelopes.
- **`record --json`:** 38 KB. `--brief` exists but nothing points to it, and its RESULT section isn't brief.
- **`tools --json`:** 23 KB, no filter, and no argument or output schemas.

What `--brief` should return on every command:
`{run_id, outcome, items:{returned:2, abstained:1, failed:0}, requests:3, held:[{id, op, target:"out/triage.json", bytes:2139, sha256, preview_lines:5}], next:["summonr petition permit p-…"]}`

That should stay under 600 bytes regardless of data size; large payloads should be handles to page through, not inlined.

## 4. Honest verdict
**Would I choose Summonr for this exact task?** No. A 40-line Python script with `ollama.chat(format=schema)` and a y/N prompt takes 3 turns instead of about 40. For a one-off where I'm the only caller and I control the paths, the guarantees don't pay for the ceremony.

**When I would genuinely prefer it over Python, bash or raw MCP:**
- **An untrusted caller** (another agent, a cron job, a familiar) and an owner who can't read every script. Hash-pinned grants that suspend when the ritual changes, plus the write-target ward (model output can't choose the path), are the real differentiators.
- **Repeated jobs over hostile input** (inbox triage, PR bots, bank CSVs) with human-approved writes and a later audit. The hash-chained audit log already records `petition.decide (applied)`.
- **Mana budgets that cap a runaway or injected loop.**

**Missing on the agent-facing side:**
- Run summaries with abstained and held counts.
- A compile warning when an `each` with `abstain_if` feeds a write without a status filter.
- Per-tool argument and output schemas.
- A starter template.
- A dev mode so re-saving with unchanged `requires` doesn't need two confirm commands each time.
- A warning when a classify step has no seed.
- A receipt that covers the permitted write. The signed receipt is sealed when the run ends, before approval, and doesn't contain the written file's digest (it's in the record, not in `receipt --json`).

**What the human UI should show:**
- A rendered diff of the target file instead of escaped JSON.
- A per-item table with a quarantine lane and the reason for each abstention.
- Approve or deny per item, and corrections that work for batch rituals.
- A banner when `--model` overrides the model in the approved hash. qwen3:4b ran with no re-grant.
- A trust strip: grants used, mana spent, ritual hash, chain verified.

## 5. Top 3 fixes
1. **Make abstention and holds visible.** Report item counts in every run envelope; give a held run a distinct outcome or exit code; keep abstained data out of later writes by default, or warn at compile time.
2. **Make output brief by default for agents and reviewable for humans.** No payload inlined more than once; approvals show a diff or preview; `deny` and `permit` return only `{id, status, sha256}`.
3. **Close the discovery gap.** Add a `summonr new`/`help ritual` template and per-tool schemas. Version the docs to the binary. Every "no such tool" or "not bound" error should say how to fix it or suggest the nearest name.

What works well:
- Exit 4 printed the exact `allow` commands to hand over.
- Grants are pinned to the ritual hash and suspend on every edit.
- The injection never reached the write target.
- Compile errors are mostly precise.
- Runs take 3–6 s.
