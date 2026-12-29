# A familiar identity for every agent (Task A1: owner action)

> **Historical note:** This is an archived 2026-12-04 Summonr setup checklist kept from before this repository became the Cybernetics Lab. Paths such as `rituals/repo/` refer to the `summonr` repository, not this repository.

Prepared by launch-review (Claude) on 2026-12-04. **Only the owner runs these.** They create keys and change
what agents may call on your real core.

## Current state (read-only checks)

| Agent | Summonr connection today |
| --- | --- |
| Claude (`launch-review`) | `summonr mcp --name claude` on the real core; familiar `claude` is allowed the six `rituals/repo/` rituals |
| Codex (`w6:p1`) | `summonr mcp` **anonymous**, with `SUMMONR_HOME=$HOME/Work/summonr/demo/home` (the demo home, not the real core) |
| Gemini / agy (`preview-ux`) | no MCP servers configured |
| pi (`local-worker`) | retired 2026-12-04; its model now serves Summonr assays directly |

## Commands

```bash
# 1. Familiars on the real core. Each starts allowed only the read-only repo-status.
summonr familiar new codex
summonr familiar new gemini
summonr familiar allow codex repo-status
summonr familiar allow gemini repo-status

# 2. Codex: replace the anonymous demo-home connection with its own identity on the real core.
codex mcp remove summonr
codex mcp add summonr -- /home/<user>/.cargo/bin/summonr mcp --name codex

# 3. Gemini (Antigravity CLI): flags go before the name; -- before args that begin with '-'.
agy mcp add summonr /home/<user>/.cargo/bin/summonr mcp --name gemini
```

If you would rather keep Codex on the demo home, skip step 2's `remove` and add `--name codex` there
instead; familiars are per home, so run step 1 with `--home $HOME/Work/summonr/demo/home` as well.

## Verify

```bash
summonr familiar list --json      # codex and gemini present, revoked null
```

Then, in each agent: call `list_rituals`. It should list only `repo-status`. The agents pick up the new MCP
configuration after a restart.

## Why

- Runs, held actions and proposals are then attributed (`familiar:codex`, `familiar:gemini`), so Summonr keeps
  the per-agent record that herd's board keeps by hand today.
- An agent sees only rituals you allowed. Others answer "not found".
- A familiar cannot grant, inscribe, approve, or manage other familiars. Those stay with you.

Later, after B1 is verified: `summonr familiar allow codex herd-verify` (and gemini), once `herd-verify` is
inscribed and granted on the real core with your own `commands:` entries.
