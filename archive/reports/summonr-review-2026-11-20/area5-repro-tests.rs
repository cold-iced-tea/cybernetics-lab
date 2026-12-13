//! Throwaway repros for the area-5 review. Not part of the project.
use super::pact_tests::*;
use super::test_home::{repo, Home};
use super::*;
use crate::pact::{self, Kind};

fn serve_home(h: &Home) -> String { serve(h) }

/// The witness's `matches` reads the denormalised `epitaphs.hash` column,
/// which chain_verify never checks against the link.
#[test]
fn repro_rewritten_head_with_stale_hash_column_passes_verify() {
    let w = Home::new("");
    let b = Home::new("");
    let url = serve_home(&w);
    b.call("peer_add", json!({"name": "w", "url": url, "key": w.core.key.public().text()})).unwrap();
    w.call("witness_accept", json!({"name": "b", "key": b.core.key.public().text()})).unwrap();
    b.inscribe(&repo("tests/fixtures/rituals/total-receipt.yaml"), false);
    b.run(json!({"target": "total-receipt", "args": {"text": "{\"amounts_minor\":[1]}"}}));
    b.run(json!({"target": "total-receipt", "args": {"text": "{\"amounts_minor\":[2]}"}}));
    let out = b.call("witness_to", json!({"peer": "w"})).unwrap();
    let witnessed_hash = out["hash"].as_str().unwrap().to_string();
    // Rewrite the witnessed head (owner holds the key): change the run's end time
    // consistently in summons + body, re-sign, but leave the `hash` column alone.
    {
        let db = b.core.db.lock().unwrap();
        let (seq, run, link, body): (i64, String, String, String) = db
            .query_row("SELECT seq, run, link, body FROM epitaphs ORDER BY seq DESC LIMIT 1", [], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))
            .unwrap();
        let l: Value = serde_json::from_str(&link).unwrap();
        let mut bd: Value = serde_json::from_str(&body).unwrap();
        let new_end = bd["ended"].as_i64().unwrap() + 1;
        bd["ended"] = json!(new_end);
        db.execute("UPDATE summons SET ended=?2 WHERE id=?1", params![run, new_end]).unwrap();
        let s = crate::epitaph::seal(&b.core.key, seq, l["prev"].as_str().unwrap(), &bd);
        assert_ne!(s.hash, witnessed_hash);
        db.execute("UPDATE epitaphs SET link=?2, body=?3, sig=?4 WHERE seq=?1", params![seq, s.link, s.body, s.sig]).unwrap();
    }
    let v = b.call("chain_verify", json!({})).unwrap();
    eprintln!("VERIFY AFTER REWRITE: {v}");
    assert_eq!(v["ok"], true);
    assert_eq!(v["witnesses"][0]["matches"], true);
    let head = b.call("chain_head", json!({})).unwrap();
    assert_ne!(head["hash"].as_str().unwrap(), witnessed_hash, "the real head differs from what was witnessed");
    stop(&[&w, &b]);
}

/// A countersignature that does not verify never makes `verify` fail.
#[test]
fn repro_invalid_countersignature_does_not_fail_verify() {
    let b = Home::new("");
    b.inscribe(&repo("tests/fixtures/rituals/total-receipt.yaml"), false);
    b.run(json!({"target": "total-receipt", "args": {"text": "{\"amounts_minor\":[1]}"}}));
    let wk = crate::keys::generate();
    b.call("peer_add", json!({"name": "w", "url": "http://127.0.0.1:9", "key": wk.public().text()})).unwrap();
    let head = b.call("chain_head", json!({})).unwrap();
    b.core.db.lock().unwrap().execute("INSERT INTO witnessings (peer, seq, hash, time, sig) VALUES ('w', ?1, ?2, 1, 'AAAA')",
        params![head["seq"].as_i64().unwrap(), head["hash"].as_str().unwrap()]).unwrap();
    let v = b.call("chain_verify", json!({})).unwrap();
    eprintln!("VERIFY WITH BAD COUNTERSIG: {v}");
    assert_eq!(v["witnesses"][0]["valid"], false);
    assert_eq!(v["ok"], true);
}

#[test]
fn repro_merkle_root_ambiguous_for_odd_counts() {
    let h = |c: &str| c.repeat(64);
    let three = vec![h("a"), h("b"), h("c")];
    let four = vec![h("a"), h("b"), h("c"), h("c")];
    assert_eq!(crate::epitaph::merkle_root(&three), crate::epitaph::merkle_root(&four));
    // A proof for a fourth leaf that is not in the 3-leaf log verifies against its root.
    let proof = crate::epitaph::merkle_proof(&four, 3).unwrap();
    assert!(crate::epitaph::verify_merkle_proof(&h("c"), &crate::epitaph::merkle_root(&three), &proof));
}

fn caller_k() -> crate::keys::Keypair { crate::keys::Keypair::from_secret(&[1; 32]) }
fn callee_k() -> crate::keys::Keypair { crate::keys::Keypair::from_secret(&[2; 32]) }

/// verify_thread accepts per-call nonsense: accept for a call never made,
/// two deliveries, accept and reject of the same call.
#[test]
fn repro_verify_thread_accepts_illegal_call_lifecycle() {
    let yaml = format!(
        "pact: p\ncaller: {}\ncallee: {}\nritual: {{name: r, hash: {}}}\nceilings: {{deadline: 1h}}\nexpires: 2099-01-01\n",
        caller_k().public().text(), callee_k().public().text(), "a".repeat(64));
    let t = pact::parse_terms(&yaml).unwrap();
    let id = pact::pact_id(&t);
    let mut list = vec![pact::seal_entry(&caller_k(), &id, 1, crate::epitaph::ZEROS, Kind::Offer, None, 1, serde_json::to_value(&t).unwrap())];
    let mut push = |k: &crate::keys::Keypair, kind: Kind, call: Option<i64>, data: Value| {
        let n = list.len() as i64 + 1;
        let prev = list.last().unwrap().hash.clone();
        list.push(pact::seal_entry(k, &id, n, &prev, kind, call, n, data));
    };
    push(&callee_k(), Kind::Agree, None, json!({}));
    push(&caller_k(), Kind::Accept, Some(9), json!({"decided_by": "owner"}));        // never called
    push(&callee_k(), Kind::Deliver, Some(9), json!({"outcome": "failed"}));          // after acceptance
    push(&callee_k(), Kind::Deliver, Some(9), json!({"outcome": "failed"}));          // twice
    push(&caller_k(), Kind::Reject, Some(9), json!({"decided_by": "owner"}));         // accept and reject
    push(&callee_k(), Kind::Settle, Some(42), json!({"petition": "p-none", "state": "applied"}));
    let export = json!({"terms": t, "entries": list});
    let r = pact::verify_thread(&export, &caller_k().public(), &callee_k().public()).expect("verifies");
    eprintln!("ILLEGAL THREAD VERIFIES: entries={} calls={} forks={:?}", r.entries, r.calls, r.forks);
    assert!(r.forks.is_empty());
}

/// Pact witnesses only get the callee's pushes; the first caller entry
/// leaves a gap, and every later push is refused as stale.
#[test]
fn repro_pact_witness_stalls_after_first_caller_entry() {
    let a = Home::new("");
    let b = callee_home();
    let w = Home::new("");
    let (ua, ub, uw) = (serve(&a), serve(&b), serve(&w));
    for (me, peer, url, other) in [(&a, "b", &ub, &b), (&a, "w", &uw, &w), (&b, "a", &ua, &a), (&b, "w", &uw, &w), (&w, "a", &ua, &a), (&w, "b", &ub, &b)] {
        me.call("peer_add", json!({"name": peer, "url": url, "key": other.core.key.public().text()})).unwrap();
        me.call("pact_admit", json!({"name": peer, "key": other.core.key.public().text()})).unwrap();
    }
    let f = terms_file(&a, &a, &b, &move_one_hash(&b), &format!("witnesses:\n  - {}\n", w.core.key.public().text()));
    a.call("pact_offer", json!({"peer": "b", "file": f})).unwrap();
    b.call("pact_agree", json!({"pact": "order-parts"})).unwrap();
    a.call("pact_poll", json!({})).unwrap();
    a.call("pact_call", json!({"pact": "order-parts", "args": {"amount": 10}})).unwrap();
    callee_run(&b, 1);
    for _ in 0..80 {
        a.call("pact_poll", json!({})).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    let (na, nb, nw) = (entries(&a, "order-parts").len(), entries(&b, "order-parts").len(), entries(&w, "order-parts").len());
    eprintln!("ENTRIES caller={na} callee={nb} witness={nw}");
    assert!(nb >= 4);
    assert_eq!(nw, 2, "witness stuck at offer+agree");
    stop(&[&a, &b, &w]);
}

/// A callee that stores an entry and then fails to react returns an error;
/// the caller drops the entry from its outbox, and every later sync fails.
#[test]
fn repro_caller_wedged_after_callee_reaction_error() {
    let (a, b) = agreed("");
    b.core.db.lock().unwrap().execute_batch("ALTER TABLE pact_calls RENAME TO pact_calls_x").unwrap();
    let err = a.call("pact_call", json!({"pact": "order-parts", "args": {"amount": 10}})).unwrap_err();
    eprintln!("CALL ERR: {err:?}");
    b.core.db.lock().unwrap().execute_batch("ALTER TABLE pact_calls_x RENAME TO pact_calls").unwrap();
    let nb = entries(&b, "order-parts").len();
    let na = entries(&a, "order-parts").len();
    eprintln!("after: caller entries={na} callee entries={nb}");
    let polled = a.call("pact_poll", json!({})).unwrap();
    eprintln!("POLL: {polled}");
    let again = a.call("pact_call", json!({"pact": "order-parts", "args": {"amount": 11}}));
    eprintln!("SECOND CALL: {again:?}");
    let polled2 = a.call("pact_poll", json!({})).unwrap();
    eprintln!("POLL2: {polled2}");
    assert!(!polled2["errors"].as_array().unwrap().is_empty());
    stop(&[&a, &b]);
}

/// With mutual admission, the callee's pushed delivery reaches the caller
/// through `receive`, which never runs the delivery-epitaph check.
#[test]
fn repro_pushed_delivery_skips_epitaph_check() {
    let (a, b) = agreed("");
    a.call("pact_admit", json!({"name": "b", "key": b.core.key.public().text()})).unwrap();
    let ua = serve(&a);
    b.call("peer_remove", json!({"name": "a"})).unwrap();
    b.call("peer_add", json!({"name": "a", "url": ua, "key": a.core.key.public().text()})).unwrap();
    // A small call the caller holds; wait until the callee has delivered it.
    a.call("pact_call", json!({"pact": "order-parts", "args": {"amount": 10}})).unwrap();
    callee_run(&b, 1);
    a.call("pact_poll", json!({})).unwrap();
    let id = a.call("pact_show", json!({"pact": "order-parts"})).unwrap()["id"].as_str().unwrap().to_string();
    let forged = crate::epitaph::seal(&crate::keys::generate(), 1, crate::epitaph::ZEROS, &json!({"v": 1}));
    // Second call so a fresh deliver is legal.
    a.call("pact_call", json!({"pact": "order-parts", "args": {"amount": 11}})).unwrap();
    std::thread::sleep(std::time::Duration::from_millis(300));
    let s = {
        let mut db = b.core.db.lock().unwrap();
        let tx = db.transaction().unwrap();
        let s = append_own_pub(&tx, &b.core.key, &id, Kind::Deliver, Some(2), json!({"outcome": "returned", "run": "s-x", "held": [], "result": {"amount": 11},
            "epitaph": {"link": forged.link, "body": forged.body, "sig": forged.sig}}));
        tx.commit().unwrap();
        s
    };
    let pushed = b.core.pact_send("a", "pact_post", json!({"pact": id, "entry": s}));
    eprintln!("PUSH: {pushed:?}");
    eprintln!("CALLER STATE: {}", state(&a, "order-parts"));
    let forged_stored = entries(&a, "order-parts").iter().any(|e| e.kind == Kind::Deliver && e.data["run"] == "s-x");
    eprintln!("forged delivery stored on caller: {forged_stored}");
    assert!(forged_stored);
    assert_eq!(state(&a, "order-parts"), "agreed");
    stop(&[&a, &b]);
}

fn append_own_pub(tx: &rusqlite::Transaction, k: &crate::keys::Keypair, id: &str, kind: Kind, call: Option<i64>, data: Value) -> crate::pact::Signed {
    super::pacts::append_own(tx, k, id, kind, call, data).unwrap()
}
