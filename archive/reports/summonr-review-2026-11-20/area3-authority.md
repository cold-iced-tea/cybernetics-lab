# Area 3: authority and reagents (review of f7779ab)

Scope covered: src/reagent.rs, src/io.rs (Simulate/Replay, since it decides what counts as a write), the hold/fence branch of src/exec.rs::operation, src/core/petitions.rs, and every reagent under src/reagents/.
Repros were run against `target/debug/summonr` in throwaway SUMMONR_HOMEs under `scratchpad/review/area3/{mcp,hold,digest,cmd}`. Every core was stopped afterwards. `cargo clippy --offline --all-targets` reports nothing in this area.

---

## 1. CRITICAL (confirmed): simulate, drill, assay and experiment runs perform MCP-backed writes for real, and can file real petitions

- **Where:** src/io.rs:230-241 (`is_write` / `effect` use only `reagent::tool`, which knows built-in reagents and nothing else). Compare src/exec.rs:563 (`tool_meta(Some(cfg), ..)`, which does know MCP reagents and returns `"write"`).
- **What is wrong:** `Simulate::simulates(op)` and `Simulate::call` decide whether a call is a write from the built-in tool table only. An owner-configured `mcp_reagents.X.tools.Y` tool (default effect `write`) is "unknown", so `Simulate` passes it to the inner `Live` Io. The executor knows it is a write. It takes the `is_write && !simulates` branch (exec.rs:683-684), acquires a fence and performs the call live. The record says `"state":"applied"`.
  The hold path has the same gap: `would_hold = hold && self.io.simulates(op)` is false, so a simulated run files a real pending petition.
- **Repro** (`area3/mcp`): config has `mcp_reagents.ext.tools.send: {effect: write}`, ritual step `ext.send`, run with `summonr run mcp-write --simulate --wait`. The server's effect log shows `EXECUTED {"arguments": {...}, "name": "send"}`. The run's effects show `state: applied` plus a fence row.
- **Blast radius:** every `Simulate::new(..)` site uses this check: `--simulate` runs, `drill` (drills.rs:107, 202: "writes are simulated"), assays (assays.rs:92), experiments (experiments.rs:69), and the MCP-exposed `simulate_ritual` / `drill_ritual` tools that agents are told are safe dry runs. Under replay, `Simulate(Replay)` also fences and records a recorded MCP write as "applied".
- **Tests enshrine it:** io.rs:866 asserts `!sim.simulates("nosuch.tool")`. No test runs an MCP write under `Simulate`.
- **Fix:** make one config-aware effect classifier (e.g. `reagent::tool_meta(cfg, ..)`) the single source of truth. Have `Simulate` treat anything that is not known to be `read`/`pure` as a write (fail closed). Pass the config into `Simulate`, or let the executor decide `simulates` from the effect it already computed.

## 2. CRITICAL (confirmed): grant scopes on MCP-backed reagents are accepted and then ignored

- **Where:** src/reagent.rs:862-885 (`authorize_mcp` matches only `g.reagent == reagent && g.action == tool`); src/reagent.rs:1208-1227 (`validate_grant_scope` returns `Ok` for any reagent other than file/http); src/core.rs:1874 (`grant_atoms` stores whatever `on`/`into` the owner typed).
- **What is wrong:** `summonr allow r --from ext --select send --on account=sandbox` stores a scoped-looking grant, and `describe`/`preview` show it as `ext.send on account=sandbox`. At call time the scope is never compared with the arguments, so the grant permits every argument value.
- **Repro** (`area3/mcp`): ritual requires `{reagent: ext, action: send, on: {account: sandbox}}` and the owner grants exactly that. The step calls `ext.send` with `account: "production"`. The call succeeds and the server receives `"account": "production"`.
- **Fix:** refuse `on`/`into` for MCP reagents at grant time (and in `requires`) until there is a declared mapping from scope keys to argument fields. Alternatively, add a per-tool `scope:` map in `McpToolConfig` and enforce `need(reagent, tool, &[(key, args[field])])` through `require`, as the built-ins do.

## 3. IMPORTANT (confirmed): a held write runs its "target digest" probe before any authorization, and files a petition for an ungranted target

- **Where:** src/exec.rs:611-630 (hold branch calls `target_digest_with_config` then `propose`). `reagent::authorize` is only reached in the non-held branch (exec.rs:684-685).
- **What is wrong:** for a held step the core does live I/O on the target chosen by the ritual or model before checking grants:
  - `http.*`: an unauthenticated GET to any URL the egress policy allows (http_reagent.rs:373-407), with no origin grant.
  - `cmd.write`: runs the configured `digest_command` (cmd_reagent.rs:228-275) without a `cmd` grant for it.
  - `file.*`: opens and hashes any file up to 1 MiB under any absolute root (file_reagent.rs:193-207), with no root grant. The hash is stored in the petition, so a caller can confirm a guess about a file's contents.

  It then files a pending petition the owner may approve. Approval is finally refused by `perform`, but the probe runs again twice (petitions.rs:191-199, 216 and again inside the reagent).
- **Repro** (`area3/hold`): grant `http.post on origin=http://127.0.0.1:18430`, held step `http.post url=http://127.0.0.1:18431/admin/delete-everything`. The server on :18431 logged `GET /admin/delete-everything` at hold time and two more on `petition permit`. The petition was listed as pending, and the permit result was `not authorized: no grant covers http.post on origin=http://127.0.0.1:18431`.
- **Fix:** call `reagent::authorize(..)` (same `Authority`, built before the hold branch) before computing the digest or filing the petition. Refuse at that point exactly as the live path does. The simulated hold already does this via `Simulate::call`.

## 4. IMPORTANT (confirmed): when the digest cannot be computed, the petition is filed unbound and approval writes whatever is there now

- **Where:** src/exec.rs:622-628 (`target_digest_with_config(..).unwrap_or(None)`); petitions.rs:222-225 (a `None` digest goes ahead with only a warning).
- **What is wrong:** any error from the digest probe becomes "no digest". The petition is then not bound to what the owner reviewed, so stale-target protection is lost silently in common cases:
  - `file.*` on a file over 1 MiB (`read_bounded_bytes` returns Exhausted).
  - `http.post/patch` on endpoints that answer GET with 405/401/500 (most POST endpoints; only 404 maps to `"missing"`).
  - A `digest_command` that fails or times out.
- **Repro** (`area3/digest`): 1.1 MB `big.txt`, held `file.write_text`. The petition shows `digest = None`. I overwrote the file with new content, then `petition permit` reported `applied` and replaced the new content.
- **Fix:** when the operation has a digest scheme (`target_digest` would not return `Ok(None)` by design), a digest error must refuse the hold, or file the petition as not approvable. Hash files incrementally (no 1 MiB cap) instead of failing.

## 5. IMPORTANT (confirmed): digest commands and approved writes run without any time limit, outside the run's own limit

- **Where:** src/exec.rs:622 → cmd_reagent.rs:228 called with `deadline: None` (reagent.rs:743); petitions.rs:234-236 (`Authority { deadline: None, .. }` for every approved write). The cmd reagent uses `run_bounded`, not `run_bounded_kept` (cmd_reagent.rs:261, 369), and gh does too (gh_reagent.rs:19).
- **What is wrong:** at hold time a `digest_command` ignores the ritual's `essence.time`. At approval, `cmd.write`, `git.push`/`fetch` and `gh pr_create` run with no deadline inside the `petition_decide` RPC handler. A hung program blocks that call forever and leaves the petition in `executing` (petitions.rs:174). cmd output is also kept in full before `bounded_text` truncates it, so a noisy command with no deadline grows without limit.
- **Repro** (`area3/cmd`): `essence: {time: 1s}`, held `cmd.write` whose digest_command is `sleep 6`. The run took 6.0 s, ended `exhausted: time limit reached`, and still left a pending petition (it was filed after the limit had passed).
- **Fix:** pass the run deadline into `target_digest_with_config`, and give the approval path an explicit default deadline (configurable). Use `run_bounded_kept` for cmd and gh. Check `check_live()` before `propose` so an exhausted run files nothing.

## 6. IMPORTANT (likely, code trace): `block_private_ips` can be bypassed by DNS rebinding, and is skipped when the name does not resolve

- **Where:** src/http_reagent.rs:139-150.
- **What is wrong:** `check_egress` resolves the hostname itself and checks those addresses. ureq then resolves again when it connects (http_reagent.rs:263-311), so a short-TTL name can answer public first and 127.0.0.1/169.254.169.254 second. If `to_socket_addrs` fails, the check is skipped (`if let Ok(addrs)`) and the request still goes out.
- **Fix:** resolve once, check every address, then connect to exactly those addresses (a ureq `Resolver` that returns the vetted list, with the Host/SNI unchanged). Treat a resolution failure as a denial when `block_private_ips` is on.

## 7. MINOR (confirmed): ritual-supplied `headers` can override `Host` (and the configured auth header)

- **Where:** src/http_reagent.rs:236-242, 293-299.
- **Evidence:** a granted `http.post` to `http://127.0.0.1:18431/x` with `headers: {Host: internal.admin}` reached the server as `Host: internal.admin`. CRLF in values is rejected by ureq ("Bad Header"), so there is no header injection.
- **Impact:** an origin grant scopes the TCP target, but the ritual or model can pick any virtual host on that IP. Headers are applied after `auth`, so they can also replace the pinned credential header.
- **Fix:** refuse `Host`, `Authorization` (or the configured `http_auth.header`), `Cookie`, `Proxy-*`, `Content-Length` and `Transfer-Encoding` in `headers`, or allow only a list of header names.

## 8. MINOR (likely): the private-IP list misses several non-public ranges

- **Where:** src/http_reagent.rs:80-103.
- **Missing:** IPv4 0.0.0.0/8 (only 0.0.0.0 is covered), 192.0.0.0/24, 198.18.0.0/15 and 240.0.0.0/4. IPv6 NAT64 `64:ff9b::/96` with an embedded private IPv4, 6to4 `2002::/16`, IPv4-compatible `::a.b.c.d`, and site-local `fec0::/10`.
- **Fix:** add these ranges and apply the IPv4 check to the IPv4 address embedded in NAT64 and 6to4 addresses. `deny_hosts` also compares strings, so `bad.example.com.` (trailing dot) is not matched; strip a trailing dot before comparing.

## 9. MINOR (code trace): child processes inherit the core's whole environment, including http_auth tokens and provider API keys

- **Where:** git_reagent.rs:73-90 (`command`), used by cmd, trial, git and gh; mcp_reagent.rs:97-107.
- **What is wrong:** http_auth tokens and provider keys live in the core's environment variables by design (`token_env`, `api_key_env`). `trial.run` executes repository test code, which a ritual can have written through `file.write_text` or `git.commit`. That code receives every secret. Separately, `GH_REPO`/`GH_HOST` and `GIT_CONFIG_PARAMETERS`/`GIT_CONFIG_COUNT`/`GIT_CONFIG_GLOBAL` are not removed, so an inherited value can point `gh pr create` at a repository outside `repos:` or inject git config.
- **Fix:** start children from a cleared environment plus an allowlist (PATH, HOME, LANG, plus per-command `env:` in config). At minimum, remove every `token_env`/`api_key_env` named in config and the GH_*/GIT_CONFIG* variables.

## 10. MINOR (code trace): file writes check and then use; write_text truncates in place

- **Where:** file_reagent.rs:209-242, 369-381.
- **What is wrong:**
  - `verify_expected_digest` re-walks the path and hashes it, then a second walk opens with `O_TRUNC`, so the resource can change between the two.
  - `open_write_leaf` checks the leaf type with `fstatat` and then opens without `O_NONBLOCK`. A FIFO swapped in between makes `open(O_WRONLY)` block forever (no deadline).
  - Hard links are followed, so a file in the root can be a link to a file outside it.
  - `write_text` is not atomic, so a crash leaves a truncated file.
  - The same check-then-act gap exists for mail moves: `refuse_overwrite` then `rename`, which overwrites (reagent.rs:1183-1185).
- **Fix:** write to a temporary file in the same directory fd, hash it, then compare the digest against the open target fd and `renameat`. Open with `O_NONBLOCK` and `fstat` the fd you opened. Refuse `st_nlink > 1`. Use `renameat2(RENAME_NOREPLACE)` for mail.

## 11. MINOR (code trace): the MCP child is killed alone, not with its process group

- **Where:** mcp_reagent.rs:15-22, 97-110.
- **What is wrong:** `ChildGuard` kills only the direct child. Wrapper launchers (`npx`, `uvx`, `sh -c`) leave the real server orphaned whenever it does not exit on stdin EOF, for example after a timeout. The reader thread that holds the pipe is leaked with it.
- **Fix:** spawn with `process_group(0)` and `kill(-pgid, SIGKILL)` on drop, as `run_bounded_inner` already does.

## 12. CLEANUP

- **Two effect classifiers.** `io::effect` (built-ins only) and `reagent::tool_meta` (built-ins plus MCP) can disagree; that disagreement is the root cause of finding 1. Keep one.
- **Duplicated scope checks.** `Files::authorize` and `Http::authorize` call `require(..)` and then re-check that the root/origin matches exactly (file_reagent.rs:303-311, http_reagent.rs:204-214). The second check supersedes the first. Do one exact-scope check, or make `validate_grant_scope` plus a one-time migration of old broad grants the only guard.
- **Inconsistent scope policy.** Unscoped grants are forbidden for file and http, allowed for cmd, git, gh and trial (a bare `cmd.write` grant covers every configured write command), and accepted-but-ignored for MCP. Write the policy down per reagent in `validate_grant_scope`, and reject unknown scope keys so a typo does not produce a silently useless grant.
- **Digest checked three times.** At approval the digest is checked in petitions.rs:216, again in the reagent, and once more on failure (petitions.rs:260). For HTTP that means three live GETs. One check in the reagent, plus a Stale mapping of its specific `Fail`, is enough.
- **Test-only function in the library.** `reagent::target_digest` is used only by tests and carries `#[cfg_attr(not(test), allow(dead_code))]` (reagent.rs:720-727). Move it into the test module.
- **Timing-based test.** `authorize_refuses_without_io` asserts elapsed time under 100 ms (reagent.rs:1319). That is flaky and does not show "no I/O". Use an unreachable listener that records connections instead.
- **Missing negative tests:**
  - MCP write under Simulate.
  - MCP scoped grant with a mismatched argument.
  - Held write on an ungranted target (should be refused before the probe or petition).
  - Digest failure (should not file an unbound petition).
  - A run-deadline test for `digest_command`.

---

## Overall impression

The built-in reagents are carefully done:
- The file reagent walks every path component from `/` with `O_NOFOLLOW`.
- The cmd and gh reagents never use a shell and guard leading dashes.
- git names go through a conservative ref validator.
- `authorize` mirrors `call` exactly.
- Mail selection and digests behave as documented.

I found no path-traversal or symlink escape and no argument injection. The serious problems are at the seams between components, not inside a reagent:
- The simulation layer classifies effects with a different table from the executor.
- MCP reagents were bolted on without the scope model the built-ins follow.
- The hold path skips `authorize` and treats a failed digest as "no digest".

Each of these breaks a promise the README makes (simulated writes are not performed; grants are scoped; an approval applies only to what was reviewed). Each is small to fix once there is a single config-aware effect classifier, scopes for MCP tools are refused or enforced, and the hold path authorizes first and fails closed. I would fix 1-5 before expanding the reagent set.
