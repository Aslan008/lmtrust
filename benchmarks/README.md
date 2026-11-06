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

## Current numbers

Corpus (24 cases, 7 clean controls):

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
   defects are found **before** the fix.
2. Report the false-positive rate on a large codebase the rules were not written
   against.
3. Compare against baselines (mutation testing, coverage-guided fuzzing,
   hypothesis) on the same defects.

Until then, treat precision/recall here as "the rules do what they claim", not
"the tool finds real bugs".
