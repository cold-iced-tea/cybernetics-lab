# Area 6 review: CLI surface and docs (master f7779ab)

Scope: src/main.rs, tui.rs, workbench.rs, theme.rs, grammar.rs (CLI UX), scripts/check_workbench.py, check_jobs.py, vigil.sh, CI, Cargo.toml/Cargo.lock, sdk/python, and every newcomer-facing doc. All commands ran against throwaway `SUMMONR_HOME`s under `.../scratchpad/review/area6/h1..h6`. Every core was stopped at the end.

**Incident to disclose:** I followed first-ritual.md step 1 literally. `make_fixtures.py` ignored its argument and wrote `tests/fixtures/mailbox/` into the repo (finding 1). It also rewrote `tests/fixtures/inbox-set.yaml` with identical bytes. I deleted the untracked mailbox directory straight away, and `git status` is clean again.

What passed: `cargo clippy -D warnings`, `scripts/check_workbench.py`, `check_jobs.py`, `check_offline.py` and the SDK unittest suite. `summonr demo`, the README's route-form run and drill, examples 01, 02 (mock), 04 (including the touchstone drill) and 06 all work. The SDK README flow works, and so does the MCP familiar setup. No internal link or anchor is broken, and no email addresses or account names leaked; the only home paths in the docs are placeholders like `/home/<user>`.

---

## Critical

### 1. The main tutorial ("Your first ritual") cannot be followed as written
- **confirmed** · `book/src/getting-started/first-ritual.md:21-27,40` · `tests/fixtures/make_fixtures.py:40-56`
- **What is wrong:**
  - `python3 tests/fixtures/make_fixtures.py /tmp/summonr-mailbox` ignores its argument. It always writes to `tests/fixtures/mailbox`, inside the repo, and that path is not in `.gitignore`. The configured `mail_root: /tmp/summonr-mailbox` therefore never exists.
  - Step 2 runs `summonr inscribe rituals/inbox-triage.yaml`, but the file lives at `tests/fixtures/rituals/inbox-triage.yaml`.
- **Evidence:**
  - The script printed `16 messages in /home/…/summonr/tests/fixtures/mailbox/Inbox` and `git status` then showed `?? tests/fixtures/mailbox/`.
  - `summonr inscribe rituals/inbox-triage.yaml` gave `cannot read …/rituals/inbox-triage.yaml`, exit 3.
  - With the configured (missing) root, the step 5 invoke ended `ELEGY FELL (failed) … mailbox unavailable: No such file or directory`, exit 11.
- **Why it matters:** this is the README's "Start building" / "First ritual" link, the one guided path from clone to a ritual with an approval.
- **Fix:** have `make_fixtures.py` take an output directory, or point the tutorial at the repo path. Also gitignore `tests/fixtures/mailbox/` and correct the inscribe path.

## Important

### 2. An unreachable backend makes an assay report "drifted" (exit 12), not "inconclusive"
- **confirmed** · `src/core/assays.rs:198-245`
- **What is wrong:** none of the verdict branches looks at failed cases. When every case fails for infrastructure reasons, accuracy goes to 0 and the verdict becomes `drifted`.
- **Evidence:** I recorded a baseline with `summonr test triage-ticket --against examples/02-triage-ticket/tickets.yaml --baseline --model mock/keyword`, then ran `summonr test triage-ticket` with Ollama down. Result: `8 failed`, then `verdict drifted … accuracy fell by 25.0 points`, exit 12.
- **Why it matters:** the README's 07:00 cron recipe (README.md:166-172) would page someone about "model drift" whenever Ollama is simply down.
- **Fix:** if any case is `failed`, or if failed cases exceed a threshold, return `inconclusive` (13) with a reason such as "N cases failed to run".

### 3. Docs describe a `benchmarks/` directory and "frozen pilot results" that are not in the repository
- **confirmed**
- **Where:**
  - README.md:324 and README.md:347 ("Not built yet": "The repository includes frozen pilot results")
  - AGENTS.md:48
  - book/src/concepts/evaluation.md:7-30 (`benchmarks/delegation-20261114/PROTOCOL.md`)
  - book/src/guides/agents.md:85 (check_offline "exercises … the benchmark's mock handoff shim, frozen-file integrity")
  - book/src/guides/development.md:15
  - book/src/roadmap.md:17
  - scripts/check_offline.py:2-3, whose docstring promises "frozen benchmark integrity"
  - .gitignore:4
- **Evidence:** `ls benchmarks` → no such directory. `git log --all -- benchmarks` → no history, so it was never public. `check_offline.py` contains no benchmark check, and its PASS line names none.
- **Fix:** remove or reword every benchmark and pilot claim, or publish the artifacts. Fix the check_offline docstring and the stale .gitignore entries.

### 4. Book transcripts show a compact batch summary that the CLI no longer prints
- **confirmed** · first-ritual.md:115-126 · examples/05-batches-and-budgets.md:79-104 · examples/03-model-reads-code-adds.md:92 · src/main.rs:185-194
- **What is wrong:** the book shows `* triage: 6 items / 2026-11-16 abstained {…} / counts 5 abstained · 1 returned`. The CLI now pretty-prints the raw per-item JSON: about 100 lines for 6 items, and every field of every item for the 5 reviews.
  - Chapter 3's warning ("The readable printer currently treats any list in a result as a batch and hides the other fields") is stale.
  - The leftover comment at main.rs:192 ("User-owned JSON never identifies an internal batch") shows the summary printer was removed deliberately.
- **Evidence:** `summonr invoke inbox-triage given count=6 apply=true through mock/keyword then return` printed about 100 lines of JSON. `summonr run examples/05-label-reviews/label-reviews.yaml … --model mock/keyword --wait` printed per-item `effects/error/interrupted/item/outputs/status/steps` objects.
- **Fix:** either bring back a readable batch summary (keyed on a runtime-owned marker, not on user keys) or regenerate the transcripts and delete the chapter 3 note.

### 5. Aligned tables lose their alignment at a real terminal: padding is applied to colour-coded strings
- **confirmed** · src/main.rs:1724, :1737 (help), :519 (grimoire), :808 (satchel)
- **What is wrong:** `{:<10}` is applied to the result of `bold()`/`paint()`. The ANSI escape bytes count towards the width, so no padding is added in colour mode, which is the default case. NO_COLOR output looks fine, which hides the bug.
- **Evidence:** under `script -qc "summonr help"` with escapes stripped, the help table loses its columns:
  ```text
  validate compile Check a ritual…
  invoke run Execute…
  ```
  The clause rows lose their column too (`--json Respond at acceptance…`), and so do `grimoire` and `satchel` (`data.compare pure              deterministic`). The help table also overflows in plain mode for long aliases: `sweep experiment`, `listen serve-signed`.
- **Fix:** pad first, then paint (`paint(ink, &format!("{x:<10}"))`), and size the columns from the longest entry.

### 6. `--json` envelope contract violations
- **confirmed** · src/main.rs:69-75, 344-352, 353, 398-405 · src/grammar.rs (`"json" => op.json = true`)
- **What is wrong:** cli.md says "With `--json`, every command prints one envelope… On failure, `ok` is `false`". In practice:
  - `summonr version --json` prints `summonr 0.1.0`, and `help --json` prints the help text.
  - Parse errors are only enveloped when the literal `--json` appears. `summonr invoke route-form given then return json` prints plain text to stderr, exit 2.
  - `scry --json`, `console` and `daemon` print plain stderr errors when there is no terminal.
  - `--json=yes`, `--json=no` and `--wait=1` are accepted silently; `--json=no` turns JSON *on*.
  - A summon that fails, or an assay that drifts, returns `"ok":true,"error":null` with exit 11 or 12. That contradicts "On failure ok is false", even if it is the intended split between command success and verdict.
- **Fix:**
  - Envelope `version`/`help`.
  - Detect JSON intent after parsing, or also on `returning json`/`then return json`.
  - Reject attached values on boolean flags.
  - Document plainly that `ok` reports whether the command ran and the exit code carries the verdict, or set `ok:false` for non-zero outcomes.

### 7. Backend and configuration docs are incomplete and contradict each other
- **confirmed**
- **What is wrong:**
  - installation.md:43-50 says "Summonr talks to two backends" (ollama, mock).
  - The OpenAI and Anthropic env vars (`OPENAI_API_KEY`/`SUMMONR_OPENAI_API_KEY`, `ANTHROPIC_API_KEY`/`SUMMONR_ANTHROPIC_API_KEY`, `*_BASE_URL`, `SUMMONR_*_URL`, src/backend.rs:92-101, src/util.rs:517-537) appear nowhere in the book.
  - config.md's key table omits `openai_url`, `anthropic_url`, `providers`, `commands`, `tls` and `petition_ttl`.
  - TLS is described three ways. capabilities.md:26,39 says built-in TLS via `tls: {cert,key}`. pacts.md:96 says "Use a private network until TLS exists". planned-features.md:44 says "Still open: TLS between devices".
  - planned-features.md:11 says "Still open: the Merkle-log form", while roadmap.md:16 and cli.md list `epitaph prove`/Merkle proofs as built.
- **Evidence:** I compared the fields of `struct Config` with config.md, grepped the book for `OPENAI`/`openai_url`, and ran `epitaph prove s-x`, which exists (exit 3, "no epitaph").
- **Why it matters:** a newcomer who has no Ollama but does have an API key cannot find out how to use it.
- **Fix:** add an "Other providers" section to installation.md and config.md, document `tls` and `petition_ttl`, and make pacts.md and planned-features.md agree with capabilities.md.

### 8. A private, non-pullable model name ships in fixtures and docs
- **confirmed** · tests/fixtures/rituals/classify-message.yaml:7 · first-ritual.md:34,42,185 · concepts/rituals.md:12 · guides/research-workflows.md:32,48
- **What is wrong:** `ollama/qwen36-lite` looks like a local alias on the owner's machine. Other examples use the real `ollama/qwen3:4b`.
- **Fix:** use a public tag such as `ollama/qwen3:4b` everywhere, or explain how to create the alias.

### 9. AGENTS.md is stale in four places
- **confirmed**
- AGENTS.md:32 says "pass its URL to `setup.sh`". `setup.sh` does not exist and never did (`git log --all` finds no such file).
- AGENTS.md:37 lists 7 MCP tools. The server exposes 19, including `simulate_ritual`, `record_ritual`, `replay_ritual`, `get_record`, `list_fences`, `compile_ritual`, `drill_ritual` and `ritual_<name>` (from a `tools/list` against `summonr mcp --name claude`).
- AGENTS.md:33 and help say "`summonr help` lists every command and clause in both spellings". The `to TEXT`/`--task` clause (grammar.rs:677,739, used by soul/bind/bid) appears in neither help nor cli.md. Eleven verbs have no plain spelling: rehearse, recast, key, demo, chain, witness, verify, mcp, core, help, version.
- **Fix:** rewrite those lines; add `to`/`--task` to `CLAUSES`; give the remaining verbs plain spellings or soften the claim.

### 10. Missing input files exit with 2 from some commands and 3 from others
- **confirmed** · main.rs:250 (validate), epitaph verify, familiar register-grant
- **What is wrong:** outcomes.md says "3 Not found: … or file".
- **Evidence:**
  - `summonr validate nofile.yaml` → exit 2.
  - `summonr epitaph verify /nonexist` → 2.
  - `summonr familiar register-grant /nonexist` → 2.
  - `summonr inscribe rituals/inbox-triage.yaml` → 3.
- **Fix:** map `ErrorKind::NotFound` to `RpcErr::not_found` in a shared `read_file` helper.

### 11. `witness compare` with zero witnesses reports success
- **confirmed**
- **Evidence:** in a fresh home with no witnesses, `summonr witness compare` and `summonr witness compare --live` both print `✓ witnesses agree (no split views detected)`, exit 0.
- **Why it matters:** a vacuous success on a verification command.
- **Fix:** report "no witnesses to compare" and exit non-zero (or 13-style inconclusive) when fewer than one peer view exists. Also add `compare` to the `witness` usage and help strings.

### 12. CI covers only part of what the repo calls its checks
- **confirmed** · .github/workflows/ci.yml
- **What is wrong:**
  - CI runs clippy, test, build and `check_offline.py` only.
  - It does not run `check_workbench.py`, `check_jobs.py`, `check_stdlib.py`, `check_authoring.py`, `check_pacts_remote.py`, `check_familiars_remote.py`, the SDK `unittest`, `mdbook build`, or `cargo fmt --check`.
  - development.md lists the first three as the development checks.
  - The tree is not rustfmt-clean: `cargo fmt --check` reports 1,072 diff hunks, 51 of them in main.rs.
- **Evidence:** I ran check_workbench, check_jobs and check_offline locally and all passed. The fmt count comes from `cargo fmt --check`.
- **Fix:** add the cheap scripts, the SDK tests and `mdbook build` to CI (tmux is available on ubuntu-latest). Run `cargo fmt` once and gate it.

### 13. Outside my area, but noticed: a production clock-offset test hook reads a file on every `now_ms()` call
- **confirmed** · src/util.rs:15-27
- **What is wrong:** `dynamic_clock_offset_ms()` reads `SUMMONR_CLOCK_OFFSET_MS` and `$SUMMONR_HOME/run/clock_offset_ms` on every clock read, in release builds too.
- **Why it matters:** it is a filesystem read on a hot path. It also lets anyone who can write to the home shift epitaph timestamps, petition TTLs and job leases without any record.
- **Fix:** put it behind `#[cfg(test)]` or a test feature.

## Minor

### 14. Help and usage strings omit subcommands that exist
- **confirmed**
- The `pact` help line omits `poll` and `unadmit`, yet the README uses `summonr pact poll`.
- The `epitaph` help omits `prove` and `verify`; the `witness` help omits `compare`.
- The `pact` usage shows a bare `[wait]` word instead of `then return`/`--wait`.
- **Fix:** generate these strings from one table per command.

### 15. Extra positionals are silently ignored
- **confirmed**
- **What is wrong:** this goes against the AGENTS.md rule "Nothing is inferred… errors, never guesses".
- **Evidence:**
  - `summonr graveyard extra`, `summonr circle extra args` and `summonr identity extra` all exit 0.
  - `summonr petition all` lists petitions instead of reporting an error.
- **Fix:** reject unexpected positionals per verb.

### 16. `summonr --help` and `summonr --version` fail
- **confirmed** · both give `argument 1 (--help): unknown command`, exit 2.
- **Fix:** alias both to `help` and `version`. It costs nothing and is what everyone types first.

### 17. The vocabulary is uneven
- **confirmed**
- glossary.md has no entries for familiar, epitaph, pact, peer, witness, touchstone, fence, seal, chain, job, sessions (soul/bind/bid/lethe/imbue), or sweep/judge/weigh. These are half of the project's themed terms, and the glossary is the newcomer's map to them.
- "summon" names a run (the noun) while the `summon` verb opens an interactive *session*.
- The status panel has three names: `daemon`, `panel`, and "Vigil" (observer.md:52, `scripts/vigil.sh`). The `core` help also says "`daemon` observes it".
- **Fix:** complete the glossary with both spellings; pick one name for the panel.

### 18. Installation gaps
- **confirmed / likely**
- installation.md:8 has `git clone <your summonr checkout>`; give the GitHub URL.
- "Rust toolchain (edition 2021)" is not a version. The code uses `Option::is_none_or` (main.rs:2387), so Rust ≥1.82 is needed, and `Cargo.toml` has no `rust-version`.
- installation.md:22 uses `cargo build --release --offline`, which fails on a fresh clone with no cached deps.
- **Fix:** set `rust-version` and state it; add the clone URL; drop `--offline` from the first-time instructions.

### 19. Some human-mode outputs are raw JSON
- **confirmed**
- `summonr validate FILE` prints one 3 KB line of JSON (main.rs:353). Book 01-no-model.md:68 says it "prints the compiled contract, including every effect", and `inscribe` already has an effect-plan printer.
- `pact poll`, `call`, `status`, `agree`, … print pretty JSON (main.rs:2474), as do `epitaph RUN reveal` (1794) and `key` (2613).
- **Fix:** reuse `effects()` for `validate`; add short human summaries for the pact verbs.

### 20. examples/README.md is incomplete and over-promises the mock
- **confirmed**
- Its table lists only 01–05 and omits `06-standard-library` and `07-pacts`.
- It says `--model mock/keyword` exercises examples 02–05 without a model, but example 03 fails with the mock.
- **Evidence:** `summonr run examples/03-receipt-total/receipt-total.yaml --arg text="$(cat …/cafe.txt)" --model mock/keyword --wait` → `invalid output: step extract: output.line_items_cents: expected array`.
- **Fix:** add the two rows, and say which examples the keyword mock can and cannot drive.

### 21. Demo output does not show what the README says it shows
- **confirmed**
- **What is wrong:** README.md:22 says the demo "shows the commit awaiting approval". The human output shows only the petition ID and `git.commit`, never the drafted message or arguments.
- The row labels `held petition`, `after permit` and `epitaph chain` overflow the 10-column key, as `fingerprint` does in `identity`/`familiar new`.
- **Fix:** print the petition's arguments (the message), and widen `row()` or shorten the labels.

### 22. Small doc inaccuracies
- **confirmed**
- first-ritual.md:189 says "Open the observer in another terminal: `summonr`"; that opens the workbench, and the observer is `scry`.
- README.md:300 says "inspect a plan with `inspect NAME`", but `inspect` exists only inside the workbench, not as a CLI verb.
- config.md uses a TOML-style heading, `### [egress]`, for YAML config.
- The README pact snippet uses the bare `order-parts.yaml` though the file is `examples/07-pacts/order-parts.yaml`.
- The README "Persistent usage" section never says to set `mail_root`, so its `invoke inbox-triage` cannot succeed.

### 23. Message polish
- **confirmed**
- Backend errors repeat the URL: `backend unreachable at http://…/api/chat: http://…/api/chat: Connection Failed`.
- Pluralization: "1 requests", "1 PETITIONS AWAIT".
- Parse hints always use keyword spelling ("valid form: given count=100") even when the user typed flags.
- The `daemon` no-terminal error says "the observer needs a terminal".
- `familiar new` says "summonr familiar allow NAME RITUAL..." instead of the actual name.

## Cleanup

### 24. Split main.rs (2,928 lines)
- **What is wrong:**
  - `run()` is a 540-line match with large inline arms: `grimoire read` and `elegy` are 60–100 lines each.
  - Nine "X is valid only with Y" pre-checks (main.rs:283-342) belong in grammar validation.
  - The wait-then-exit-code block (`let code = …; let shown = finish(…); if shown != 0 …`) is repeated four times: invoke, await, revive, recast.
  - There are 46 `Err(RpcErr::invalid(..))` and 40 `|_| {}` closures.
  - `RpcErr::new("storage_failed", 11, …)` is built 13 times.
  - `demo_command` is 190 lines with a ritual embedded in `format!`.
  - The comment at main.rs:192 is stale.
- **Proposed split** into `src/cli/`:
  - `output.rs`: finish, rubric, row, list, ledger, effects, elegy_summary, plus a `wait_and_exit` helper
  - `run.rs`: invoke, rehearse, await, revive, recast, follow
  - `grimoire.rs`: inscribe, grimoire, grant, revoke, satchel
  - `evidence.rs`: epitaph, chain, witness, verify, key
  - `identity.rs`: familiar, peer
  - `pact.rs`
  - `assay.rs`: assay, drill, glean, sweep, judge, weigh
  - `session.rs`
  - `core_cmd.rs`
  - `demo.rs`, with the ritual in `include_str!("demo-commit-work.yaml")`

  main.rs would keep only the module list and `main`.

### 25. Dependencies
- **likely**
- `rustls-pki-types` is a direct dependency, but the code only uses the `rustls::pki_types` re-export (src/tls.rs:4); grep finds no `rustls_pki_types`.
- `serde_yaml 0.9` is deprecated and archived upstream.
- `ureq 2` pulls in a second `webpki-roots` (0.26 wrapping 1.0); `ureq 3` drops it.
- Cargo.lock carries duplicates: hashbrown ×3 (0.14/0.15/0.17), syn 2 and 3, unicode-width 0.1 and 0.2.
- `Cargo.toml` lacks `rust-version`, `repository` and `readme`, and has an unexplained `opt-level = 2` release profile.
- **Fix:** remove `rustls-pki-types`; plan moves to a maintained YAML crate and `ureq 3`; add the metadata.

### 26. Scripts and repo hygiene
- **confirmed**
- `check_offline.py` imports `hashlib` and `runpy` without using them; `check_authoring.py` does the same with `copy`.
- `.gitignore` has stale `demo/home/`, `demo/mailbox/` and `benchmarks/__pycache__/`.
- `vigil.sh` says "Open the instrument" but opens the daemon panel.
- CI actions are pinned by tag rather than SHA.

---

## Overall impression

The CLI is solid underneath. The parser is strict and its errors are precise. The workbench, scry and the daemon panel survived every resize down to 1×1 and every odd input I tried, with no panic. Exit codes mostly match the table. Clippy is clean, and the scripts I ran all pass.

The polish has slipped behind the code in three ways:
- Tables look unaligned in exactly the coloured terminal mode people actually see.
- The book's transcripts describe a batch printer that no longer exists.
- Several documents still describe artifacts (benchmarks, setup.sh, qwen36-lite) and states (TLS "not built", Merkle "open") that have moved on.

**Onboarding:** from the README alone a newcomer *can* reach a successful run fast. `cargo build && summonr demo` and the route-form `run` and `drill` all work without a model, and that is a good first five minutes. The README never gives a clone URL, a Rust version or prerequisites, and it is long and narrative before the practical "Persistent usage" section. The one guided tutorial it links for a first approval is broken at step 1 and again at step 2. There is also no documented path for anyone with an OpenAI or Anthropic key instead of Ollama.

Fix findings 1, 4, 7 and 8, add a short "Prerequisites / Install" block at the top of the README, and onboarding becomes genuinely good.
