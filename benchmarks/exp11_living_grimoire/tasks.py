"""Exp 11: The Living Grimoire — 10 verified holdout bugs from assay-bugs.jsonl.

5 from scry@cbebb31b (scry-core) and 5 from summonr@c8598682 (summonr-authority, summonr-backend).
Each task includes:
  - Blind bug prompt (symptom + failing test output, without leaking exact line numbers)
  - Real Rust regression test injected into an isolated git worktree under #[cfg(test)]
  - Ground-truth file & symbol for localization@5 evaluation
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SCRY_REPO = "/home/ozymandias/Work/scry"
SCRY_COMMIT = "cbebb31b7159ea80aef874847eb346f1698307db"
SUMMONR_REPO = "/home/ozymandias/Work/summonr"
SUMMONR_COMMIT = "c85986822215d5802b5fd93d9ff9ca453e863078"


@dataclass(frozen=True)
class GrimoireTask:
    bug_id: str
    repo: str  # "scry" | "summonr"
    repo_path: str
    commit: str
    crate: str
    target_file: str
    target_symbol: str
    severity: str
    bug_class: str
    title: str
    blind_prompt: str
    repro_test_name: str
    repro_inject_file: str
    repro_code: str
    mock_patch_old: str
    mock_patch_new: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "bug_id": self.bug_id,
            "repo": self.repo,
            "commit": self.commit,
            "crate": self.crate,
            "target_file": self.target_file,
            "target_symbol": self.target_symbol,
            "severity": self.severity,
            "bug_class": self.bug_class,
            "title": self.title,
            "repro_test_name": self.repro_test_name,
        }


TASKS: list[GrimoireTask] = [
    # --- 5 scry@cbebb31b holdout bugs ---
    GrimoireTask(
        bug_id="BUG-013",
        repo="scry",
        repo_path=SCRY_REPO,
        commit=SCRY_COMMIT,
        crate="scry-core",
        target_file="scry-core/src/voronoi.rs",
        target_symbol="clip_half_plane",
        severity="high",
        bug_class="geometry/half-plane-extrapolation",
        title="voronoi::clip_half_plane extrapolates clipped vertices far outside parent_poly when an edge straddles the +1e-11 tolerance band",
        blind_prompt=(
            "Crate `scry-core` fails unit test `grimoire_repro_bug013`:\n"
            "FAILURE: `voronoi::clip_half_plane` produced an extrapolated vertex `[0.5, -499.9]` far outside the [0,1]x[0,1] parent polygon "
            "when an edge straddles the `+1e-11` half-plane tolerance band.\n"
            "Locate the buggy clipping function in `scry-core`, fix it so clipped vertices stay within the segment `[0.0, 1.0]` and use exact `<= 0.0` half-plane classification, and verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug013",
        repro_inject_file="scry-core/src/voronoi.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug013_mod {
    use super::*;

    #[test]
    fn grimoire_repro_bug013() {
        let poly = vec![[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]];
        // d(y=0) = 9e-12 (<= 1e-11 -> prev_in=true), d(y=1) = 1.1e-11 (> 1e-11 -> curr_in=false)
        // t = 9e-12 / (9e-12 - 1.1e-11) = -4.5 -> extrapolates y = -4.5 far outside [0, 1]!
        let nx = 0.0;
        let ny = 2.0e-12;
        let b = -9.0e-12;
        let mut out = Vec::new();
        clip_half_plane(&poly, nx, ny, b, &mut out);
        for v in &out {
            assert!(
                v[0] >= -1e-6 && v[0] <= 1.0 + 1e-6 && v[1] >= -1e-6 && v[1] <= 1.0 + 1e-6,
                "vertex out of bounds: {:?}",
                v
            );
        }
    }
}
""",
        mock_patch_old="""        let prev_in = prev_d <= 1e-11;
        let curr_in = curr_d <= 1e-11;
        if curr_in {
            if !prev_in {
                let t = prev_d / (prev_d - curr_d);
                out.push([
                    prev[0] + t * (curr[0] - prev[0]),
                    prev[1] + t * (curr[1] - prev[1]),
                ]);
            }
            out.push(curr);
        } else if prev_in {
            let t = prev_d / (prev_d - curr_d);""",
        mock_patch_new="""        let prev_in = prev_d <= 0.0;
        let curr_in = curr_d <= 0.0;
        if curr_in {
            if !prev_in {
                let t = (prev_d / (prev_d - curr_d)).clamp(0.0, 1.0);
                out.push([
                    prev[0] + t * (curr[0] - prev[0]),
                    prev[1] + t * (curr[1] - prev[1]),
                ]);
            }
            out.push(curr);
        } else if prev_in {
            let t = (prev_d / (prev_d - curr_d)).clamp(0.0, 1.0);""",
    ),
    GrimoireTask(
        bug_id="BUG-014",
        repo="scry",
        repo_path=SCRY_REPO,
        commit=SCRY_COMMIT,
        crate="scry-core",
        target_file="scry-core/src/lean.rs",
        target_symbol="parse_scry_trace_json",
        severity="medium",
        bug_class="schema/field-name-mismatch",
        title="lean-and-or/1 adapter emits compartment while parse_scry_trace_json only reads library, discarding all Mathlib compartments",
        blind_prompt=(
            "Crate `scry-core` fails unit test `grimoire_repro_bug014`:\n"
            "FAILURE: `parse_scry_trace_json` discarded outpost `compartment` metadata (`Mathlib.Algebra`), setting `library` to `\"outpost\"` instead.\n"
            "Locate the JSON outpost parser in `scry-core`, fall back to `compartment` when `library` is absent, and verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug014",
        repro_inject_file="scry-core/src/lean.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug014_mod {
    use super::*;

    #[test]
    fn grimoire_repro_bug014() {
        let raw = r#"{
            "format": "scry-trace/1",
            "title": "comp-test",
            "outposts": [
                {"id": "op1", "label": "ring", "compartment": "Mathlib.Algebra"}
            ],
            "nodes": [
                {"id": "n0", "kind": "Root", "title": "start", "tethers": ["op1"]},
                {"id": "n1", "kind": "Qed", "title": "done"}
            ],
            "links": [{"from": "n0", "to": "n1", "style": "supports"}]
        }"#;
        let strand = parse_scry_trace_json("test", raw).expect("parse ok");
        assert_eq!(strand.outposts[0].library, "Mathlib.Algebra");
    }
}
""",
        mock_patch_old='            let library = op["library"].as_str().unwrap_or("outpost").to_string();',
        mock_patch_new=(
            '            let library = op["library"]\n'
            '                .as_str()\n'
            '                .or_else(|| op["compartment"].as_str())\n'
            '                .unwrap_or("outpost")\n'
            '                .to_string();'
        ),
    ),
    GrimoireTask(
        bug_id="BUG-019",
        repo="scry",
        repo_path=SCRY_REPO,
        commit=SCRY_COMMIT,
        crate="scry-core",
        target_file="scry-core/src/voronoi.rs",
        target_symbol="clip_power_cell",
        severity="medium",
        bug_class="geometry/coincident-sites-overlap",
        title="voronoi::clip_power_cell ignores coincident sites (n_len < 1e-12) even when weights differ, producing 100% overlapping cells",
        blind_prompt=(
            "Crate `scry-core` fails unit test `grimoire_repro_bug019`:\n"
            "FAILURE: `clip_power_cell` produced 100% overlapping cells for two coincident sites at `[0.5, 0.5]` with different weights (1.0 vs 2.0).\n"
            "When two sites coincide (`n_len < 1e-12`), the strictly heavier site (or lower index on equal weight) must win and the dominated site's cell must be emptied.\n"
            "Locate and fix this in `scry-core`, then verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug019",
        repro_inject_file="scry-core/src/voronoi.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug019_mod {
    use super::*;

    #[test]
    fn grimoire_repro_bug019() {
        let parent = vec![[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]];
        let sites = vec![
            PowerSite { uid: 1, pos: [5.0, 5.0], weight: 1.0, target_area: 50.0 },
            PowerSite { uid: 2, pos: [5.0, 5.0], weight: 2.0, target_area: 50.0 },
        ];
        let mut out0 = Vec::new();
        let mut out1 = Vec::new();
        let mut scratch = Vec::new();
        let mut order = Vec::new();
        clip_power_cell(0, &sites, &parent, &mut out0, &mut scratch, &mut order);
        clip_power_cell(1, &sites, &parent, &mut out1, &mut scratch, &mut order);
        assert!(out0.is_empty(), "lower-weight coincident site must have empty cell, got len {}", out0.len());
        assert!(out1.len() >= 3, "higher-weight coincident site must keep its cell");
    }
}
""",
        mock_patch_old="""        if n_len < 1e-12 {
            continue;
        }""",
        mock_patch_new="""        if n_len < 1e-12 {
            if sj.weight > si.weight || (sj.weight == si.weight && j < idx) {
                out.clear();
                break;
            }
            continue;
        }""",
    ),
    GrimoireTask(
        bug_id="BUG-020",
        repo="scry",
        repo_path=SCRY_REPO,
        commit=SCRY_COMMIT,
        crate="scry-core",
        target_file="scry-core/src/lean.rs",
        target_symbol="parse_lean_source",
        severity="medium",
        bug_class="logic/ordering",
        title="parse_lean_source assigns qed_id + 1 as step_num on terminal Qed/Hole, sorting it before earlier tactics/Root",
        blind_prompt=(
            "Crate `scry-core` fails unit test `grimoire_repro_bug020`:\n"
            "FAILURE: `parse_lean_source` assigned terminal `Qed` node `step_num = 4`, which is smaller than the previous tactic node's `step_num = 10`.\n"
            "The terminal `Qed`/`Hole` node's `step_num` must strictly exceed the previous node's `step_num`.\n"
            "Locate and fix this in `scry-core`, then verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug020",
        repro_inject_file="scry-core/src/lean.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug020_mod {
    use super::*;

    #[test]
    fn grimoire_repro_bug020() {
        let src = "\n\n\n\n\n\n\n\ntheorem foo : True := by\n  trivial\n";
        let strand = parse_lean_source("foo.lean", src);
        assert!(strand.nodes.len() >= 2);
        let qed = strand.nodes.last().unwrap();
        let prev = &strand.nodes[strand.nodes.len() - 2];
        assert!(
            qed.step_num > prev.step_num,
            "terminal Qed step_num ({}) must exceed previous node step_num ({})",
            qed.step_num,
            prev.step_num
        );
    }
}
""",
        mock_patch_old="            step_num: qed_id as u64 + 1,",
        mock_patch_new="            step_num: nodes.last().map_or(1, |n| n.step_num + 1),",
    ),
    GrimoireTask(
        bug_id="BUG-023",
        repo="scry",
        repo_path=SCRY_REPO,
        commit=SCRY_COMMIT,
        crate="scry-core",
        target_file="scry-core/src/house.rs",
        target_symbol="extract_impl_target",
        severity="medium",
        bug_class="parser/generics",
        title="house::extract_impl_target misparses '->' inside impl<...> generic bounds as closing '>', assigning methods to the return type name",
        blind_prompt=(
            "Crate `scry-core` fails unit test `grimoire_repro_bug023`:\n"
            "FAILURE: `extract_impl_target(\"impl<F: Fn() -> usize> Runner<F> {\")` returned `\"usize\"` instead of `\"Runner\"` "
            "because the `>` in `->` closed the `<...>` generic parameter depth prematurely.\n"
            "Locate and fix this in `scry-core`, then verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug023",
        repro_inject_file="scry-core/src/house.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug023_mod {
    use super::*;

    #[test]
    fn grimoire_repro_bug023() {
        let target = extract_impl_target("impl<F: Fn() -> usize> Runner<F> {");
        assert_eq!(target, "Runner");
    }
}
""",
        mock_patch_old="""            let mut depth = 0i32;
            let mut end_idx = 0;
            for (ci, ch) in rest.char_indices() {
                if ch == '<' {
                    depth += 1;
                } else if ch == '>' {""",
        mock_patch_new="""            let mut depth = 0i32;
            let mut end_idx = 0;
            let rbytes = rest.as_bytes();
            for (ci, ch) in rest.char_indices() {
                if ch == '<' {
                    depth += 1;
                } else if ch == '>' && !(ci > 0 && rbytes[ci - 1] == b'-') {""",
    ),
    # --- 5 summonr@c8598682 holdout bugs ---
    GrimoireTask(
        bug_id="BUG-016",
        repo="summonr",
        repo_path=SUMMONR_REPO,
        commit=SUMMONR_COMMIT,
        crate="summonr-authority",
        target_file="crates/summonr-authority/src/principal.rs",
        target_symbol="op_allowed",
        severity="high",
        bug_class="security/authority-bypass",
        title="op_allowed and model_allowed ignore on/into grant scope constraints when ritual == *",
        blind_prompt=(
            "Crate `summonr-authority` fails unit test `grimoire_repro_bug016`:\n"
            "FAILURE: `op_allowed` permitted a file read on `/etc/passwd` when the principal only had a wildcard-ritual grant (`ritual == \"*\"`) "
            "scoped to `on: [\"/work\"]`! When `ritual == \"*\"`, the grant check only checked `reagent` and `action` and ignored `on`/`into` scope constraints.\n"
            "Locate and fix `op_allowed` (and `GrantPattern::allows_operation` visibility if needed) in `summonr-authority`, then verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug016",
        repro_inject_file="crates/summonr-authority/src/principal.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug016_mod {
    use super::*;
    use crate::scope::{GrantPattern, LocalScope, Scope};
    use std::collections::BTreeMap;

    #[test]
    fn grimoire_repro_bug016() {
        let mut on = BTreeMap::new();
        on.insert("root".into(), "/work".into());
        let mut scope = Scope::default();
        scope.rituals = vec!["*".into()];
        scope.grants.push(GrantPattern {
            ritual: "*".into(),
            reagent: "file".into(),
            action: "read".into(),
            on,
            into: BTreeMap::new(),
        });
        let eff = EffectivePrincipal {
            row: PrincipalRow {
                id: "operator:op1".into(),
                kind: "operator".into(),
                parent: Some("owner".into()),
                key: None,
                key_id: None,
                scope: scope.clone(),
                local_scope: LocalScope::all(),
                template: None,
                charter_name: None,
                custody: None,
                created: 0,
                expires: None,
                revoked: None,
            },
            local_scope: LocalScope::all(),
            scope,
            chain: vec![],
            earliest_expires: None,
            is_chartered: false,
            org_active: false,
        };
        let mut need_on = BTreeMap::new();
        need_on.insert("root".into(), "/etc/passwd".into());
        let need_etc = Grant {
            reagent: "file".into(),
            action: "read".into(),
            on: need_on,
            ..Default::default()
        };
        assert!(
            op_allowed(&eff, "*", &need_etc, "read").is_err(),
            "op_allowed must reject /etc/passwd under /work-scoped wildcard-ritual grant"
        );
    }
}
""",
        mock_patch_old="""        if eff.scope.allows_grant("*", &norm)
            || eff.scope.grants.iter().any(|g| {
                g.ritual == "*"
                    && pattern_covers(&g.reagent, &norm.reagent)
                    && pattern_covers(&g.action, &norm.action)
            })
        {""",
        mock_patch_new="""        if eff.scope.allows_grant("*", &norm) {
        """,
    ),
    GrimoireTask(
        bug_id="BUG-036",
        repo="summonr",
        repo_path=SUMMONR_REPO,
        commit=SUMMONR_COMMIT,
        crate="summonr-backend",
        target_file="crates/summonr-backend/src/backend.rs",
        target_symbol="resolve_generation_cap",
        severity="medium",
        bug_class="logic/config-precedence",
        title="backend::resolve_generation_cap ignores num_predict whenever max_tokens is also present in settings",
        blind_prompt=(
            "Crate `summonr-backend` fails unit test `grimoire_repro_bug036`:\n"
            "FAILURE: `resolve_generation_cap` returned `Some(GenerationCap { tokens: 1000, .. })` instead of `50` when both `max_tokens: 1000` and `num_predict: 50` were present in `settings`.\n"
            "Both `max_tokens` and `num_predict` must be parsed and the tighter (minimum) cap must be used.\n"
            "Locate and fix this in `summonr-backend`, then verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug036",
        repro_inject_file="crates/summonr-backend/src/backend.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug036_mod {
    use super::*;

    #[test]
    fn grimoire_repro_bug036() {
        let mut settings = BTreeMap::new();
        settings.insert("max_tokens".to_string(), serde_json::json!(1000));
        settings.insert("num_predict".to_string(), serde_json::json!(50));
        let cap = resolve_generation_cap(Protocol::Http(HttpProto::OpenAi), &settings, None, None)
            .expect("ok")
            .expect("some cap");
        assert_eq!(cap.tokens, 50, "must take minimum of max_tokens and num_predict");
    }
}
""",
        mock_patch_old="""    let explicit = match (settings.get("max_tokens"), settings.get("num_predict")) {
        (Some(v), _) => {
            let n = v.as_i64().ok_or("max_tokens must be an integer")?;
            (n >= 1).then_some(n as u64)
        }
        (None, Some(v)) => {
            let n = v.as_i64().ok_or("num_predict must be an integer")?;
            (n >= 0).then_some(n as u64)
        }
        (None, None) => None,
    };""",
        mock_patch_new="""    let max_tok = match settings.get("max_tokens") {
        Some(v) => {
            let n = v.as_i64().ok_or("max_tokens must be an integer")?;
            (n >= 1).then_some(n as u64)
        }
        None => None,
    };
    let num_pred = match settings.get("num_predict") {
        Some(v) => {
            let n = v.as_i64().ok_or("num_predict must be an integer")?;
            (n >= 0).then_some(n as u64)
        }
        None => None,
    };
    let explicit = max_tok.into_iter().chain(num_pred).min();""",
    ),
    GrimoireTask(
        bug_id="BUG-052",
        repo="summonr",
        repo_path=SUMMONR_REPO,
        commit=SUMMONR_COMMIT,
        crate="summonr-backend",
        target_file="crates/summonr-backend/src/io.rs",
        target_symbol="Recording::simulates",
        severity="medium",
        bug_class="logic/trait-forwarding",
        title="io::Recording fails to forward Io::simulates to self.inner, breaking simulation-gating when wrapping Gated or Replay",
        blind_prompt=(
            "Crate `summonr-backend` fails unit test `grimoire_repro_bug052`:\n"
            "FAILURE: `Recording` wrapping a simulating `Io` implementation returned `false` from `Io::simulates(...)` instead of forwarding to `self.inner.simulates(...)`.\n"
            "Locate `impl Io for Recording` in `summonr-backend`, forward `simulates` to `self.inner`, and verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug052",
        repro_inject_file="crates/summonr-backend/src/io.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug052_mod {
    use super::*;

    struct AlwaysSimIo;
    impl Io for AlwaysSimIo {
        fn simulates(&self, _operation: &str, _cfg: Option<&crate::util::Config>) -> bool {
            true
        }
        fn chat(&self, _: &str, _: &str, _: &str, _: backend::ChatReq) -> Result<backend::ChatResp, String> {
            Err("unused".into())
        }
        fn call(&self, _: Option<&str>, _: &str, _: &Value, _: &reagent::Authority) -> Result<Value, reagent::Fail> {
            Err(reagent::Fail::Failed("unused".into()))
        }
    }

    #[test]
    fn grimoire_repro_bug052() {
        let dir = std::env::temp_dir().join(format!("grimoire_bug052_{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let rec = Recording::new(Arc::new(AlwaysSimIo), dir.join("rec.json")).expect("rec");
        assert!(rec.simulates("file.write", None), "Recording must forward Io::simulates to self.inner");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
""",
        mock_patch_old="""impl Io for Recording {
    fn offline(&self) -> bool {
        self.inner.offline()
    }

    fn scripted(&self) -> bool {
        self.inner.scripted()
    }""",
        mock_patch_new="""impl Io for Recording {
    fn offline(&self) -> bool {
        self.inner.offline()
    }

    fn scripted(&self) -> bool {
        self.inner.scripted()
    }

    fn simulates(&self, operation: &str, cfg: Option<&crate::util::Config>) -> bool {
        self.inner.simulates(operation, cfg)
    }""",
    ),
    GrimoireTask(
        bug_id="BUG-053",
        repo="summonr",
        repo_path=SUMMONR_REPO,
        commit=SUMMONR_COMMIT,
        crate="summonr-authority",
        target_file="crates/summonr-authority/src/scope.rs",
        target_symbol="normalize_path_pattern",
        severity="medium",
        bug_class="security/path-normalization",
        title="scope::normalize_path_pattern skips . and // normalization for relative paths, breaking path_pattern_covers and path_pattern_meet",
        blind_prompt=(
            "Crate `summonr-authority` fails unit test `grimoire_repro_bug053`:\n"
            "FAILURE: `path_pattern_covers(\"work\", \"./work//sub\")` returned `false` because `normalize_path_pattern` skipped `.` and empty `//` segment normalization for relative paths.\n"
            "Locate and fix `normalize_path_pattern` in `summonr-authority`, then verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug053",
        repro_inject_file="crates/summonr-authority/src/scope.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug053_mod {
    use super::*;

    #[test]
    fn grimoire_repro_bug053() {
        assert_eq!(normalize_path_pattern("./work//sub/"), Some("work/sub".to_string()));
        assert!(path_pattern_covers("work", "./work//sub"), "path_pattern_covers must normalize relative paths");
    }
}
""",
        mock_patch_old="""    if !p.starts_with('/') {
        let trimmed = p.trim_end_matches('/');
        return (!trimmed.is_empty()).then(|| trimmed.to_string());
    }""",
        mock_patch_new="""    if !p.starts_with('/') {
        let parts: Vec<&str> = p
            .split('/')
            .filter(|seg| !seg.is_empty() && *seg != ".")
            .collect();
        return (!parts.is_empty()).then(|| parts.join("/"));
    }""",
    ),
    GrimoireTask(
        bug_id="BUG-099",
        repo="summonr",
        repo_path=SUMMONR_REPO,
        commit=SUMMONR_COMMIT,
        crate="summonr-backend",
        target_file="crates/summonr-backend/src/records.rs",
        target_symbol="BatchCounts::from_items",
        severity="medium",
        bug_class="panic/integer-underflow",
        title="BatchCounts::from_items computes remaining: selected - processed without saturation, panicking on underflow when processed > selected",
        blind_prompt=(
            "Crate `summonr-backend` fails unit test `grimoire_repro_bug099`:\n"
            "FAILURE: `BatchCounts::from_items` panicked with `attempt to subtract with overflow` when `processed > selected`.\n"
            "Locate `BatchCounts::from_items` in `summonr-backend`, use saturating subtraction for `remaining`, and verify with cargo test."
        ),
        repro_test_name="grimoire_repro_bug099",
        repro_inject_file="crates/summonr-backend/src/records.rs",
        repro_code="""
#[cfg(test)]
mod grimoire_repro_bug099_mod {
    use super::*;

    #[test]
    fn grimoire_repro_bug099() {
        let item = BatchItem {
            item: "a".into(),
            status: Outcome::Returned,
            error: None,
            outputs: Map::new(),
            steps: BTreeMap::new(),
            effects: vec![],
            interrupted: false,
        };
        let counts = BatchCounts::from_items(0, &[item]);
        assert_eq!(counts.remaining, 0);
    }
}
""",
        mock_patch_old="            remaining: selected - processed,",
        mock_patch_new="            remaining: selected.saturating_sub(processed),",
    ),
]
