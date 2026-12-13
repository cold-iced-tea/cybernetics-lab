#!/usr/bin/env python3
"""Run the frozen diagnostic task via the public CLI in an isolated home.
No real inference is performed without --execute and an explicit --model.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--binary', default='/home/ozymandias/Work/summonr/target/debug/summonr')
parser.add_argument('--model')
parser.add_argument('--execute', action='store_true')
parser.add_argument('--limit', type=int, default=8)
parser.add_argument('--output', required=True)
args = parser.parse_args()
if not 1 <= args.limit <= 8:
    parser.error('--limit must be 1..8')
if args.execute and not args.model:
    parser.error('--execute requires an explicit --model')
output = Path(args.output).resolve()
output.mkdir(parents=True, exist_ok=False)
records = []

def invoke(env, *words):
    started = time.perf_counter()
    process = subprocess.run([args.binary, *words, '--json'], env=env, capture_output=True, text=True, timeout=150)
    try:
        envelope = json.loads(process.stdout)
    except ValueError:
        envelope = None
    record = {'argv':list(words),'exit':process.returncode,'wall_seconds':time.perf_counter()-started,'envelope':envelope,'stderr':process.stderr}
    if envelope is None:
        record['stdout'] = process.stdout
    records.append(record)
    (output / 'calls.json').write_text(json.dumps(records, indent=2))
    return record

with tempfile.TemporaryDirectory(prefix='summonr-practitioner-run-') as home:
    env = dict(os.environ, SUMMONR_HOME=home, NO_COLOR='1')
    compiled = invoke(env, 'compile', str(HERE / 'review-doc-claim.json'))
    if compiled['exit']:
        raise SystemExit(compiled['exit'])
    if not args.execute:
        print('Definition compiled. Add --execute --model ollama/YOUR-MODEL for live judgments.')
        raise SystemExit(0)
    try:
        saved = invoke(env, 'save', str(HERE / 'review-doc-claim.json'))
        if saved['exit']:
            raise SystemExit(saved['exit'])
        drilled = invoke(env, 'drill', 'review-doc-claim', '--against', str(HERE / 'mechanics.drill.json'))
        if drilled['exit']:
            raise SystemExit(drilled['exit'])
        sources = json.loads((HERE / 'sources.json').read_text())
        cases = json.loads((HERE / 'cases.json').read_text())[:args.limit]
        results = []
        for case in cases:
            result = invoke(env, 'run', 'review-doc-claim', '--model', args.model, '--arg', 'claim='+case['claim'], '--arg', 'source='+sources[case['source_id']]['text'], '--wait', '--record', str(output / (case['id']+'.cassette.json')))
            data = (result['envelope'] or {}).get('data') or {}
            actual = data.get('result', {}).get('assessment', {}).get('verdict')
            results.append({'id':case['id'],'expected':case['expected'],'actual':actual,'outcome':data.get('outcome'),'exit':result['exit'],'match':actual==case['expected']})
            (output / 'results.json').write_text(json.dumps(results, indent=2))
        print(json.dumps(results, indent=2))
    finally:
        invoke(env, 'core', 'stop')
        log = Path(home) / 'state/core.log'
        if log.exists():
            (output / 'core.log').write_text(log.read_text())
