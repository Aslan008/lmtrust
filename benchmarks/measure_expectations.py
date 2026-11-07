"""Measure whether --expectations helps the generator find a real defect.

Method (no hand-waving):
  1. Corpus = surviving mutants of a real, tested module. A survivor is a defect
     the existing suite provably does NOT catch, so a generated test that finds
     it has found something genuinely missing — not something already covered.
  2. Both arms run through the product code path, `generate_tests()`, on the same
     buggy source, with the same model, in the same process.
       arm A       : buggy source only
       arm A_expect: buggy source + project expectations (signatures, docstrings
                     and the project's own existing tests)
  3. Scoring is behavioural, not textual:
       DETECTED  = generated tests FAIL on the buggy module
                   AND           PASS on the original module
     A test that also fails on the original proves nothing (vacuous), and is
     counted as NOT DETECTED.

Usage:
    python .argent/measure_expectations.py [--module PATH] [--tests PATH]
                                           [--cases N] [--model NAME]
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lmtrust.analyze import Assumption  # noqa: E402
from lmtrust.expectations import collect_expectations  # noqa: E402
from lmtrust.generate import generate_tests  # noqa: E402
from lmtrust.map import BlindSpot  # noqa: E402
from lmtrust.mutation import Mutation, _apply, run_mutations  # noqa: E402

CACHE_DIR = ROOT / ".bench" / "llm_cache"


class AgyProvider:
    """LLMProvider backed by the local `agy --print` bridge, with a disk cache.

    The cache matters: a re-run after fixing the harness must not pay for the
    same prompts twice, and a cached answer keeps the two arms comparable.
    """

    def __init__(self, model: str = "", timeout: int = 600) -> None:
        self.model = model
        self.timeout = timeout
        self.calls = 0
        self.cache_hits = 0
        CACHE_DIR.mkdir(parents=True, exist_ok=True)

    # `agy` is an agent, not a completions endpoint: on a large prompt it may
    # try to inspect files or run pytest, and in print mode a refused tool
    # yields no output at all ("a tool required the 'command'").
    _GUARD = (
        "You are answering in a non-interactive print session. Do NOT use any "
        "tools: no shell, no file reads, no file writes. Everything you need is "
        "in this message. Reply with the test code only.\n\n"
    )

    def _invoke(self, prompt: str, sandbox: bool) -> tuple[str, int, str]:
        cmd = ["agy", "-p", prompt]
        if sandbox:
            cmd.insert(1, "--sandbox")
        if self.model:
            cmd = [cmd[0], "--model", self.model, *cmd[1:]]
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=self.timeout, check=False
        )
        return (result.stdout or "").strip(), result.returncode, (result.stderr or "")

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        key = hashlib.sha1(
            f"{self.model}\x00{system_prompt}\x00{user_prompt}".encode()
        ).hexdigest()
        cached = CACHE_DIR / f"{key}.txt"
        if cached.exists():
            self.cache_hits += 1
            return cached.read_text(encoding="utf-8")

        prompt = f"{self._GUARD}{system_prompt}\n\n{user_prompt}"
        text, rc, err = self._invoke(prompt, sandbox=True)
        self.calls += 1
        if not text:
            # One retry, outside the sandbox, with the same no-tools directive.
            text, rc, err = self._invoke(prompt, sandbox=False)
            self.calls += 1
        if not text:
            raise RuntimeError(f"agy returned no output (rc={rc}): {err[:300]}")
        cached.write_text(text, encoding="utf-8")
        return text


def function_at_line(source: str, line: int) -> tuple[str, int] | None:
    """Return (function name, first line of its body) containing *line*."""
    tree = ast.parse(source)
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno)
            if node.lineno <= line <= end:
                if best is None or node.lineno >= best[1]:
                    best = (node.name, node.lineno)
    return best


def make_blind_spot(name: str, line: int) -> BlindSpot:
    return BlindSpot(
        assumption=Assumption(
            type="behaviour",
            function=name,
            line=line,
            description=f"the contract of {name}() may be violated",
            violation="a value outside the documented range or an inverted branch",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        ),
        covered=False,
        suggested_test=f"call {name}() with an input at the boundary",
    )


def run_pytest(test_file: Path, cwd: Path, timeout: int = 180) -> tuple[int, str]:
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        # The module under test may import the package it belongs to.
        "PYTHONPATH": str(ROOT / "src"),
    }
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(test_file), "-q", "-p", "no:cacheprovider"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=env,
    )
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--module", default="src/lmtrust/polish.py")
    parser.add_argument("--tests", default="tests/test_polish.py")
    parser.add_argument("--cases", type=int, default=6)
    parser.add_argument("--model", default="")
    parser.add_argument("--output", default=".bench/expectations_measurement.json")
    parser.add_argument(
        "--survivors-json",
        default=".bench/expectations_survivors.json",
        help="Cache of surviving mutants, so the repo is never mutated twice.",
    )
    args = parser.parse_args()

    module_path = (ROOT / args.module).resolve()
    tests_path = (ROOT / args.tests).resolve()
    original_bytes = module_path.read_bytes()
    source = original_bytes.decode("utf-8-sig")

    print(f"module : {args.module}")
    print(f"tests  : {args.tests}")

    survivors_json = ROOT / args.survivors_json
    if survivors_json.exists():
        raw = json.loads(survivors_json.read_text(encoding="utf-8"))
        survivors = [
            Mutation(
                index=i,
                line=item["line"],
                column=item["column"],
                operator=item["operator"],
                original=item["original"],
                mutated=item["mutated"],
            )
            for i, item in enumerate(raw)
        ]
        print(f"\nstep 1 — survivors loaded from {args.survivors_json} ({len(survivors)})")
    else:
        print("\nstep 1 — finding defects the existing suite does not catch ...")
        report = run_mutations(module_path, [tests_path], timeout=300)
        if not report.ok:
            print(f"  mutation run failed: {report.error}")
            return 1
        survivors = report.survivors
        survivors_json.parent.mkdir(parents=True, exist_ok=True)
        survivors_json.write_text(
            json.dumps(
                [
                    {
                        "line": m.line,
                        "column": m.column,
                        "operator": m.operator,
                        "original": m.original,
                        "mutated": m.mutated,
                    }
                    for m in survivors
                ],
                indent=2,
            ),
            encoding="utf-8",
        )
        print(
            f"  {report.total} mutants, {report.killed} killed, "
            f"{len(survivors)} survived (cached to {args.survivors_json})"
        )

    # `return value -> None` is caught by any test that merely calls the
    # function, so it measures nothing about expectations. String constants are
    # excluded too: in this module they are mostly docstrings and format
    # fragments, and a test cannot reasonably pin those. What is left —
    # comparisons, boolean operators, arithmetic, numbers — is exactly where a
    # test can only pass or fail on whether the model understood the contract.
    def meaningful(mutant) -> bool:
        op = mutant.operator
        if op.startswith("return value"):
            return False
        if op.startswith("constant string"):
            return False
        return op.startswith(("compare", "binop", "bool", "constant"))

    cases = [
        m for m in survivors if meaningful(m) and function_at_line(source, m.line)
    ][: args.cases]
    print(f"  {len(cases)} usable case(s) selected (comparison/arithmetic/constant)")
    if not cases:
        print("  no usable survivors — nothing to measure")
        return 1

    expectations = collect_expectations(
        source,
        test_sources={str(tests_path): tests_path.read_text(encoding="utf-8-sig")},
        filename=args.module,
    )
    print(
        f"\nexpectations: {len(expectations.signatures)} signature(s), "
        f"{len(expectations.docstrings)} docstring(s), "
        f"{len(expectations.existing_tests)} existing test(s)"
    )

    provider = AgyProvider(model=args.model)
    results: list[dict] = []
    started = time.time()

    # Everything happens in a scratch directory. An earlier version mutated the
    # module in place and restored it in a `finally`; a hard kill skipped that
    # and left the repository's source mutated. Nothing here can touch the repo.
    workdir = Path(tempfile.mkdtemp(prefix="lmtrust_measure_"))
    under_test = workdir / f"{module_path.stem}_under_test.py"
    gen_test_path = workdir / "test_generated_arm.py"
    import_line = f"from {under_test.stem} import "

    try:
        for index, mutant in enumerate(cases, 1):
            target = function_at_line(source, mutant.line)
            assert target is not None
            name, _line = target
            buggy = _apply(source, mutant)
            if buggy is None:
                continue
            print(f"\ncase {index}/{len(cases)}: {mutant.label} in {name}()")
            print(f"  mutation: {mutant.original.strip()[:44]} -> {mutant.mutated.strip()[:44]}")

            record: dict = {
                "case": index,
                "mutant": mutant.label,
                "function": name,
                "original": mutant.original.strip(),
                "mutated": mutant.mutated.strip(),
                "arms": {},
            }

            for arm in ("A", "A_expect"):
                try:
                    generated = generate_tests(
                        [make_blind_spot(name, mutant.line)],
                        buggy,
                        provider=provider,
                        source_filename=under_test.name,
                        module_import=f"{import_line}{name}",
                        expectations=expectations if arm == "A_expect" else None,
                    )
                except Exception as exc:  # a failed arm is a data point, not a crash
                    record["arms"][arm] = {"error": str(exc)[:200], "detected": False}
                    print(f"  {arm:9} generation error: {str(exc)[:90]}")
                    continue

                gen_test_path.write_text(generated.code, encoding="utf-8")

                # On the buggy module: the generated tests should fail.
                under_test.write_text(buggy, encoding="utf-8")
                buggy_rc, buggy_out = run_pytest(gen_test_path, workdir)
                # On the original module: they should pass, or they prove nothing.
                under_test.write_text(source, encoding="utf-8")
                fixed_rc, _fixed_out = run_pytest(gen_test_path, workdir)

                detected = buggy_rc != 0 and fixed_rc == 0
                record["arms"][arm] = {
                    "test_count": generated.test_count,
                    "failed_on_buggy": buggy_rc != 0,
                    "passed_on_original": fixed_rc == 0,
                    "detected": detected,
                    "tail": buggy_out.strip().splitlines()[-1][:120] if buggy_out else "",
                }
                verdict = "DETECTED" if detected else (
                    "vacuous" if fixed_rc != 0 else "missed"
                )
                print(
                    f"  {arm:9} tests={generated.test_count:<3} "
                    f"buggy_rc={buggy_rc:<3} fixed_rc={fixed_rc:<3} -> {verdict}"
                )
            results.append(record)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    def tally(arm: str) -> tuple[int, int]:
        hits = sum(
            1 for r in results if r["arms"].get(arm, {}).get("detected") is True
        )
        return hits, len(results)

    print("\n" + "=" * 62)
    hits_a, total = tally("A")
    hits_e, _ = tally("A_expect")
    print(f"  detected: A {hits_a}/{total}   A_expect {hits_e}/{total}")
    print(f"  model calls: {provider.calls} (cache hits {provider.cache_hits})")
    print(f"  elapsed: {int(time.time() - started)}s")
    print("=" * 62)

    payload = {
        "module": args.module,
        "tests": args.tests,
        "corpus": "surviving mutants (defects the existing suite does not catch)",
        "model": args.model or "agy default",
        "detected": {
            "A": [tally("A")[0], total],
            "A_expect": [tally("A_expect")[0], total],
        },
        "model_calls": provider.calls,
        "cache_hits": provider.cache_hits,
        "cases": results,
    }
    out_path = ROOT / args.output
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nwritten: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
