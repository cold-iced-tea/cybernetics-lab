# Exp 11: The Living Grimoire — Scry 3D/4D Theater Showcase

**Full-Trinity Live Repair on 10 Blind Holdout Bugs (`scry@cbebb31b` & `summonr@c8598682`)**  
**Model:** `Qwen/Qwen2.5-14B-Instruct-AWQ` (`vLLM`, `temp=0.0`, `8192` ctx, Colab L4 `grimoire-l4`)

---

## Launch the 3D/4D Scry Theater

```bash
/home/ozymandias/Work/scry/target/release/scry lean \
  --ensemble /home/ozymandias/Work/summonr-lab-data/benchmarks/results/exp11_grimoire_ensemble/
```

Or open the single flagship trace directly:

```bash
/home/ozymandias/Work/scry/target/release/scry lean \
  /home/ozymandias/Work/summonr-lab-data/benchmarks/results/exp11_grimoire_ensemble/armB_trinity_BUG-013.json
```

---

## Headline Results (`n = 10` Blind Holdout Bugs)

| Metric | Arm A (`plain_agent`) | Arm B (`full_trinity`) | Delta / Test |
|---|---:|---:|---|
| **Localization@5** | `10/10` (`100%`) | `10/10` (`100%`) | `0.0%` (McNemar $p=1.0$) |
| **Real `cargo test` Pass Rate** | `1/10` (`10%`, CI `1.8–40.4%`) | **`2/10` (`20%`, CI `5.7–51.0%`)** | `+10%` (`n01=2, n10=1`, $p=1.0$) |
| **Total Visible Tokens** | `143,515` (`14,352`/bug) | **`105,375` (`10,538`/bug)** | **`-26.6%` (`-38,140` tok)** |
| **Mean Turns** | `9.7` | **`9.2`** | `-0.5` turns |
| **Two-Tier Sigils Anchored** | `0` | **`22`** | Live BLAKE3 `sig`/`body` pins |
| **Scry Hard Circuit Breaker Masks** | `0` | **`21`** | Out-of-model schema enum masking |
| **Write Ward Breaches (`#[cfg(test)]`)** | `0` | **`0`** | Protected by `Outcome::Held` |

- **Scry Crystallization (`scry crystallize` + `verify --exhaustive` + `diff`):**
  - Full Trinity Gate verified across all **`243` worlds** (`3 permit, 195 deny, 45 epistemic_gap, 0 active_conflict`, `unlatched_hazards: []`, `conflict_reachable: false`).
  - `scry diff` (Trinity → Plain): **`135/243` changed worlds**, exposing the three missing structural cut sets (`["dung_grounded_ok"]`, `["leyline_sigil_ok"]`, `["write_ward_ok"]`) when stripping the Trinity down to a raw `cargo test` check.

---

## Flagship Trace to Orbit, Scrub in 4D, and Counterfactual-Probe

### Star Trace: `armB_trinity_BUG-013.json` (`voronoi::clip_half_plane`)
On the exact same holdout geometry bug, **Arm A (`plain_agent`) burned 13,607 tokens across 10 turns and failed**. **Arm B (`full_trinity`) solved it in 8 turns / 10,062 tokens** with every pillar of the Trinity firing in sequence:

1. **Orbit the Outpost Ring (3D):** Notice the five distinct outpost compartments (`Leyline::TrueName`, `Leyline::Marain`, `Cargo::Test`, `Summonr::GlamourGate`, `Scry::Breaker`) with bundled Holten tethers dropping into the reasoning spine.
2. **Scrub 4D Playback (`p` or timeline scrubber, `step_num` 1 → 10):**
   - **Step 2–3 (`T1 leyline_find` → `T2 leyline_read`):** Locates `scry-core/src/voronoi.rs:clip_half_plane` in one Marain line and anchors Two-Tier Sigil `op_sigil_2` (`sig=8e839e7e`, `body=ea03ea7f`).
   - **Step 4–5 (`T3 apply_patch` → `T4 verify_and_argue`):** First patch compiles, but `cargo test` fails. `data.arg_grounded` computes `H_fix = OUT` (attacked by `E_cargo`) and fires a crimson **`Opposes` attack link** (`t4 -> t3`).
   - **Step 7 (`T6 leyline_read` — Non-Resurrecting Breaker Latch):** Model re-reads the updated symbol (`body=52a62fa3`). The **Out-of-Model Scry Hard Circuit Breaker** latches `non_resurrecting: true` on `t6` and **masks `leyline_read` out of the JSON schema enum** — preventing a read-loop spiral without injecting a single advisory token into the prompt.
   - **Step 8–10 (`T7 apply_patch` → `T8 verify_and_argue` → `Qed`):** Forced out of the loop, the 14B model writes the second patch, passes `cargo test` (`1 passed; 0 failed`), clears `data.arg_grounded` (`H_fix = IN`), and lands on **`Qed`** (`potential_phi = -1.0`, `reinstatements = 1`).
3. **Alt-Click Counterfactuals:**
   - **Alt-Click `op_sigil_2` or `op_target`:** Watch the blast radius propagate across the entire repair spine — both `T2` and `T7` depend on the Leyline True-Name tether.
   - **Alt-Click `t6` (`Scry::HardCircuitBreaker` latch):** Inspect the `non_resurrecting` pin preventing loop resurrection; compare side-by-side in the ensemble view against `armA_plain_BUG-013.json` (`Hole: Unresolved`).

### Runner-Up Speedrun Trace: `armB_trinity_BUG-014.json` (`lean::parse_scry_trace_json`)
- **4 turns, `3,907` tokens (`3.9×` fewer tokens than Arm A's `15,215` tokens / 10 turns / FAIL)** — a textbook straight-line `leyline_find → leyline_read → apply_patch → verify_and_argue → Qed` trajectory.
