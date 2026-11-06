# Benchmarks

Measures the **offline heuristic audit** (`lmtrust audit --offline`, also used as
the automatic fallback when no LLM credentials are configured). The LLM audit is
not measured here: it needs an endpoint and its output is not reproducible
across runs, so any number would be a snapshot of one model on one day.

## What is measured

`corpus.py` holds a ground-truth set: each snippet is paired with the findings
that should be reported.

* an expected finding that **is** reported → true positive
* an expected finding that is **not** reported → false negative
* anything reported that was **not** expected → false positive
* `clean=True` entries are the false-positive control group: they contain no
  defect the tool claims to detect, so every finding on them is noise

Run it:

```bash
python benchmarks/run_benchmark.py
python benchmarks/run_benchmark.py --min-recall 0.9 --max-clean-findings 0
python benchmarks/run_benchmark.py --scan src/lmtrust    # noise on real code
```

The exit code is non-zero when a gate is violated, so it runs in CI and in the
test suite (`tests/test_benchmark_corpus.py`).

## Noise on code the rules were not written against

The corpus above cannot tell you whether the rules are usable on ordinary,
correct code. `scan_external.py` measures exactly that:

```bash
python benchmarks/scan_external.py                     # installed third-party packages
python benchmarks/scan_external.py --path <dir> --exclude scratch
```

| target | lines | findings | per KLOC | HIGH | MEDIUM | LOW |
|---|---|---|---|---|---|---|
| 7 third-party packages (click, coverage, hypothesis, pluggy, packaging, requests, pygments) | 219 369 | 428 | 1.95 | 2 | 279 | 147 |
| a 333k-line production codebase (LMTrust's own caller) | 333 164 | 718 | 2.16 | 36 | 57 | 625 |

Before these measurements the same scan produced **4.23 per KLOC** (929 findings).
What changed, and why:

* `assert` used as a runtime guard is only reported when it validates a
  *parameter*. Firing on internal invariants (`assert self._value >= 0`) produced
  635 findings on 219k lines — 2.9 per KLOC of noise.
* TODO/XXX/FIXME/HACK markers are opt-in (`include_markers=True`). They are not
  defects and contributed 115 findings.
* `os.system('ls -la')` with a fixed literal argument is no longer reported:
  there is nothing to inject into.
* `eval`/`exec`/`compile` dropped from HIGH to MEDIUM, matching Bandit
  (B102/B307); a coverage tool legitimately compiles and executes code.
* `except ...: pass` dropped from MEDIUM to LOW, matching Bandit's
  `try_except_pass`. It is the single most common finding on real code (625 of
  718 on the large codebase) and is usually deliberate best-effort cleanup.

Read the HIGH column: on third-party code it is 2 findings in 219k lines. On the
production codebase the 36 HIGH findings are worth a human look — 22 of them are
`os.system` with a constructed command.

## Current numbers

Corpus (31 cases, 11 clean controls):

| metric | value |
|---|---|
| true positives | 18 |
| false positives | 0 |
| false negatives | 0 |
| precision | 1.000 |
| recall | 1.000 |

Real code (`--scan src/lmtrust`, 26 files / 10265 lines):

| metric | value |
|---|---|
| findings | 7 |
| findings per KLOC | 0.68 |
| distinct rules fired | 1 (`Exception silently swallowed by 'pass'`) |

## Read these numbers carefully

**Precision 1.000 does not mean the tool is always right.** The corpus was
written by the same people who wrote the rules, to exercise those rules. It
measures that the rules work and keep working — a regression gate. It is not
evidence about real code.

The honest signals are the two secondary ones:

* **The control group.** Precision on `clean=True` entries is the number that
  matters most, because a tool with false positives gets switched off. It is
  currently 0 findings on 7 clean files, and that is what the CI gate pins.
* **The real-code scan.** 0.68 findings per KLOC on the project's own source
  means the rules are quiet rather than trigger-happy. All 7 hits are the same
  rule — `except OSError: pass` inside cleanup code, which is usually
  intentional. That is why the rule is classified as a `CODE_SMELL`, not a bug.

## What would make this evidence of quality

Not more rules, but an independent corpus:

1. Run against real bug datasets (Defects4J, BugsInPy) and report how many known
   defects are found **before** the fix. Not done yet: `soarsmu/BugsInPy` is
   reachable and its per-bug `bug_patch.txt` gives the ground-truth line range,
   but the run was not completed.
2. ~~Report the false-positive rate on a large codebase the rules were not
   written against.~~ Done — see "Noise on code the rules were not written
   against" above.
3. Compare against baselines (mutation testing, coverage-guided fuzzing,
   hypothesis) on the same defects.

Until item 1 exists, treat precision/recall here as "the rules do what they
claim" and the noise rate as "they will not drown you". Neither is evidence that
the tool finds real bugs.
