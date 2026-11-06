# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.7.0] — unreleased

This version is not on PyPI yet; `pip install lmtrust` currently resolves to
0.5.2, which predates everything below.

### Added

- **Offline audit.** `lmtrust audit` no longer exits with
  `OPENAI_API_KEY not set`. Without credentials it runs a conservative static
  AST analysis (`lmtrust/heuristics.py`): division by a literal zero, mutable
  default arguments, bare `except`, exceptions swallowed by `pass`, identity
  compared with `==`, unreachable statements, `assert` used as a guard,
  `while True` without an exit, inconsistent returns, and dynamic execution /
  shell injection / unsafe deserialisation. `--offline` forces that path.
- **Z3 as the default `prove` backend** (`pip install lmtrust[prove]`). A custom
  CDCL engine can still be selected through `LMTRUST_SMT_PATH`.
- **Backend self-test.** `prove` runs known-answer canaries before reporting a
  result and exits without printing anything if the backend disagrees, so a
  solver with wrong semantics cannot fabricate proofs.
- **`--trust-specs`.** `prove` imports the spec files it discovers; that is
  arbitrary code execution, so it now requires explicit opt-in (or
  `LMTRUST_TRUST_SPECS=1`).
- **`benchmarks/`** with a ground-truth corpus, a precision/recall runner, a
  false-positive control group and a findings-per-KLOC scan of real code.
- **`lmtrust measure`** reports line coverage *and* mutation score together and
  diagnoses the gap between them ("coverage without assertions"). A single axis
  hides half of the tool's own weakness.
- **Mutation-guided iteration** (`feedback.py`): surviving mutants are fed back
  into the next generation round, and the kill score before/after is reported,
  so the gain is measured rather than claimed.
- **Per-chunk generation** (`chunking.py`) for large modules, keeping a class
  whole so its methods never lose the `self` state they share.
- **One-level interprocedural taint analysis** (`taint.py`): external input
  followed through assignments, f-strings and one function boundary to a sink.
- **SECURITY.md**, **CONTRIBUTING.md**, **CHANGELOG.md**.

### Changed

- `smt_solver._get_smt_paths()` resolves only `LMTRUST_SMT_PATH` (a
  `os.pathsep`-separated list). The hardcoded `~/Desktop/P = PN` fallback is
  gone: `prove` used to work only on the author's machine.
- Package version and project URL have a single source of truth
  (`lmtrust/_meta.py`), enforced by a test. SARIF output previously advertised
  version `0.4.0` and a different GitHub organisation than `pyproject.toml`.
- `scaffold.py`, `diff.py`, `coverage.py` and `generate.py` annotate
  `profile` as `LanguageProfile | None` instead of `object | None`.
- `sandbox.PytestResult` / `PytestError` are now aliases of
  `profile.TestRunResult` / `TestError` rather than duplicate classes.
- CI: new lint job (ruff + mypy), Python 3.10–3.14 on Linux plus one Windows
  job, a coverage floor of 85%, a heuristic accuracy gate, and a build job that
  runs `twine check` and installs the built wheel.

### Fixed

- `scaffold.FunctionInfo` was a copy of `profile.FunctionInfo` missing
  `is_async`, so `ScaffoldResult.functions` held a different class depending on
  whether a language profile was passed. The duplicate is gone and `is_async`
  is now populated.
- The heuristic audit reported `TODO`/`FIXME` markers found inside string
  literals — every file that merely mentioned one, including the tool's own
  regex, was reported as unfinished work.
- `os.system('ls -la')` with a fixed literal argument is no longer reported:
  there is nothing to inject into, and that false positive is what gets a
  scanner switched off. Found by the benchmark's clean control.
- `verify_integer_bounds` rejects a range that does not fit the declared
  bit-width, and any negative lower bound. Previously both silently changed the
  question — a truncated range, or the empty set, which makes every query
  vacuously `UNSAT` and prints "proven" for something never proved.
- The `assert` rule is exempt in test files: it fired 3119 times on this
  project's own suite, where `assert` is the primary idiom.
- Unused imports and dead locals across `audit`, `cache`, `cli`, `generate`,
  `heal`, `polish`, `verify` and `profiles`.

### Removed

- `argent_tests/`, `argent_deep_tests/` (test stubs importing modules that do
  not exist) and the stray `demo_cache.py`.

## [0.5.2] — last version published to PyPI

Earlier release; see the git history of this repository.
