# Area 4 review: MCP server, identity, signed envelopes, keys, listen/link/tls/rpc

Repo: /home/ozymandias/Work/summonr @ f7779ab (read-only; repo `git status` clean afterwards).
Repros: /tmp/claude-1000/-home-ozymandias/7ef75e18-02a0-4ad6-98fe-0e42ebf09cab/scratchpad/review/area4/ (isolated `SUMMONR_HOME=.../area4/home1`, core stopped at the end; servers only on 127.0.0.1).
`cargo test --offline` (area filters) passes; `cargo clippy --offline` shows nothing in these files.

What holds up well: the envelope checks the signature over the exact bytes before parsing, uses domain separation, `verify_strict`, `deny_unknown_fields`, audience binding, and a ±120 s window with nonces stored on disk that fail closed. Reply verification pins the key and binds the nonce. Key files are `create_new` + 0600, and loads refuse group- or world-readable files. JWT checking rejects `alg:none`, and HS256 cannot be confused with the EdDSA key. The failures below are mostly in the **edges around** the envelope: which methods a familiar can reach, and what the core signs for requests it could not verify.

---

## 1. Familiars bypass `user_only`, the ritual allowlist and the version pin through `drill_ritual` / `compile_ritual`
**Severity: important · Confidence: confirmed (end-to-end repro)**

- `src/core/signed.rs:10` lets familiars call `compile` and `drill_inline`. `signed.rs:185` passes `compile` through with no check. `signed.rs:190-196` checks only `params.ritual` against the allowlist and then calls `dispatch` with the familiar's params unchanged.
- `src/core/drills.rs:84-90` builds each case's `Spec` with `..Default::default()`, so `caller == ""`, which means the owner. `resolve()` (`src/core.rs:741`) therefore skips the `user_only` check.
- `drills.rs:77-79` → `pin_touchstone` loads **any** ritual named as `touchstone`, and `run_touchstone` executes it, with no allowlist check.
- `drill_inline` honours a caller-supplied `version` (`drills.rs:27`), although familiars "cannot choose … ritual version".
- `compile` → `ritual::prepare` → `pin_steps` (`src/ritual.rs:1655`) resolves `ritual:` steps against the whole grimoire and returns their effects, hash and return types.

Evidence (`summonr mcp --name claude`, where claude is allowed only `guarded` and `total-receipt`):
- `run_ritual guarded {scope: private}` → `not_authorized: only the user can change scope` (the control case).
- `drill_ritual guarded` with case `inputs: {scope: private}` → `result: {"scope": "private"}`, passed. The run record has `familiar: null` (attributed to the owner).
- `drill_ritual guarded` with `touchstone: hidden-pure` (not allowed) → the case reasons contain `expected "owner-secret-42"`, which is the hidden ritual's output.
- `describe_ritual hidden-pure` → `not_found`. But `compile_ritual` with a step `ritual: hidden-pure` → `valid: true` plus its effects (`x > hidden-pure v1 / s … data.sum_integers`). A nonexistent name gives a different error, so the grimoire can be enumerated.

Impact: drill reads are `Live` (only writes are simulated, `src/io.rs:116-128`). A familiar can therefore run allowed rituals' reads with owner-only settings changed. It can also run owner-only pure rituals, including any embedded `bindings` content, and enumerate the grimoire. All of this happens under the owner's name in the history. The documented rules "Others answer not found" and "cannot change user_only inputs" do not hold.

Fix: in `dispatch_as`, give `drill_inline` the familiar's caller, run cases with `is_agent` semantics, refuse `version`, and require any `touchstone` to be in `allowed`. For `compile` from a familiar, resolve `ritual:` steps only against `allowed`, with the same not-found text either way.

## 2. The core signs a refusal for any unverified nonce, so a MITM can swap a real reply for an authentic "not authenticated"
**Severity: important · Confidence: confirmed (end-to-end repro)**

`src/core/signed.rs:89-91` seals the refusal with `envelope::claimed_nonce(frame)` (`src/envelope.rs:137-144`), a nonce read **without verification**. The client's `open_reply` (`envelope.rs:199-216`) accepts any core-signed reply whose `in_reply_to` matches its nonce. So anyone on the path can get a validly signed error bound to a victim's nonce. The simplest way is to replay the victim's own frame, which the core refuses as `Replayed` and then signs the refusal.

Repro (`mitm.py`: forward the frame, then send it again and return the second reply; client `summonr mcp --name claude --via mitm`): `run_ritual total-receipt` returns `{"error":"not_authenticated","retryable":false}`, but the core history shows the run `s-3b00…` **returned**, `familiar:claude`. The core log shows `nonce already used (replay)`.

Impact: identity.md promises protection against "a request or reply being changed in transit". Here a signed reply says a request was refused although it ran. Callers (agents told not to retry `retryable:false`, and pact/witness links built on `SignedLink`) get authenticated false state. Retrying without an idempotency key runs the request twice.

Fix: do not bind refusals to an unverified nonce. Either return the refusal unsigned (or as a distinct `purpose`) so the client treats it as a transport failure, or bind it to `sha256(frame bytes)` and have the client check that.

## 3. Named cassettes are shared by the owner, the anonymous agent and every familiar
**Severity: important · Confidence: confirmed (cross-familiar overwrite and replay), likely (data leak)**

`signed.rs:24-26` allows `simulate`, `cassette_record` and `cassette_replay` for familiars. `src/core.rs:1575-1590` maps a name to `<state>/cassettes/<name>.json` with no owner namespace, and `Recording::new` (`src/io.rs:259-265`) overwrites any existing cassette.

Repro: familiar `claude` ran `record_ritual … cassette: claude-private`. Familiar `other` replayed it successfully, then recorded over it (`amounts_minor: [9]`). `claude`'s next replay returned `total_minor: 9`, which is `other`'s data.

Impact: a cassette holds recorded model replies and read results. A second familiar allowed the same ritual can replay another familiar's (or the owner's) recording and receive that data. It can also silently replace cassettes that the owner's drills and replays depend on. This also contradicts identity.md ("cannot … record, replay or simulate"; "keeps agents out of each other's work").

Fix: namespace cassettes by caller (`cassettes/<caller>/<name>.json`, with the owner's directory separate), refuse overwriting a cassette owned by another caller, or drop these fields from `SIGNED_RUN_FIELDS` to match the docs.

## 4. `mcp http` can be held down by unauthenticated clients (slowloris); `listen` is cheap to starve
**Severity: important · Confidence: confirmed (repro)**

`src/mcp.rs:1012-1013` sets only a 30 s per-read timeout, with no total request deadline, and `mcp.rs:1015` keeps connections alive in a loop. With the 32-connection cap (`mcp.rs:1250`), excess connections are dropped. The headers are parsed, and the body allocated and read (up to 8 MiB), **before** the path token or JWT is checked.

Repro (`slow.py`): 32 sockets that send one byte every 10 s, with no token. Legitimate requests get `Connection reset by peer` immediately and still do 41 s later. Anyone who can reach the port can deny service indefinitely.

`listen.rs` does have a 10 s whole-request deadline, but the same 32-slot cap means 32 connections renewed every 10 s starve it too.

Fix: share one HTTP front end for both servers, with a whole-request deadline (as in `listen.rs`), an idle keep-alive timeout, an auth/path check before reading the body, and per-IP connection limits rather than a single global cap.

## 5. `mcp http` refuses every request whose `Host` is a DNS name, so TLS and OAuth deployments by hostname cannot work
**Severity: important (functional/conformance) · Confidence: confirmed**

`src/mcp.rs:1062-1069` accepts `Host` only if it equals the accepted socket's literal `ip:port` (or `localhost:port` / `127.0.0.1:port` on loopback). Repro: `Host: lab.local:47311` → 400, and `Host: localhost` (no port) → 400. A remote client using a hostname, which TLS needs for a certificate that matches, and which the OAuth `resource`/`aud` URL normally contains, always gets `400 {}` with no explanation.

Fix: make the allowed hosts configurable (default: the bind address plus `localhost`), accept default-port forms, and return a body that names the problem.

## 6. Projected `ritual_<name>` tools advertise an `outputSchema` their results never match
**Severity: important (breaks schema-validating MCP clients) · Confidence: confirmed (spec violation), likely (client failure)**

`src/mcp.rs:232-247` sets the tool's `outputSchema` to the ritual's `output_schema`. But `call_tool` returns `compact()` (`mcp.rs:281`) as `structuredContent` (`mcp.rs:690-697`): `{run_id, state, result: {...}, effects, ...}`.

Evidence: `ritual_total-receipt` advertises `{required:[total_minor], additionalProperties:false}` and returns structured content with no top-level `total_minor` and many extra keys. Error results are also sent with the same `outputSchema`.

MCP 2025-06-18 says servers MUST return `structuredContent` that conforms to `outputSchema`. Clients that validate it, such as the TypeScript SDK's `callTool`, will reject every successful projected call.

Fix: either advertise a schema for the compact envelope, with the ritual schema nested under `properties.result`, or omit `outputSchema` on projected tools.

## 7. Key-file encryption and HMAC are hand-rolled, with a weak KDF, despite "nothing here is homemade"
**Severity: minor · Confidence: confirmed (code)**

`src/keys.rs:189-294` implements its own KDF (10 000 iterations of SHA-256), a SHA-256-counter keystream and its own HMAC. `src/mcp.rs:856-879` has a second, different HMAC. The module header (`keys.rs:2`) says "nothing here is homemade". Ten thousand plain SHA-256 iterations is cheap to brute-force on a GPU once a key file is copied. Separately, identity.md still lists encrypted key files (along with TLS and the offline root key) under "Not yet".

Fix: use the `pkcs8` crate's encrypted PKCS#8 (PBES2 with scrypt or AES-GCM; ed25519-dalek already depends on `pkcs8`) or argon2 plus an AEAD, and use the `hmac` crate in both places.

## 8. `familiar_register_grant` checks the grant against a root key taken from the request itself
**Severity: minor (owner-only method; misleading) · Confidence: confirmed (code)**

`src/core/familiars.rs:156-167`: when `config/root.pub` is absent, `(None, Some(supplied))` verifies the grant against `root_key` from the same call. The signature then proves nothing. It is self-certified by whoever submits it, so a "root-signed grant" is no stronger than `familiar add`. The grant's `issued_at_ms` is also never checked against the current time (no not-before check).

Fix: require a pinned `root.pub` (refuse otherwise), and reject `issued_at_ms > now + skew`.

## 9. Smaller HTTP, JWT and protocol nits
**Severity: minor · Confidence: confirmed (code) unless noted**

- `mcp.rs:1050` does not trim header names (`listen.rs` does). `Content-Length : N` is ignored as length 0, and in the keep-alive loop the body is then parsed as the next request. RFC 9112 requires a 400 here.
- `mcp.rs:1142`: `resource_metadata="/.well-known/oauth-protected-resource"` is relative. RFC 9728 requires an absolute URL, and SDKs then fall back to guessing. `crit` and `kid` headers are ignored.
- `mcp.rs:1100-1102`: the secret-path token is compared with `==`; `ct_eq` exists in the same file. The `mcp_token` file is read without the permission check that key files get (`mcp.rs:808`).
- `link.rs:68-72`: `ureq` uses its default web-PKI roots, so a peer with `https://` and the self-signed certificate that `listen` setups typically use cannot be reached. There is no way to pin a CA or certificate.
- `envelope.rs:175`: `now_ms - p.ts` overflows for extreme `ts` (a panic in debug builds), though only after a valid signature. Use `abs_diff`.
- `mcp.rs:113` says get_record is "for runs you own". The anonymous stdio/HTTP agent has no ownership filtering for `get`/`events`/`cancel`, and `list_fences` returns up to 200 fences with summon IDs across all callers. So a remote `mcp http` client can read or stop owner and familiar runs it discovers (likely; by design for the local anonymous agent, but not stated for the remote HTTP one).

## 10. Cleanup
**Severity: cleanup · Confidence: confirmed**

- `listen.rs` and `mcp.rs` each hand-roll an HTTP/1.1 parser with different rules: header trimming, deadline versus per-read timeout, one request versus keep-alive, 1 MiB versus 8 MiB, a Host check in one only, and the connection cap duplicated. One shared, tested module would fix #4, #5 and #9 at once.
- Dead code kept for tests only: `listen::serve` and `serve_with` (`#[allow(dead_code)]`, `listen.rs:68-77`), and `last_refusal` behind `cfg_attr(not(test), allow(dead_code))`.
- `signed.rs:46-62` uses three `RefCell`s plus post-filters to recover which table matched. Returning an enum from a single lookup would be clearer and would remove the "unreachable" branch (`signed.rs:76-81`).
- `familiar`-side `fence_list` and `petitions` filter **after** the core's 200-row limit (`core.rs:1236`), so a familiar can miss its own items on a busy core.
- Tests: the JWT test (`mcp.rs:1741`) has no case for wrong `iss`, a tampered signature with a valid alg, or `nbf`, and it sets a process environment variable from a multithreaded test. No test covers what familiars can do through `drill_inline`, `compile` or cassettes, which is why #1 and #3 went unnoticed.
- Doc drift in identity.md: it says TLS, the root key and encrypted keys are "not yet" built, and that familiars "cannot … record, replay or simulate". The code contradicts both.

---

## Overall impression

The cryptographic core is careful and conventional: Ed25519 via dalek with strict verification, domain separation, signing before parsing, audience and nonce binding, and fail-closed nonce storage. I found no way to forge or replay a request. The weaknesses are at the authorization edges, where methods added later (`compile`, `drill_inline`, named cassettes) were added to the familiar allowlist without the same rules as `invoke`. Drill runs execute as the owner, which undoes per-familiar separation and `user_only` (#1, #3). There is also one protocol slip: the core signs refusals for unverified nonces (#2). The two HTTP servers are separate hand-written parsers with different, incomplete hardening (#4, #5, #9). Before expanding, I would: route every familiar-reachable method through the same `caller`/`is_agent` path as `invoke` and add tests for it, stop signing refusals bound to unverified nonces, and merge the two HTTP front ends into one module with deadlines.
