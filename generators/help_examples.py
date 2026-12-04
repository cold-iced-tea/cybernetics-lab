"""Label Summonr help examples and their mutations by running the CLI.

Usage: help_examples.py SUMMONR_REPO OUT.jsonl
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile


VERSION = 1
QUESTION = "Is this a valid Summonr command? "
EXAMPLE_BLOCK = re.compile(r'examples:\s*&\[((?:[^"\]]|"[^"\\]*(?:\\.[^"\\]*)*")*)\]', re.S)
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')

# These command families require a subcommand before any target.
SUBCOMMANDS = {
    "agent", "approval", "core", "familiar", "petition", "proposal", "reconcile",
    "rituals", "session",
}
# These flags take an operand in the examples even when omitted from CLAUSES.
GLOBAL_OPERANDS = {"--home", "--name"}


def home_overrides(argv):
    for index, token in enumerate(argv):
        if token == "--home" and index + 1 < len(argv):
            yield argv[index + 1]
        elif token.startswith("--home="):
            yield token.removeprefix("--home=")


@contextmanager
def isolated(binary, argv):
    with tempfile.TemporaryDirectory(prefix="summonr-help-") as directory:
        home = Path(directory)
        overrides = set()
        for value in home_overrides(argv):
            if not value or value.startswith("-"):
                continue
            path = (home / value).resolve()
            if not path.is_relative_to(home):
                raise ValueError(f"help example selects a home outside the temporary directory: {value}")
            overrides.add(path)
        env = dict(os.environ, SUMMONR_HOME=directory)

        def run(args, *, timeout=20):
            return subprocess.run([binary, *args], cwd=home, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)

        try:
            yield run
        finally:
            for path in sorted(overrides - {home}):
                run(["--home", str(path), "core", "stop"], timeout=30)
            run(["core", "stop"], timeout=30)


def cli_data(binary, argv):
    with isolated(binary, argv) as run:
        try:
            result = run(argv)
            if result.returncode == 0:
                return json.loads(result.stdout).get("data")
        except (subprocess.TimeoutExpired, ValueError):
            return None
    return None


def help_examples(binary, source):
    top = cli_data(binary, ["help", "--json"]) or {}
    from_source = [json.loads(literal) for block in EXAMPLE_BLOCK.findall(source)
                   for literal in STRING.findall(block)]
    if "examples" in top:
        examples = top["examples"]
    else:
        examples = []
        for command in top.get("commands", []):
            descriptor = cli_data(binary, ["help", command["ritual"], "--json"]) or {}
            examples.extend(descriptor.get("examples", []))
    # A binary from an earlier build may have a different set of help examples.
    # The input hash always identifies the examples in the current source.
    if Counter(examples) != Counter(from_source):
        examples = from_source
    return examples, top.get("clauses", [])


def clause_forms(rows):
    """Map clause spellings to their fixed prefix and example operand count."""
    forms = {}
    for row in rows:
        words = row["keyword"].split()
        flags = row["flag"].split()
        if not flags[0].startswith("--") or words[:2] == ["on", "under=DIR"]:
            continue
        if words[0] == "then":
            prefix, operands = ("then", "return"), 0
        elif words[0] == "returning":
            prefix, operands = ("returning", "json"), 0
        else:
            prefix = (words[0],)
            operands = int(len(words) > 1)
        forms[prefix] = (flags[0], operands)
    return forms


def clause_spans(argv, verb_at, forms):
    flags = {flag: operands for flag, operands in forms.values()}
    spans = []
    index = verb_at + 1
    if argv[verb_at] in SUBCOMMANDS and index < len(argv) and not argv[index].startswith("--"):
        index += 1
    while index < len(argv):
        token = argv[index]
        if token.startswith("--"):
            width = 1
            if "=" not in token and (flags.get(token) or token in GLOBAL_OPERANDS):
                width += 1
            spans.append((index, min(index + width, len(argv)), None))
            index += width
            continue
        for prefix, (flag, operands) in forms.items():
            end = index + len(prefix)
            if tuple(argv[index:end]) != prefix:
                continue
            end = min(end + operands, len(argv))
            values_at = index + len(prefix)
            if prefix in (("at",), ("given",), ("reading",)):
                # These keywords accept consecutive bindings. Each binding
                # takes its own flag in the flag spelling.
                while end < len(argv) and "=" in argv[end] and not argv[end].startswith("--"):
                    end += 1
                replacement = [token for value in argv[values_at:end] for token in (flag, value)]
            else:
                replacement = [flag, *argv[values_at:end]]
            if prefix == ("then", "return") and argv[end:end + 1] == ["json"]:
                end += 1
                replacement.append("--json")
            spans.append((index, end, replacement))
            index = end
            break
        else:
            index += 1
    return spans


def mutations(argv, forms):
    verb_at = 0
    while argv[verb_at].startswith("--home"):
        verb_at += 2 if argv[verb_at] == "--home" else 1
    spans = clause_spans(argv, verb_at, forms)
    verb = argv[verb_at]
    positionals = [i for i in range(verb_at + 1, len(argv))
                   if not any(start <= i < end for start, end, _ in spans)]
    operand = next((end - 1 for start, end, _ in spans if end - start > 1
                    and argv[start].startswith("--")), None)
    index = (positionals[-1] if verb in SUBCOMMANDS else positionals[0]) if positionals else operand
    if index is not None:
        yield "drop-argument", argv[:index] + argv[index + 1:]
    for start, end, replacement in spans:
        if replacement is not None:
            yield "keyword-to-flag", argv[:start] + replacement + argv[end:]
            break
    yield "unknown-clause", argv + ["--help-cases-unknown"]

    # Repeat a whole clause, including its operand. For bare examples, introduce
    # the common JSON clause twice so there is still a duplicate test.
    if spans:
        start, end, _ = spans[-1]
        yield "repeat-clause", argv[:end] + argv[start:end] + argv[end:]
    else:
        yield "repeat-clause", argv + ["--json", "--json"]

    yield "unexpected-positional", argv + ["help-cases-extra"]


def label(binary, case):
    with isolated(binary, case["command"]) as run:
        try:
            exit_code = run(case["command"]).returncode
        except subprocess.TimeoutExpired:
            return None
    return dict(case, answer="invalid" if exit_code == 2 else "valid")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    repo = args.repo.resolve()
    binary = repo / "target/debug/summonr"
    source = (repo / "src/cli/help.rs").read_bytes()
    sha = hashlib.sha256(source).hexdigest()
    examples, clauses = help_examples(binary, source.decode())
    if not clauses:
        grammar = (repo / "src/grammar.rs").read_text().split("pub const CLAUSES:", 1)[1]
        clauses = [dict(keyword=kw, flag=flag) for kw, flag in
                   re.findall(r'\(\s*"([^"]+)",\s*"([^"]+)",', grammar.split("];", 1)[0])]
    forms = clause_forms(clauses)
    candidates = []
    for number, example in enumerate(examples, 1):
        executable, *argv = shlex.split(example)
        if executable != "summonr" or not argv:
            raise ValueError(f"expected a Summonr example: {example!r}")
        for mutation, command in [(None, argv), *mutations(argv, forms)]:
            family = "help-valid" if mutation is None else "help-mutant"
            candidates.append(dict(
                id=f"{family}:{number:03d}:{mutation or 'example'}", family=family,
                question=QUESTION + shlex.join(["summonr", *command]),
                command=command, mutation=mutation, source_sha256=sha,
                generator_version=VERSION,
            ))
    with ThreadPoolExecutor(max_workers=8) as workers:
        cases = [case for case in workers.map(lambda case: label(binary, case), candidates)
                 if case is not None]
    if len(cases) < 150:
        raise RuntimeError(f"only {len(cases)} cases survived")
    args.output.write_text("".join(json.dumps(case) + "\n" for case in cases))
    print(f"{len(cases)} cases, {len(candidates) - len(cases)} timed out")
    print(dict(Counter((case["family"], case["answer"]) for case in cases)))


if __name__ == "__main__":
    main()
