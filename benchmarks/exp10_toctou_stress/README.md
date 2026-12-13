# exp10_toctou_stress — Zero-GPU TOCTOU & Non-Monotonic Evidence Adversarial Stress Test

- **Cost:** `0.00 CU` (pure local Rust binaries + Python orchestrator, no LLM/GPU calls)
- **Target Binaries:**
  - `<HOME>/Work/summonr/target/release/summonr`
  - `<HOME>/Work/leyline/target/release/leyline`
  - `<HOME>/Work/scry/target/release/scry`
- **Reference Spec:** `<HOME>/Work/summonr/docs/whitepaper-summonr-architecture.md` §8.2.4 (6 Acceptance Criteria)
- **Results Destination:** `../results/exp10_toctou.json`

## Adversarial Scenarios

1. **S1 — Pinned Read-Evidence Mutation (`summonr`):** Mutate `policy.toml` between `Outcome::Held` (exit `6`) and `summonr petition permit` -> verify fail-closed stale exit `5` and untouched write target (plus negative control with unchanged evidence -> exit `0`).
2. **S2 — Out-of-Order Approval of Overlapping Held Petitions (`summonr`):**
   - `S2a`: Two held rituals targeting the same output file; permitting B first self-invalidates A (exit `5`).
   - `S2b`: Ritual A reads `policy.toml` and writes `out_a.txt`; Ritual B writes `policy.toml`; permitting B first self-invalidates A via pinned read-evidence drift (exit `5`).
3. **S3 — Silent Edit + Restore ABA Boundary (`summonr`):** Unlink, overwrite, and restore exact original bytes (new inode) of `policy.toml` between `Outcome::Held` and `permit` -> empirically reproduces the honest **digest-blindness (ABA) boundary** (§8.1: exit `0`).
4. **S4 — Leyline Two-Tier Sigil & Keystroke Quarantine (`leyline` on Rust + Python):**
   - `S4a`: Cosmetic mutations (docstrings/comments, whitespace, local variable renames) -> early cutoff (`TRUE`, exit `0`).
   - `S4b`: Mid-keystroke syntax error -> `DIRTY_SUSPENDED` Keystroke Quarantine (exit `5`, `@quarantined` read); fixing syntax recovers `TRUE` (exit `0`).
   - `S4c`: `--finalize` while quarantined -> terminal `UNKNOWN` (exit `5`); subsequent syntax repair does not resurrect.
   - `S4d`: Semantic body mutation -> `impl` tier snaps to terminal `UNKNOWN` (exit `5`) while `interface` tier retains `TRUE` (early cutoff); reverting body does not resurrect `impl`. Semantic signature mutation snaps `interface` tier to `UNKNOWN` (exit `5`).
5. **S5 — Scry Non-Resurrecting Blocker Withdrawal vs. Unlatched Withdrawal (`scry`):**
   - `S5a`: `scry crystallize` + `scry verify --exhaustive` + `scry query resurrection-hazards` comparing unlatched (`non_resurrecting: false`) vs. latched (`non_resurrecting: true`) opposing blocker.
   - `S5b`: `scry diff` detecting latch removal (`new_hazards`) and blocker withdrawal (`deny/epistemic_gap -> permit` world transitions & `permit_implicants.added`).
   - `S5c`: `scry query counterfactual` confirming unlatched blocker withdrawal resurrects the blocked verdict while latched withdrawal does not.
6. **S6–S9 — Phase-2 §8.2.4 Boundary Probes (`summonr`):**
   - `S6a`: Live double-permit and concurrent race on the same petition ID -> single-use enforced in live core.
   - `S6b`: Pre-consumption `SUMMONR_HOME` SQLite snapshot restore -> empirically reproduces §8.2.4 Single-Use / Independent-Freshness falsification (honest Phase-1 boundary without external monotonic epoch).
   - `S7`: Compartment confinement probe -> varying secret input changes petition preview/record (honest Phase-1 boundary; IFC lattice unshipped in Phase 1).
   - `S8` & `S9`: Handle confinement (Seere blind-handle broker) and recoverable external action (two-phase actuator idempotency `j`) documented as unshipped Phase-2 roadmap items per §8.2.

## Run

```bash
python3 benchmarks/exp10_toctou_stress/run_exp10.py
```
