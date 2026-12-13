# Area 5 review: epitaphs, witnesses, TSA, pacts (summonr @ f7779ab)

Scope: `src/epitaph.rs`, `src/core/epitaphs.rs`, `src/core/witness.rs`, `src/tsa.rs`, `src/pact.rs`, `src/core/pacts.rs`, their tests, and `scripts/check_pacts_remote.py`.

The repository was not modified. The repros live in a scratch copy:
`/tmp/claude-1000/-home-ozymandias/7ef75e18-02a0-4ad6-98fe-0e42ebf09cab/scratchpad/review/area5/repo/src/core/review_repro_tests.rs`. Run them with
`CARGO_TARGET_DIR=…/area5/target cargo test --offline review_repro -- --nocapture --test-threads=1`. All 7 pass, which means each bad behaviour described below actually happens.

Things I checked and found sound:
- Signature domains are distinct and NUL-terminated, and every check uses `verify_strict`.
- Link, body and entry checks verify the raw bytes before parsing them.
- Event fingerprints are length-safe (fixed 64-hex values, NUL separators, and the seq is bound into the bytes).
- A mark is checked against recomputed hashes.
- The run epitaph is written in the same transaction as the run's end, including crash recovery.
- `openssl ts -verify -digest … -CAfile` ties the token to the right digest and checks the certificate chain.
- `verify` never trusts a key named only inside the file.
- Clippy is clean for these files.

---

## 1. Critical: a reaction error after commit wedges the caller and makes an honest caller look like it forked the thread
**Confidence:** confirmed (repro `repro_caller_wedged_after_callee_reaction_error`, using fault injection)

**Where**
- `src/core/pacts.rs:320-341` (`receive`)
- `:497-508` (`flush`)
- `:524-528` (`take_entries`)
- `:411-421` (`confirm_own`)

**What is wrong**
- `receive` commits the counterparty's entry, then runs `on_received` (`start_call`, `apply_caller_decision`, …). If that second step fails, the error goes back to the sender, even though the entry is already stored.
- The caller's `flush` treats any error that is not exit 8 and not `state_conflict` as "the callee refused it outright; it will never be stored", so it deletes the outbox row.
- On the next sync the callee returns that entry. `take_entries` sends any own entry with `n > head` to `confirm_own`, which refuses it with "entry was not waiting in this core's outbox". Every poll after that fails.
- The next caller entry is signed again on the old head. That gives a second entry from the same signer on the same `prev`, so the callee records a **fork** and freezes the pact.

**Evidence** (repro output, after the callee's storage was repaired)
```
CALL ERR: storage_failed … no such table: pact_calls
POLL: {"errors":[{"error":"entry was not waiting in this core's outbox"}]}
SECOND CALL: state_conflict … this entry forks the pact's thread … the pact is frozen
```
- The honest caller is now on record with signed "evidence that it equivocated", and the pact cannot recover.
- A milder form of the same root cause: the callee crashes between committing a Call entry and `start_call`'s INSERT/`invoke`. The caller resends the identical bytes, `store_received` answers `Duplicate`, and `on_received` never runs again. Nothing at startup looks for Call entries that have no `pact_calls` row (`src/core.rs:393-401` only handles runs that already exist). The call is never run or delivered, and the caller waits forever.
- Realistic triggers besides storage faults:
  - `petition_decide_as` returning not_found or conflict when a Decide entry arrives as the deadline passes or a claim races;
  - `settle_if_pact` → `append_own` failing.

**Suggested fix**
- Commit and reaction must not share one error channel. Once the entry is stored, answer `stored`. Make reactions idempotent and re-run them from the thread at startup and on every poll, for example "Call entries without a `pact_calls` row" and "Decide entries whose petition is still pending".
- In `confirm_own`, accept an own entry that verifies under this core's key even if it is no longer in the outbox.

## 2. Important: a pushed delivery skips the delivery-epitaph check
**Confidence:** confirmed (repro `repro_pushed_delivery_skips_epitaph_check`)

**Where:** `src/core/pacts.rs:534-548`. The check exists only in `take_entries`. The push path `dispatch_counterparty("pact_post") → receive → store_received → on_delivered` never calls `check_delivery_epitaph`.

**What is wrong**
- With mutual admission, the callee pushes deliveries to the caller (`push_to_peers_async`). That is the configuration in `multiparty_pact_with_witness_and_callee_push`.
- A Deliver carrying an epitaph signed by an unrelated key was stored on the caller. The pact stayed `agreed`, and acceptance went ahead on the forged result. The pact concept docs say such a delivery "freezes the pact".
- The offline `verify_thread` would reject the same thread, so the two views diverge.

**Suggested fix:** move the delivery check into `store_received`, or a shared `check_entry_semantics`, so every ingestion path runs it. Use the same function in `verify_thread`.

## 3. Important: `summonr verify` trusts an unchecked hash column and ignores invalid countersignatures and failed timestamps
**Confidence:** confirmed (repros `repro_rewritten_head_with_stale_hash_column_passes_verify` and `repro_invalid_countersignature_does_not_fail_verify`)

**Where**
- `src/core/witness.rs:353-365` (`witness_status` joins `e.hash`)
- `:323-335` (`timestamp_status`)
- `src/core/epitaphs.rs:460-521` (`chain_verify` never reads the `hash` column and never checks it against `hash(link)`)
- `src/main.rs:1946-1975`

**What is wrong**
- "matches" compares the witness's or TSA's hash with the stored `epitaphs.hash` column. Nothing ever checks that column against the link.
- Rewriting the witnessed head works like this: re-seal it with a changed body and keep the run row consistent, but leave the `hash` column alone. The result is `ok: true` with `witnesses[0].matches: true`, while the real head hash differs from the countersigned one.
- This is exactly the rewrite that witnesses exist to expose. The existing test `verify_flags_witnesses_and_timestamps_the_chain_no_longer_matches` passes only because `reseal_all_core` also rewrites the column.
- `ok` and the exit code only look at `matches`:
  - a countersignature with `valid: false` (garbage sig) still gives `ok: true`, and the CLI never prints `valid`;
  - a timestamp whose verdict is `failed: …` (forged token) still exits 0.
- `witness_to` (`witness.rs:241`) and `witness_compare` (`:508`) read the same column.

**Suggested fix**
- In `chain_verify`, recompute `hash(link)` and treat a mismatch with the column as a problem, or drop the column and always derive the hash.
- Make `valid == false` or a `failed` verdict set `ok = false`, and print both.

## 4. Important: pact witnesses stop after the first caller-signed entry
**Confidence:** confirmed (repro `repro_pact_witness_stalls_after_first_caller_entry`)

**Where:** `src/core/pacts.rs:218-250` (`push_to_peers_async`) and `:470-512`

**What is wrong**
- Witnesses get entries in two ways only:
  - the offerer's offer push;
  - the callee's pushes of its **own** entries.
- Caller entries (Call, Decide, Accept, …) go only to the callee, and witnesses never poll (`pact_poll` covers `side='caller'` only).
- After the first Call, every callee push arrives with a gap. `store_received` answers `Stale` and the push thread drops it.
- Repro result: caller=4 entries, callee=4, witness=2 (offer and agree). Witnesses defined in the terms can never "receive and sync the signed thread".
- The only witness test stops right after Agree, so it misses this.
- Latent hazard: if a witness ever did store a Call, `on_received_more` would call `start_call` on the witness core. `start_call` never checks `row.side`, and on a witness device whose grimoire holds the pinned ritual it would invoke it.

**Suggested fix**
- Have the callee forward every entry it stores to the witnesses, or let witnesses pull with `pact_sync`.
- Return early from all `on_received_more` reactions when `side == "witness"`.
- Extend the test past a full call.

## 5. Important: the thread rules (`check_next` / `verify_thread`) have no per-call state machine
**Confidence:** confirmed (repro `repro_verify_thread_accepts_illegal_call_lifecycle`)

**Where:** `src/pact.rs:324-369` and `:393-442`

**What is wrong**
- `check_next` only knows the pact-level phase (offer, agree, end) and which side may sign each kind.
- A thread with all of the following verifies with `ok` and no forks:
  - Accept for call 9, which was never called;
  - then two Delivers for it;
  - then a Reject of the same call;
  - then a Settle for call 42 naming a nonexistent petition.
- Call numbers are not checked for being sequential or unique. Both cores also rely on this function in `store_received`.
- So the "same signed record both sides hold" that an auditor checks can contain contradictory outcomes for one call. Live, a caller-signed Accept before any Deliver flips the callee's `pact_calls.state` (`pacts.rs:376-379`).

**Suggested fix:** fold a per-call lifecycle into `check_next`, so both live and offline paths enforce it:
- call n = previous max + 1;
- exactly one Deliver after the Call;
- Settles only for petitions listed in that Deliver's `held`;
- at most one Accept or Reject, only after Deliver and all Settles.

## 6. Important: pact holds that never settle
**Confidence:** confirmed for expiry (code trace); likely for the race

**Where**
- `src/core/pacts.rs:1465-1488` (`expire_due`)
- `src/core/petitions.rs:46-50`, `:123-155`

**What is wrong**
- `expire_due` only expires `needs_caller=1 AND caller_decision IS NULL`, and the TTL path excludes `pact IS NOT NULL`. Two cases therefore stay `pending` forever:
  - a callee-only hold under a pact (the ritual's own `hold`);
  - a both-sides hold the caller has already permitted.
- In those cases the call never settles, the caller's call stays `delivered`/`awaiting_decision`, and the caller's poller stays "busy" for good.
- Race: `petition_decide_as` reads `parts` before writing its own decision column, with no lock held across the two. If the callee owner's permit and the caller's Decide arrive together, each sees the other as undecided, and both go to `waiting`. The petition is then permitted by both sides but never performed, and it is also exempt from expiry.

**Suggested fix**
- Expire every pending pact petition at the call deadline, whichever side is silent.
- Make "record my decision and read the other's" a single transaction, or a conditional UPDATE followed by a re-read inside the same tx.

## 7. Important: a delivery's epitaph is not tied to the call or to the delivered result
**Confidence:** confirmed (code trace)

**Where:** `src/pact.rs:446-455` and `src/core/pacts.rs:534-542`

**What is wrong**
- The check covers only the callee's key and the pinned ritual hash; on the sync path it adds `body.run == data.run` and the presence of an inputs fingerprint.
- Nothing in the epitaph names the pact call. The body's `caller` is the local pact *name*.
- Nothing ties the delivered `result` or `outcome` to the epitaph's salted fingerprints. The caller never receives the salts.
- So a callee can attach a genuine epitaph from any other run of the pinned ritual, or reuse one epitaph across calls, alongside a fabricated result.
- The epitaph therefore adds little over the callee's own signature on the Deliver, which is already anchored in its chain.

**Suggested fix**
- Put the invocation key `pact:<id>:<call>` in the run's epitaph body.
- Include reveal salts for `inputs` and `result` in the delivery, and have the caller recompute the fingerprints and compare `outcome`.

## 8. Minor: the Merkle log is ambiguous and not signed by anyone
**Confidence:** confirmed (repro `repro_merkle_root_ambiguous_for_odd_counts`)

**Where:** `src/epitaph.rs:80-136`

**What is wrong**
- An odd node is paired with a copy of itself, the same issue as Bitcoin's CVE-2012-2459. As a result, `root([a,b,c]) == root([a,b,c,c])`, and a proof for a 4th leaf verifies against the 3-leaf root.
- Proofs do not tie the leaf to its index or the tree size.
- The root is not in marks, countersignatures or timestamps, so a proof against it proves nothing.
- The live `witness_head` never returns `merkle_root`, so the Merkle branch of `compare_witness_records` is dead for peers.
- `chain_head` loads every epitaph body, and rebuilds the whole tree, on each call. `witness_tsa` uses it too.
- The only test uses 4 leaves, which never hits the odd case.

**Suggested fix:** either implement the RFC 6962 tree properly (an odd node moves up a level unpaired, and the size is bound in) with a signed tree head, or remove `epitaph prove` until `chain: 2` is designed, which is what the epitaphs concept page says.

## 9. Minor: the petition epitaph fingerprints a re-serialisation, not the stored bytes
**Confidence:** likely

**Where:** `src/core/epitaphs.rs:129-136` and `:188-199`

**What is wrong**
- The payload is `json!({...}).to_string()`, built at write time from a `Value` and at check time from `result` parsed back out of its stored text.
- Today the two match because serde_json has no `preserve_order` or `arbitrary_precision` and floats round-trip.
- If either serde_json feature gets switched on by any dependency (features are unified across the build), every petition epitaph starts reporting "differs from its fingerprint". That breaks the documented rule that fingerprints cover bytes exactly as stored.

**Suggested fix:** fingerprint a length-prefixed concatenation of the raw stored column strings.

## 10. Minor: the witness records non-evidence as forks
**Confidence:** confirmed (code trace)

**Where:** `src/core/witness.rs:159-205`

**What is wrong:** `fork()` is called for every failure:
- a bad signature;
- a link that is not JSON;
- a gap.

A "fork" row may therefore hold links that prove nothing, which contradicts "a fork keeps the ward's own signed links, so it proves itself". `witness list` counts them all the same.

**Suggested fix:** record a fork only when every offered link verifies under the ward key and the links conflict with the held head; otherwise return `invalid`.

## 11. Minor: small state-handling mistakes in pacts
**Confidence:** confirmed (code trace)

- `pact_end` allows state `offered` (`pacts.rs:1918`), but `check_next` forbids End after an Offer (`pact.rs:363`). Withdrawing an offer therefore always fails with a conflict.
- In Checks mode, `maybe_accept` sets `pact_calls.state='accepted'` *before* `caller_append` (`pacts.rs:1789-1795`). An error other than exit 8 leaves the call accepted locally with no Accept entry.
- `pact_agree`'s final `UPDATE pacts SET state` is unconditional (`:341`), so it can overwrite `frozen`.

**Suggested fix:** for each, write the local state only after the entry is stored, and only through a conditional UPDATE (`WHERE state=…`).

---

## Cleanup

### Split `pacts.rs` (2,010 lines)
Its `impl Core` blocks already mark the seams. Proposed modules:
- `pacts/thread.rs`: `terms_of`, `thread_of`, `append_own`, `store_received`, plus the shared entry-semantics check from findings 2 and 5;
- `pacts/transport.rs`: `dispatch_counterparty`, `pact_send`, pushes;
- `pacts/agreement.rs`: offer, fetch, agree, show, revise, end;
- `pacts/outbox.rs`: `caller_append`, `flush`, `take_entries`, `confirm_own`, sync, poll, poller;
- `pacts/calls.rs`: call, start_call, limits, totals, deliver;
- `pacts/holds.rs`: decisions, settle, expiry;
- `pacts/acceptance.rs`;
- `pacts/export.rs`: history, export, verify.

### Duplicated logic
- Epitaph sealing is copied three times (`write_epitaph`, `write_pact_epitaph`, `write_petition_epitaph`: head query, `seal`, INSERT). Use one `append_epitaph(tx, core, run, body)`.
- Delivery checks are copied and have diverged:
  - `take_entries` checks the run id and the inputs fingerprint, but gates on `run`/`outcome` only;
  - `verify_thread` also gates on a non-null epitaph, but skips the run and inputs checks.
- `peer_link` (`witness.rs:375`) and `pact_send` (`pacts.rs:386`) build the same SignedLink, and both reload `core.key` from disk instead of using `self.key`.
- The per-module `parse` and `sql` helpers are copied in each file.

### Dead or misleading code
- `witness_compare` live mode sets `valid = !hash.is_empty()`, which verifies nothing.
- `WitnessRecord.merkle_root` from peers is always `None`.
- `chain_verify` holds the core's DB mutex across the whole chain recheck, so a long chain blocks every other request.

### Docs
- pacts.md "Limits" and the three-devices guide say "the callee never connects out", but `push_to_peers_async` connects out.
- epitaphs.md calls the Merkle log reserved, yet `epitaph prove` ships in cli.md.

### Tests that don't test what they claim, and missing adversarial tests
- `multiparty_pact_with_witness_and_callee_push` stops at Agree.
- The witness verify tests always rewrite the hash column too.
- The Merkle test uses a power-of-two tree.
- There are no tests for:
  - pushed deliveries;
  - reaction failure or crash between storing and reacting;
  - per-call lifecycle abuse;
  - concurrent double permit;
  - a callee-only hold that never settles.

## Overall impression
The cryptographic core is careful and minimal:
- domain-separated Ed25519 over raw bytes;
- salted, length-safe fingerprints;
- epitaphs written in the same transaction as the run's end;
- keys never taken from files.

The epitaph chain itself held up under every rewrite I tried, *except* where the verifier trusted a stored column instead of recomputing (finding 3). The weak part is the pact protocol layer:
- Storing an entry and reacting to it are separate steps, and errors leak between them (findings 1 and 2).
- Thread rules stop at pact-level phases, with no per-call state machine (finding 5).
- Pact witnesses don't work past Agree (finding 4).
- Holds can hang forever (finding 6).

Before expanding, I'd do four things:
1. Fix 1 through 6.
2. Pull the entry rules into one pure `check_next` with a per-call state machine, shared by the live and offline paths.
3. Re-run reactions from the thread at startup and on poll.
4. Split `pacts.rs` along the seams above.

The Merkle code should either be finished properly or removed until `chain: 2`.
