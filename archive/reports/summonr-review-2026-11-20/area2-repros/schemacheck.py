import json, subprocess, sys, os
from jsonschema import Draft202012Validator
schema = json.load(open('/home/ozymandias/Work/summonr/schemas/ritual-v1.schema.json'))
v = Draft202012Validator(schema)
env = dict(os.environ, SUMMONR_HOME=os.path.abspath('home'))
cases = {
 'object_input': {"ritual":"a","inputs":{"u":{"type":"object","schema":{"type":"object","properties":{"n":{"type":"string"}}}}},"steps":[{"id":"t","operation":"data.trim","arguments":{"text":"x"}}]},
 'shorthand_input': {"ritual":"a","inputs":{"u":"string","tags":["string"]},"steps":[{"id":"t","operation":"data.trim","arguments":{"text":"x"}}]},
 'retry_fallback': {"ritual":"a","steps":[{"id":"t","operation":"data.trim","arguments":{"text":"x"},"retry":2,"fallback":[{"id":"u","operation":"data.trim","arguments":{"text":"y"}}]}]},
 'assert': {"ritual":"a","inputs":{"n":"integer"},"steps":[{"assert":"inputs.n > 0","message":"neg"},{"id":"t","operation":"data.trim","arguments":{"text":"x"}}]},
 'parallel4': {"ritual":"a","steps":[{"id":"l","each":"x in [1,2]","parallel":4,"steps":[{"id":"t","operation":"data.trim","arguments":{"text":"x"}}]}]},
 'compact_output_schema': {"ritual":"a","output_schema":{"r":"string"},"steps":[{"id":"t","operation":"data.trim","arguments":{"text":"x"}}],"return":{"r":"${steps.t}"}},
 'if_without_then_schema': {"ritual":"a","steps":[{"if":"true","then":[{"id":"t","operation":"data.trim","arguments":{"text":"x"}}]}]},
}
for name, d in cases.items():
    p = '/tmp/claude-1000/-home-ozymandias/7ef75e18-02a0-4ad6-98fe-0e42ebf09cab/scratchpad/review/area2/sc_%s.json' % name
    json.dump(d, open(p,'w'))
    out = json.loads(subprocess.run(['/home/ozymandias/Work/summonr/target/debug/summonr','compile',p,'--json'],capture_output=True,text=True,env=env).stdout)
    src_ok = v.is_valid(d)
    comp_ok = v.is_valid(out['data']['definition']) if out['ok'] else None
    print(f"{name:24} rust={out['ok']!s:5} schema(source)={src_ok!s:5} schema(compiled)={comp_ok}")
