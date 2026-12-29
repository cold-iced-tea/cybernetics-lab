# Signed Org Tree Phase 1: Owner Pilot Guide

> **Historical note:** Unexecuted 2026-12-05 Summonr runbook kept for reference. Paths such as `docs/superpowers/plans/2026-12-05-fix-first.md` and `src/util.rs` are not in this repository and return HTTP 404 on `cold-iced-tea/summonr`'s public default branch (`master`).
>
> **Do not run until the fix-first plan (`docs/superpowers/plans/2026-12-05-fix-first.md`) has landed.**

This document is a runbook for enabling organization mode (Phase 1) on the owner's real Summonr core: `kash` as the top-level admin summoner, with `claude`, `codex`, and `gemini` chartered as familiars beneath `kash` using their existing public keys and allow-lists.

Nothing in this guide has been executed against the real core. Run these commands manually only after reviewing them and completing the backup step below.

## Resolve state and config directories

Summonr stores its database (`summonr.db`, plus `summonr.db-wal` and `summonr.db-shm`) in `state` and its keys/pins (`config.yaml`, `core.pub`, `root.pub`, `familiars/`) in `config` (`src/util.rs`):

```bash
# Respect SUMMONR_HOME if set; otherwise use XDG defaults (src/util.rs).
STATE_DIR="${SUMMONR_HOME:+$SUMMONR_HOME/state}"
STATE_DIR="${STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/summonr}"
CONFIG_DIR="${SUMMONR_HOME:+$SUMMONR_HOME/config}"
CONFIG_DIR="${CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/summonr}"
```

## Backup and rollback (do this first)

Stop the core first so SQLite checkpoints cleanly, then back up the **entire** state directory (including `summonr.db`, `summonr.db-wal`, and `summonr.db-shm`) and the config directory before running `org init`:

```bash
summonr core stop
BACKUP_DIR="$HOME/summonr-pre-org-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_DIR"
cp -a "$STATE_DIR" "$BACKUP_DIR/state"
cp -a "$CONFIG_DIR" "$BACKUP_DIR/config"
```

### Rollback

If anything goes wrong or you want to return to single-owner mode:

```bash
# Stop the core first (if org mode is already active, sign with kash.key)
SUMMONR_SIGNER="$CONFIG_DIR/kash.key" summonr core stop || summonr core stop

# Remove the current state directory (including any -wal/-shm files) and restore the whole backup
rm -rf "$STATE_DIR"
cp -a "$BACKUP_DIR/state" "$STATE_DIR"

# Remove the pinned root public key created by org init
rm -f "$CONFIG_DIR/root.pub"

# Unset SUMMONR_SIGNER in your shell and remove it from your shell profile
unset SUMMONR_SIGNER
summonr core status
```

## Pilot steps

### 1. Create the offline root key and `kash`'s device key

Put the root private key on removable media (or an offline encrypted volume) so it never lives on the core host. Put `kash.key` in `$CONFIG_DIR/kash.key` (`$HOME/.config/summonr/kash.key` by default, mode `0600`):

```bash
# Replace /mnt/offline with your removable media mount point
summonr key new /mnt/offline/summonr-root.key --json
# Note the printed `ed25519:...` public key as ROOT_PUB

summonr key new "$CONFIG_DIR/kash.key" --json
# Note the printed `ed25519:...` public key as KASH_PUB
```

### 2. Initialize organization mode (pending)

This pins `$CONFIG_DIR/root.pub` and leaves org mode `pending` (unsigned commands still work until `org activate`):

```bash
summonr org init --key "$ROOT_PUB" --json
```

### 3. Charter and admit `kash` (admin template)

```bash
summonr org charter summoner kash \
  --key "$KASH_PUB" \
  --parent root \
  --template admin \
  --custody device \
  --signing /mnt/offline/summonr-root.key \
  > /tmp/kash.charter.json

summonr org admit /tmp/kash.charter.json --json
rm -f /tmp/kash.charter.json
```

Once `kash` is admitted, unmount/remove the offline root key media; normal operations only use `$CONFIG_DIR/kash.key`.

### 4. Charter and admit existing familiars (`claude`, `codex`, `gemini`)

Inspect the existing familiars' public keys and current `allowed` ritual lists:

```bash
summonr familiar list --json
```

For each familiar (`claude`, `codex`, `gemini`), write a scope file matching its current `allowed` rituals (plus any reagent grants it needs), sign a charter from `kash` using the familiar's **existing** `ed25519:...` public key, and admit it:

```bash
# Example for codex (repeat for claude and gemini with their existing keys & ritual lists):
cat > /tmp/codex.scope.json <<'EOF'
{
  "rituals": ["repo-status"],
  "grants": [],
  "rpc": []
}
EOF

summonr org charter familiar codex \
  --key "$CODEX_EXISTING_PUB" \
  --parent kash \
  --scope /tmp/codex.scope.json \
  --custody hosted \
  --signing "$CONFIG_DIR/kash.key" \
  > /tmp/codex.charter.json

summonr org admit /tmp/codex.charter.json --json
rm -f /tmp/codex.scope.json /tmp/codex.charter.json
```

If any other active operators or familiars exist in `summonr operator list --json` / `summonr familiar list --json`, charter or revoke them before activating.

### 5. Activate organization mode

`org activate` verifies that every active operator and familiar has a charter and that at least one unexpired summoner's full chain allows `rpc "*"` (admin), then switches org mode to `active`:

```bash
summonr org activate --json
```

### 6. Enable `SUMMONR_SIGNER` in your shell profile

From this point on, unsigned requests on the local socket are refused (except `ping`, `identity`, `chain_verify`, `audit_verify`). Add this to your shell profile (`$HOME/.bashrc`, `$HOME/.zshrc`, etc.):

```bash
export SUMMONR_SIGNER="$HOME/.config/summonr/kash.key"
```

Verify the active tree and signed access:

```bash
export SUMMONR_SIGNER="$CONFIG_DIR/kash.key"
summonr org tree
summonr org show kash
```
