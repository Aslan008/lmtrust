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
- **`benchmarks/scan_external.py`** measures the noise rate on code the rules
  were never written against (installed third-party packages, or any directory).
  Vendored trees are skipped, and findings are reported by severity — the HIGH
  count is the number that matters, not the total.
- **`benchmarks/bugsinpy_eval.py`** measures the offline heuristics against real,
  already-fixed bugs from BugsInPy: for each bug it audits the file as it was
  *before* the fix and asks whether a finding lands on a line the fix touched.
  The answer over 53 bugs in 7 projects is **0 localised** (2 within 3 lines,
  114 findings, none on a fixed line). The offline audit is a linter, not a bug
  finder, and the benchmarks now say so with numbers.
- **`tests/test_bugsinpy_eval.py`** pins the patch parser that produces that
  verdict, including an end-to-end case where a finding must land on the fixed
  line — so a 0 % cannot come from a comparison that never fires.
- **`lmtrust gate <path>`** fails a build on quality thresholds: minimum line
  coverage, maximum HIGH-severity findings, minimum mutation score. Exit code is
  0 or 1, so it drops straight into CI. Coverage over a directory runs the suite
  once and reads every file from a single report, not once per file.
- **Optional xray runtime profiling** (`lmtrust/xray/`, vendored from
  `Hray/xray-proto`). `lmtrust xray <script>` profiles CPU, waiting, memory and
  per-line hotspots and writes a self-contained HTML report plus JSON.
  `lmtrust run --xray` adds a profile to the pipeline; `lmtrust run --full`
  profiles only a runnable entry point whose analysis mentions performance
  (direction D9) or whose source contains a hot-loop/allocation pattern.
  Nothing launches implicitly: a plain `run` never touches xray. The bridge
  keeps xray out of the LMTrust process (child interpreter, `atexit` isolation)
  and requires Python 3.12+ only for Python targets, preserving LMTrust's 3.10
  floor. Compact hotspots are embedded in the markdown/JSON pipeline report.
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
  project's own suite, where `assert` is the primary idiom. It also no longer
  fires on internal invariants — only when it validates a parameter, which is
  the case where its disappearance under `-O` actually matters. Measured on
  third-party code the old behaviour produced 635 findings in 219k lines.
- TODO/XXX/FIXME/HACK markers are opt-in (`include_markers=True`). They are not
  defects and added 115 findings to the noise floor on real code.
- Severities aligned with Bandit so the numbers mean something: `eval`/`exec`/
  `compile` are MEDIUM (`B102`/`B307`), `except ...: pass` is LOW
  (`try_except_pass`). The latter is the most common finding on real code (625
  of 718 on one production codebase) and is usually deliberate cleanup; at
  MEDIUM it drowned out the 22 `os.system` findings that do matter.
- Scanning a deeply nested generated file (sympy's `resolvent_lookup.py`) raised
  `RecursionError` and aborted the whole audit. The file is now reported as
  "File too deeply nested to analyse" so it is visibly unanalysed rather than
  counted as clean.
- `scan_external.py` no longer walks into virtualenvs, and the skip check is
  relative to the scan root — testing absolute path parts silently skipped every
  file of an installed package, whose root sits under `site-packages`.
- **Generated tests are now oracles, not probes.** The generation prompts told
  the model to "VIOLATE each assumption" and warned that tests were "EXPECTED TO
  FAIL". Measured on a real bug, five of six generated tests then failed on the
  *fixed* code as well: a bare call with no assertion cannot tell a working guard
  from a bug. Every prompt (Python, C#, Rust, C++) now demands the test assert
  the outcome the code is supposed to produce, forbids a bare call, and forbids
  `pytest.raises`/`Assert.Throws`/`#[should_panic]` naming an accidental
  implementation error such as `NameError` — that shape locks a bug in as if it
  were correct behaviour.
- Unused imports and dead locals across `audit`, `cache`, `cli`, `generate`,
  `heal`, `polish`, `verify` and `profiles`.

### Removed

- `argent_tests/`, `argent_deep_tests/` (test stubs importing modules that do
  not exist) and the stray `demo_cache.py`.

## [0.5.2] — last version published to PyPI

Earlier release; see the git history of this repository.
