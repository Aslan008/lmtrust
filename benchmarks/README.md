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

## Real bugs: does it point at the defect?

`bugsinpy_eval.py` takes BugsInPy — real, already-fixed bugs from real projects —
and for each one fetches the file **as it was before the fix**, audits it, and
asks whether any finding lands on a line the fix touched.

```bash
python benchmarks/bugsinpy_eval.py --projects PySnooper httpie luigi black sanic scrapy
```

| measure | result |
|---|---|
| bugs evaluated | 53 (7 projects, no skipped bugs) |
| localised exactly | **0** |
| localised within 3 lines | 2 |
| findings on the buggy files | 114 |
| findings on a line the fix touched | **0** |
| localization rate | **0.0 %** |

This is the decisive result, and it is negative. The offline heuristics do not
find real bugs. They detect a fixed set of shapes — mutable defaults, swallowed
exceptions, `os.system`, taint into a sink — while actual defects in these
projects are logic errors in loops, conditions and edge cases that no pattern
matches.

The measurement itself is verified, not trusted: `tests/test_bugsinpy_eval.py`
pins the patch parser against a hand-checked diff and includes an end-to-end case
where a finding **must** land on the fixed line, so a 0 % cannot be produced by a
comparison that never fires.

What this means: treat `audit --offline` as a linter, not a bug finder. Its value
is that it is instant, free and has no false-positive problem on real code
(1.95 per KLOC, 2 HIGH in 219k lines — see below). The modes that could find real
defects are the semantic ones: `analyze`, `generate` and the mutation-guided loop
in `feedback.py`, and none of those is measured here because they need a model.

## Do generated tests reveal the bug? (`difftest.py`)

Localization asks whether a finding lands on the fixed line. This asks something
stronger and unambiguous: does a generated test **fail on the buggy code and pass
on the fixed code**? Such a test reveals the defect; nothing else does.

Every generated test is classified:

| class | meaning |
|---|---|
| **ORACLE** | fails on buggy, passes on fixed — reveals the defect |
| **ANTI-ORACLE** | passes on buggy, fails on fixed — enshrines the defect |
| **BROKEN** | fails on both — asserts nothing usable |
| **VACUOUS** | passes on both — does not touch the defect |

The 2x2 runs three arms in **one environment**, so the prompt effect and the
environment effect can be separated:

| arm | tests | ORACLE | ANTI | BROKEN | VACUOUS |
|---|---|---|---|---|---|
| A_legacy — old prompt | 28 | 1 | 3 | 19 (67.9 %) | 5 |
| A — current prompt | 29 | 1 | 2 | 16 (55.2 %) | 10 |
| B — naive prompt | 143 | 3 | 8 | 5 (3.5 %) | 121 |

**No difference here is statistically significant.** Fisher exact on the arm
that matters, A against A_legacy:

    BROKEN   19/28 vs 16/29   p = 0.417
    ORACLE    1/28 vs  1/29   p = 1.000
    VACUOUS   5/28 vs 10/29   p = 0.230
    ANTI      3/28 vs  2/29   p = 0.670

So the honest reading is not "the prompt bought 12.7 points". It is: **the
prompt changed the shape of the tests without changing their ability to find
the defect.** ORACLE stayed at exactly 1 in both arms.

What the prompt did do is real but weaker than it looks: it turned some
`BROKEN` tests (which fail on correct code too) into `VACUOUS` ones (which at
least pass on correct code). That is a validity gain, not a usefulness gain —
a vacuous test still does not touch the defect — and it is not significant
either.

The uncomfortable part, and the one worth keeping: across 200 generated tests in
7 real bugs, the pipeline produced **one** bug-revealing test. The naive prompt
produced three in 143. Neither is impressive, and the difference between them is
noise. The bottleneck is not test shape — that hypothesis was tested here and
falsified — but the model's inability to infer what the code is *supposed* to do
from the source alone.

Known limitation of the measurement itself: with one oracle in either arm, this
design could not detect even a large real effect. n is too small, because the
runnable bug pool is small (see below).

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

1. ~~Run against a real bug dataset and report how many known defects are found
   before the fix.~~ Done, and the answer is none — see "Real bugs" above. The
   remaining question is the same measurement for the semantic modes
   (`analyze`, `generate`, `feedback`), which needs a model and a budget.
2. ~~Report the false-positive rate on a large codebase the rules were not
   written against.~~ Done — see "Noise on code the rules were not written
   against" above.
3. Compare against baselines (mutation testing, coverage-guided fuzzing,
   hypothesis) on the same defects.

The three numbers together say what the offline audit is: precise on what it
does claim, quiet on real code, and blind to real bugs. It is a linter. Do not
read its clean output as "no defects".
