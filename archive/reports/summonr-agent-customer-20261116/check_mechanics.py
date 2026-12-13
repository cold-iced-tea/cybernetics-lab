#!/usr/bin/env python3
"""Exercise scripted drills through an isolated copy of the core dispatcher.

This harness avoids socket binding for this restricted environment. It does not
exercise MCP/CLI transport or perform real inference, and never changes runtime
sources in the working checkout.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
REPO = Path('/home/ozymandias/Work/summonr')
with tempfile.TemporaryDirectory(prefix='summonr-practitioner-') as scratch:
    scratch = Path(scratch)
    shutil.copytree(REPO / 'src', scratch / 'src')
    manifest = (REPO / 'Cargo.toml').read_text().replace('name = "summonr"', 'name = "summonr-practitioner-probe"', 1)
    manifest += '\n[lib]\nname = "summonr"\npath = "src/lib.rs"\n'
    (scratch / 'Cargo.toml').write_text(manifest)
    shutil.copyfile(REPO / 'Cargo.lock', scratch / 'Cargo.lock')
    main = scratch / 'src/main.rs'
    source = main.read_text().replace('fn main() {', 'fn original_cli_main() {', 1)
    source += r'''
fn main() {
    let root = std::env::var("PRACTITIONER_ASSETS").unwrap();
    let core = core::Core::open(util::Paths::resolve()).unwrap();
    let saved = core.dispatch("inscribe", serde_json::json!({"path":format!("{root}/review-doc-claim.json")})).unwrap();
    let drilled = core.dispatch("drill", serde_json::json!({"ritual":"review-doc-claim","against":"mechanics.drill.json","cwd":root})).unwrap();
    println!("{}",serde_json::json!({"saved":saved,"drill":drilled}));
}
'''
    main.write_text(source)
    env = dict(os.environ, SUMMONR_HOME=str(scratch / 'home'), PRACTITIONER_ASSETS=str(HERE), RUSTFLAGS='-Awarnings')
    started = time.perf_counter()
    result = subprocess.run(['cargo', 'run', '--offline', '--quiet', '--manifest-path', str(scratch / 'Cargo.toml'), '--target-dir', str(REPO / 'target/practitioner-check')], env=env, capture_output=True, text=True)
    report = {'method':'temporary copied runtime, in-process dispatcher, scripted model replies', 'real_inference':False, 'exit':result.returncode,'elapsed_seconds_including_build':time.perf_counter()-started,'stderr':result.stderr}
    if result.returncode == 0:
        report['result'] = json.loads(result.stdout)
    else:
        report['stdout'] = result.stdout
    (HERE / 'mechanics-observations.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    failed = report.get('result', {}).get('drill', {}).get('failed', 0)
    raise SystemExit(result.returncode or (14 if failed else 0))
