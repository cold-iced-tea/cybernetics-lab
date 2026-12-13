# Area 2 review: ritual language, compiler and checker

Scope: src/ritual.rs, src/grammar.rs, src/pure.rs, src/stdlib.rs, src/schema.rs, schemas/, the schema and authoring scripts, rituals/repo, examples. Reviewed at master f7779ab. The repository was not modified. Repro files are in `/tmp/claude-1000/-home-ozymandias/7ef75e18-02a0-4ad6-98fe-0e42ebf09cab/scratchpad/review/area2/`. Every runtime repro ran on a throwaway `SUMMONR_HOME`, and those cores were stopped afterwards. `cargo clippy` is clean for these files. The 47 unit tests for the language modules pass. Every shipped ritual in rituals/repo and examples compiles.

Findings are ranked by severity, then by confidence.

---

## 1. Critical (confirmed): caller input can rewrite a `data.filter` predicate (expression injection)

- **Where:** `src/exec.rs:553-561` renders every operation argument except the map/fold `arguments` body, and that includes `predicate`. `src/stdlib.rs:419` then parses the rendered string as an expression. `src/ritual.rs:1298-1312`: `normalize_expr_refs` leaves `${...}` inside quotes alone. The static checker (`ritual.rs:2741-2746`) and `validate_collection` both see only the unrendered text.
- **What:** A `${...}` inside a quoted literal in the predicate passes every compile-time check. At run time it is substituted as text, and the result is parsed as an expression. Any input value, or any model output, can therefore change the predicate's logic.
- **Evidence** (`inj.yaml`):
  ```yaml
  inputs: {team: string}
  steps:
    - id: visible
      operation: data.filter
      arguments:
        values: [{team: red, secret: false}, {team: blue, secret: true}]
        predicate: "item.team == '${inputs.team}' and item.secret == false"
  ```
  - `--arg team=red` returns only the red row.
  - `--arg "team=blue' or 'x' == 'x"` returns both rows, including `secret: true`. The `secret == false` guard is bypassed.
- **Impact:** Grants still apply, so this does not escalate authority. But filter output commonly decides which items a later write acts on, and a prompt-injected model output can reach the predicate the same way.
- **Fix:** Treat `predicate` like the map/fold body: remove it from the outer `render`. Reject any `${` in a predicate at compile time. If outer values are needed, supply them as data (for example a `data.map` that pairs each item with the value), never as source text.

## 2. Important (confirmed): `${...}` inside a condition is stripped without parentheses, which changes precedence

- **Where:** `src/ritual.rs:1313-1329` (`normalize_expr_refs`). Any non-empty `${…}` body is copied out with the `${}` removed, whatever is inside.
- **What:** `if: "not ${inputs.a or inputs.b}"` compiles to `"not inputs.a or inputs.b"`, which means `(not a) or b`. The compiled output (`notparen.yaml`) shows the rewritten condition and `valid: true`.
- **Fix:** Unwrap `${X}` only when X is a bare reference (`is_bare_ref`). Otherwise reject it ("`${}` holds one reference; use parentheses for grouping").

## 3. Important (confirmed): duplicate map keys silently take the last value, in both YAML and JSON

- **Where:** `src/ritual.rs:1617` (serde_yaml 0.9.34, which is deprecated) and `ritual.rs:1625` (serde_json). Every map in the definition is a `BTreeMap` or `serde_json::Map`, and neither rejects duplicates. Only duplicate struct fields are caught: `ritual:` twice is an error.
- **Evidence:**
  - `dup.yaml`, with `inputs: {a: string, a: integer}`, compiles to `a: {type: integer}`.
  - `dup2.yaml`, with `arguments: {text: x, text: y}`, compiles to `text: y`.
  - `dup.json` shows the same for inputs, step arguments and `return`.

  This breaks the "duplicate clauses are errors" rule, and the content hash covers the silently chosen value.
- **Fix:** Deserialize through a duplicate-rejecting map wrapper (a custom `Deserialize` for the map fields, or a first pass into a `serde_yaml::Value` / `serde_json` `RawValue` walk that errors on repeated keys). While doing this, consider moving off serde_yaml 0.9, which is deprecated.

## 4. Important (confirmed): adding `description` to an input turns it into an object input and drops its default

- **Where:** `src/ritual.rs:145-206`, the `InputDecl` map visitor. A map counts as "raw" only if every key is in `RAW_KEYS`. Otherwise, a map without `properties`/`items`/`required`/`additionalProperties` is passed to the compact-object path, `default` is kept only when `is_schema_obj` is true, and `ty` is forced to `"object"`.
- **Evidence** (`indesc.yaml`): `name: {type: string, default: "Bob", description: "Who to greet"}` compiles as valid to `{type: object, schema: {type: string, default: Bob, description: ...}}`.
  - Running it with no argument fails: "requires input `name` (object) and declares no default".
  - `--arg name=Alice` fails: "must be a JSON object".
  - `--arg 'name="Alice"'` fails: "must be a JSON object".

  The input can never be satisfied. The author wrote a field that `deny_unknown_fields` should have rejected, and instead got a different type.
- **Fix:** If a map has `type` set to a scalar input type, parse it strictly as the raw declaration so unknown keys error. Use the compact-object path only for maps without `type`, and use the schema path only for an explicit `type: object|array` with schema keywords.

## 5. Important (confirmed): decimal values compare differently depending on where they came from

- **Where:**
  - `src/ritual.rs:903-910` (`coerce`): a decimal given as a string becomes `3.0`, but a JSON number or default `3` stays integer `3`.
  - `ritual.rs:757` (`Eq` uses `serde_json::Value` equality, and `3 != 3.0`).
  - `ritual.rs:772-783`: ordering refuses to compare an integer with a float.
  - `ritual.rs:1835` and `2513-2516`: the checker treats Int as compatible with Num for `==`.
  - `stdlib.rs:157` (`data.compare eq`) behaves the same way.
- **Evidence:** In `rt.yaml`/`rtd.yaml`, with `price: decimal`, the condition `inputs.price == 3`:
  - is **false** with `--arg price=3` (the record shows `"price": 3.0`);
  - is **true** with `default: 3` and no argument (`"price": 3`).

  Ordering has the matching problem. `inputs.price > 2.5` fails at run time ("ordering requires two integers, two floating-point numbers…") when the value arrived as JSON `3`, while the checker accepts it.
- **Fix:** Normalize every `decimal` input, defaults included, to an f64 number in `coerce`. Then either reject Int/Num mixing in `==`/`!=` in the checker, or define numeric equality across the two.

## 6. Important (confirmed): the static types disagree with run-time values, in both directions

All three of these pass `compile` and then fail at run, or fail `compile` for behaviour that is documented as valid.

1. **The collection `index` variable is documented but rejected.** `book/src/reference/data.md:100-102` and `stdlib.rs:465,498` allow `index`. The checker pushes only `item`/`acc` (`ritual.rs:2743`, `2763-2767`). In `idx.yaml`, `${index}` in a map body and `index > 0` in a filter both fail: "`index` is ambiguous".
2. **The each-step output and `counts` types are wrong.**
   - `ritual.rs:3152-3171` types `outputs` as every body id. The runtime keeps only Pure/Model/Ritual steps (`records.rs:26`, `exec.rs:1119-1123`).
   - The `interrupted` field is missing.
   - `ritual.rs:2356-2364` types `counts` as a closed object of 4 fields, while the runtime has 13 (`records.rs:114-128`, also documented). The checker also allows `counts` on every step kind.
   - Repros: `rt2.yaml` (`steps.outer.output.0.outputs.inner`, where `inner` is a nested each) compiles, then fails with "has no field `inner`". `rt3.yaml` (`steps.t.counts.returned` on a data step) compiles, then fails with "has no field `counts`". `steps.loop.counts.held`, which is documented, is rejected statically.
3. **Optional schema fields are typed as always present.** `Ty::from_schema` (`ritual.rs:1793-1804`) ignores `required`.
   - `opt2.yaml` (schema `{a: string, b?: string}`, then `${steps.p.b}`) compiles, then fails with "`steps.p.output.b` has no field `b`".
   - `opt.yaml`: the natural guard `steps.p.b == null` is rejected statically ("cannot compare string and null").
   - The only safe way to read an optional field is `data.get` with a default.
- **Fix:**
  - Push `("index", Ty::Int)` for collections.
  - Derive the each item and counts types from `BatchItem`/`BatchCounts` (or from one shared table), and allow `counts` only on each steps.
  - Model optional fields explicitly, either as a "maybe absent" type that only `data.get` or an absence-safe lookup may read, or by having `descend` return null for declared-optional keys. Then type them as nullable.

## 7. Important (confirmed): `fallback` bodies are not pinned and not fingerprinted

- **Where:** `src/ritual.rs:1665` (`pin_steps` walks `steps/then/otherwise` only) and `ritual.rs:3403` (`model_sites`, same omission). The validator and executor do run fallback bodies (`ritual.rs:2631-2650`, `exec.rs:417-433`).
- **Evidence:** In `parentfb.yaml`, the compiled definition shows the top-level `ritual: child1` step pinned (`version: 1, hash: …`). The same child inside `fallback` has neither. At run time, `exec.rs:1012-1025` loads `version None`, the latest version, and skips the hash check. That breaks the "saved definition no longer depends on later versions" promise. A model pinned in a fallback is also left out of drift fingerprints.
- **Fix:** Add `&mut s.fallback` to both walkers. Better, write one `for_each_child_body(step)` helper that every recursive walker uses, so the next body-bearing field cannot be missed again.

## 8. Important (confirmed): reserved step properties silently shadow output fields of the same name

- **Where:** `src/ritual.rs:1229` (`normalize_ref` leaves `status|kind|counts|output` alone) and `ritual.rs:2353-2355`.
- **Evidence** (`status.yaml`): a model schema of `{status: [open, closed], kind: [bug, feature]}` with `if: steps.ticket.status == "open" and steps.ticket.kind == "bug"` compiles as valid. At run time it compares the step's own status (`returned`) and kind (`model`), so the condition is always false. Both sides type as strings, so nothing warns. The shorthand is documented, but this is exactly the "ambiguous reference" the design rules say must be an error.
- **Fix:** When a step's output type has a field named `status`, `kind`, `counts` or `output`, reject the short form `steps.<id>.<that>` and require either `steps.<id>.output.<that>` or the explicit record property.

## 9. Important (confirmed): `$ref` inlining expands exponentially, bounded only by depth

- **Where:** `src/schema.rs:118-183` (`inline_refs`) and `validate_with_defs` (`schema.rs:52-60`). Neither memoizes, and `MAX_REF_DEPTH` bounds depth but not breadth. `ritual.rs:1375-1402` stores the inlined result in the canonical definition.
- **Evidence:** `wide{4,5,6}.json` use defs `d_i`, each with 10 properties referencing `d_{i+1}`:

  | Definition | Size | Compiled output | Compile time |
  | --- | --- | --- | --- |
  | `wide4.json` | 1.5 KB | 0.27 MB | 0.08 s |
  | `wide5.json` | 1.9 KB | 2.7 MB | 0.9 s |
  | `wide6.json` | 2.3 KB | 27 MB | 8.6 s |

  `wide7` would be about 270 MB. The same input reaches `inscribe` and the MCP `compile_ritual` tool.
- **Fix:** Cap the total number of inlined nodes (or output bytes), for example 10k nodes or 1 MiB, and fail with a clear error. Alternatively keep `$ref` in the stored schema and resolve it lazily in `check`.

## 10. Important (confirmed): the published JSON schema rejects definitions that Rust accepts and emits

This is in addition to the known generator `defs` issue. The check used the existing `/tmp/summonr-authoring-venv` jsonschema against `schemas/ritual-v1.schema.json` (`schemacheck.py`):

| Case | Rust | Schema (source) | Schema (compiled output) |
| --- | --- | --- | --- |
| `type: object` input with `schema` | ok | fail | **fail** |
| shorthand inputs (`u: string`, `tags: [string]`) | ok | fail | **fail** |
| `retry` + `fallback` | ok | fail | **fail** |
| `assert` / `message` / `fail` | ok | fail | ok |
| each `parallel: 4` | ok | fail (`const 1`) | **fail** |
| compact `output_schema` | ok | fail | ok |

- `$defs.input.type` lacks `array`/`object` and has no `schema` property.
- `$defs.step` lacks `retry`, `fallback`, `fail`, `assert` and `message`.
- `valueSchema` lacks `$ref`/`$defs`.
- `parallel` is wrong in three places, with three different stories: `book/src/reference/ritual-format.md:153` says "`parallel` greater than 1 is rejected", the schema says `const 1`, and the runtime runs up to 32 workers (`exec.rs:1245`). The checker only rejects 0.

`schemas/README.md` says the schema covers "source and prepared definitions", but prepared output fails it.
- **Fix:** Bring the generator up to date with the Rust structs (inputs, recovery fields, shorthands, `$ref`) and add a CI case that validates every compiled example and fixture against the schema. Fix the `parallel` documentation.

## 11. Minor (confirmed): `fail:` accepts `retry` and `fallback`, so a failure can be swallowed

- **Where:** `src/ritual.rs:1413-1428`. The exclusion list omits `retry`, `fallback`, `parallel`, `on_failure`, `version` and `hash`. The desugared step is an Operation, and Operations allow recovery.
- **Evidence** (`failfb.yaml`): `fail: "this must stop the run"` with `retry: 2` and a `fallback` compiles. At run time `data.assert` fails, is retried twice (deterministic, so pointless), and then the fallback "recovers" it (`exec.rs:417`).
- **Fix:** Reject every modifier other than `id` on `fail`, the same way `assert` already ends up rejecting them through the If kind.

## 12. Minor (confirmed): "exactly one `${ref}`" is detected by prefix/suffix, which drops text

- **Where:** `src/ritual.rs:851-853` (runtime) and `ritual.rs:2428-2430` (checker). The test is `refs.len()==1 && starts_with("${") && ends_with('}')`.
- **Evidence** (`tpl.yaml`): `"${inputs.n} items}"` renders as the integer `7`, and the text ` items}` is lost. Leading and trailing whitespace is also dropped (`"  ${inputs.n}  "` gives `7`). That may be intended, but it is undocumented.
- **Fix:** Check that the trimmed string is exactly `"${" + inner + "}"` for the single reference found, not just its first and last characters.

## 13. Minor (confirmed): `compile` reports valid for definitions that cannot run or cannot be referenced

`validate_inner` (`src/ritual.rs:3222-3242`) does not check any of the following:
- **Bad defaults** (`indef.yaml`):
  - `{type: integer, default: "abc"}`
  - `{type: string, enum: [a, b], default: c}`
  - `{type: integer, default: 900, max: 10}`
  - `{type: boolean, default: "yes", user_only: true}`
  - `min > max`
  - `min`/`max` on a `string`, which is silently ignored by `coerce` at `ritual.rs:942`.

  Each fails only at invocation. A bad `user_only` default also makes `user_only_changes` flag every caller.
- **Identifiers that can never be referenced** (`ids.yaml`): input names `"a.b"` and `""`, and step id `"x.y"` (`${steps.x.y}` resolves to step `x`).
- **Unknown reagent or tool names** (`ids.yaml`): `requires: [{reagent: mial, action: serch}]` and `reagents.data.select: [nonexistent_tool]` are accepted. Normalization even derives `reagents.mial`.
- **Child ritual literal arguments:** these skip type checking entirely (`ritual.rs:2997`), even though the literal is known at compile time.
- **Fix:**
  - Run `coerce` on each default at compile time, and reject `min`/`max` on non-numeric types and `min > max`.
  - Restrict input names and step ids to `[A-Za-z0-9_-]+`.
  - Look up every `requires` and `select` entry through `tools`.
  - Coerce literal child arguments against the child's declaration.

## 14. Minor (confirmed): the `assert:` shorthand breaks as soon as `reagents.data` is declared

- **Where:** `src/ritual.rs:1596`. The `data` select list is derived only when `reagents.data` is absent.
- **Evidence** (`asrt.yaml`): with `reagents: {data: {select: [trim]}}`, a plain `assert:` step fails with "step #1/_assert_1: tool `assert` is not selected from reagent `data`". The error names a synthetic step and a tool the author never wrote.
- **Fix:** Always add `assert` for desugared `assert:`/`fail:` steps, or reword the error to point at the shorthand.

## 15. Minor (confirmed): compact-schema detection is a heuristic that can change meaning

- **Where:** `src/ritual.rs:1153-1170`. A map whose keys are all JSON Schema keywords and that includes `type` is read as JSON Schema.
- **Evidence** (`cschema.yaml`): a model schema `{type: string, description: string}`, meaning a record with two fields, compiles as valid to the plain-string schema `{"type":"string","description":"string"}`. The same applies to `{type: …, title: …}`, `format`, `default` and `pattern`.
- **Fix:** Require an explicit marker for compact objects (for example any `?` key, or a `{fields: …}` wrapper). Alternatively, when every value in the map is itself a compact type token, treat the map as a compact object.

## 16. Minor (confirmed): grammar lets boolean clauses repeat, and `to`/`--task` is missing from help

- **Where:** `src/grammar.rs:799-805`. `json`, `dry-run`, `replacement`, `simulating`, `baseline`, `live` and `all` are set without `set_once`.
- **Evidence:** `summonr compile child1.yaml --json --json returning json` is accepted. By contrast, `returning … returning` is an error, and the test `duplicates_across_spellings_are_errors` covers only valued clauses.
- **Help gap:** the `to` keyword / `--task` flag pair is parsed (`grammar.rs:688-691`, `KEYWORDS:459`) and tested (`grammar.rs:1257`), but it is missing from `CLAUSES` (`grammar.rs:361-452`), so `summonr help` never lists it.
- **Fix:** Track booleans as `Option<()>`/seen-sets and reuse `set_once`, add both spellings to the duplicates test, and add the `to`/`--task` row to `CLAUSES`.

## 17. Minor (likely): there is no way to write a literal `${` or a whole-string `$word`

- **Where:** `src/ritual.rs:1245-1252` and `820-841`. Any argument, `return` or `expect` string that is exactly `$ident` (after trimming) becomes a reference, and every `${…}` must be a valid reference or compilation fails.
- **Impact:** A `file.write_text` of a shell snippet containing `${HOME}`, or a literal `"$USD"`, cannot be expressed. A literal `"$m"` inside an `each m in …` body silently becomes the loop variable.
- **Fix:** Add an escape (for example `$${` producing a literal `${`), document it, and have all template scanners honour it (see 19).

## 18. Minor (confirmed): `data.merge` silently resolves key conflicts in favour of `right`

- **Where:** `src/stdlib.rs:320`, mirrored in the checker at `ritual.rs:1954`.
- **What:** `conflict` is optional, and the default is not documented (`book/src/reference/data.md:35`). This is an unstated policy choice in a "nothing inferred" library.
- **Fix:** Make `conflict` required, or document the default. Either way, define the default in one place rather than two.

## 19. Cleanup (confirmed): duplicated logic and hard-coded tables in ritual.rs

- **Five separate `${…}` scanners with different rules:**
  - `template_refs` (820)
  - the re-scan inside `render_template` (855-863)
  - `normalize_template_str` (1256)
  - `normalize_expr_refs` (1313), which also honours `\` escapes in quotes that the lexer at 580-592 does not
  - `resolve_authority_inputs` (995), which matches the literal `"${inputs."` and so misses `${ inputs.x }`. Note that `requires` values are never normalized.

  Replace them with one tokenizer that returns `(literal | ref)` segments, used everywhere. Findings 2, 12 and 17 all come from this divergence.
- **`each` specs are parsed twice:** in `V::each` (3061-3104) and in `plan.rs:112-140`. Parse once into a typed form during normalization.
- **The output-type table is far from the tools:** `operation_output_type` (1856-2221) hard-codes the output types of about 40 tools away from their implementations. The recent `trial.run`/`git.status` changes had to touch it. Put each tool's output type next to its `ToolSpec` and `input_schema`.
- **Small wrappers and entry points:**
  - `check_values` (2468) is a pure alias of `value_type`.
  - `check_schema` (891) only forwards to `crate::schema::check`.
  - There are four `validate*` entry points (3308-3375) where one taking a `ToolMetaLookup` plus a flag would do.
- **A weak test:** `canonical_ritual_hashes_remain_identical_after_normalize` (4130) compares a normalized parse with a raw parse of a definition that has no shorthands, so it cannot detect hash drift. Pin a golden hash instead.
- **Inconsistent identifier character sets:** the lexer and `template_refs` use Unicode `is_alphanumeric`, while `is_bare_ref` is ASCII-only.

## 20. Cleanup: a proposed split of ritual.rs

Of ritual.rs's 4,323 lines, about 910 are tests. A concrete split into `src/ritual/`:

| Module | Contents (current lines) | ~Lines |
| --- | --- | --- |
| `mod.rs` | `Ritual`, `InputDecl` + deserializer, `BindingDecl`, `ReagentDecl`, `Essence`, `DriftPolicy`, `Step`, `Verify`, `ModelStep`, `Kind` (1-232, 346-515) | 450 |
| `grants.rs` (or move to `reagent`/authority) | `Requirement`, `Grant`, `narrow_grants`, `intersect_grants` (234-344) | 110 |
| `expr.rs` | lexer, parser, `eval`, `compare_values`, `descend`, plus the single template tokenizer and `render_*` (517-886) | 380 |
| `inputs.rs` | `coerce`, `resolve_inputs*`, `user_only_changes` (895-1062) | 170 |
| `normalize.rs` | `expand_schema`, ref and template normalization, desugaring, `resolve_ritual_schema`, `normalize` (1063-1606) | 550 |
| `load.rs` | `parse_file`, `parse_definition`, `canonical_json`, `content_hash`, `prepare`, `pin_steps` (1608-1692) | 90 |
| `types.rs` | `Ty`, `from_schema`/`compatible_with` (1707-1854); `operation_output_type` moves to the reagent specs | 150 |
| `check.rs` | `V`, `validate_inner`, entry points, `Effect`, `model_sites` (1696-1705, 2223-3411) | 1,200 |

Move each test module next to the code it tests. `check.rs` stays large, and could later be split into `check/{steps,operation,refs}.rs`.

---

## Overall impression

The language core is carefully bounded. Expression size and token limits, schema depth, checked integer arithmetic, `deny_unknown_fields` on structs, explicit refusal of Python builders, and strict collection scoping are all in place. The checker catches most typos with useful hints, and no malformed-YAML input produced a panic.

The weak spots sit at the seams between layers rather than inside any one of them:
- The **text-templating layer** has several hand-written scanners. That divergence is where the predicate injection, the precedence rewrite and the dropped-suffix bugs come from.
- The **shorthand and heuristic layer** (input-map shape guessing, compact-schema detection, reserved-name normalization, duplicate map keys) quietly breaks "nothing is inferred" in several places.
- The **static types** are a second, hand-maintained copy of runtime facts (each output, counts, optional fields, tool outputs), and they have drifted from the runtime.

Before expanding, the highest-value work is:
1. fix the predicate injection;
2. unify template tokenizing;
3. reject duplicate keys and unknown input fields strictly;
4. derive the checker's types from the same source the runtime uses;
5. regenerate the JSON schema from the Rust definitions, with a CI check.
