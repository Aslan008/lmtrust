# Contributing

## Setup

```bash
git clone https://github.com/Aslan008/lmtrust
cd lmtrust
pip install -e ".[dev,analyze,prove]"
```

`dev` brings pytest, coverage, ruff, mypy and the mutation tools; `analyze` the
OpenAI client; `prove` Z3.

## The gates

Everything below runs in CI and is expected to pass locally before you open a
pull request. They are not advisory.

```bash
pytest tests -q --cov            # 1666 tests, coverage floor 85% (fails below)
ruff check src/lmtrust           # rule set is pinned in pyproject.toml
mypy                             # 26 modules, zero errors
python benchmarks/run_benchmark.py --min-precision 0.9 --min-recall 0.9 --max-clean-findings 0
```

The coverage floor lives in `[tool.coverage.report] fail_under`. If you add code
that cannot reasonably be covered, raise the omission in `pyproject.toml` and
say why in the pull request — do not lower the floor.

## Conventions

**Types are not optional.** `src/lmtrust` is fully annotated and checked. Do not
reach for `object` to dodge an import cycle: use a `TYPE_CHECKING` block, or
move the shared structure to a dependency-free module. Two defects came from
annotating a parameter as `object` and from copying a dataclass instead of
importing it.

**Do not duplicate a data structure.** If two modules need the same record, one
of them imports it. Duplicates drift, and the drift is invisible until a caller
reads a field that only one copy has.

**Claims in the docs must be true.** If a feature needs an API key, a solver, or
a tool on `PATH`, the README says so and the CLI says so before it fails at
something unrelated. Do not describe a feature as available when it is
conditional.

**A verifier must never overstate.** `prove` reports `PROVEN (UNSAT)` only after
the backend passes `smt_solver.self_test()`. If you touch the solver or the
backend, keep the canaries meaningful — they exist because Z3's comparison
operators are signed, which silently turns `0 <= v <= 255` into an empty range
and every query into a vacuous proof.

## Adding a heuristic

1. Add the check to `lmtrust/heuristics.py`, keep `DiagnosticFinding` fully
   populated (kind, severity, layer, direction, PoC).
2. Add a case to `benchmarks/corpus.py` with its expected title, and a genuinely
   clean snippet that must produce **nothing** — the control group is what keeps
   the tool from being switched off for noise.
3. Add unit tests in `tests/test_heuristics.py`.
4. Prefer conservative rules. A missing finding is a miss; a false positive
   costs the tool its place in CI.

## Tests

`tests/` holds unit and dogfood tests. `benchmarks/` holds accuracy
measurements — different question, different directory. If you trim the test
suite, do not trim the false-positive controls.

## Security

Do not open a public issue for a vulnerability: see [SECURITY.md](SECURITY.md).
