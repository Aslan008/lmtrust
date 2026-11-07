# Does `--expectations` help? Measured.

**Verdict: not supported.** Giving the generator the project's own expectations
did not make it find more defects in this measurement. It found fewer, and every
case where the two arms disagreed disagreed in favour of *not* passing
expectations. The sample is small enough that this is not proof of harm — but it
is proof that the feature's stated purpose is unproven.

## What was measured

| | |
|---|---|
| Arms | `A` = source only · `A_expect` = source + project expectations (signatures, docstrings, existing tests) |
| Model | `gemini-3.8-flash` via the local `agy` bridge, same model and settings for both arms |
| Code path | `lmtrust.generate.generate_tests()` — the product function, not a reimplementation |
| Corpus | 14 mutants that the project's existing suite **provably does not catch** |
| Modules | `src/lmtrust/polish.py` (6 cases), `src/lmtrust/audit.py` (8 cases) |
| Scoring | `DETECTED` = generated tests fail on the mutant **and** pass on the original module |

## Why this corpus

A *surviving mutant* is a defect the existing tests do not catch. That makes it
the right thing to measure against: if a generated test detects it, the test
found something genuinely missing. Scoring is behavioural rather than textual,
and a test that also fails on the original module is counted as **not detected**
because it proves nothing.

Mutations were filtered to comparisons, boolean operators, arithmetic and
numeric constants. `return value -> None` was excluded (any test that merely
calls the function catches it), as were string constants (in these modules they
are format fragments and headings, which a test cannot reasonably pin).

## Result

```
cases              14
A detected          9/14  (64%)
A_expect detected   6/14  (43%)

both detected        6
neither detected     5
A only               3
A_expect only        0
```

The three disagreements, all against expectations:

```
polish.py  bool or->and@L57       -> A
polish.py  constant number@L96    -> A
audit.py   bool or->and@L82       -> A
```

McNemar exact test on the discordant pairs (3 vs 0): two-sided p = 0.25. With
14 cases the result is **not statistically significant**. What can be said is
narrower and still useful: there is no evidence that expectations help, and no
case where they rescued a defect that plain source missed.

## Validity check

The negative result is not an injection bug. The prompt really does grow and
really does carry the contract:

```
prompt A        6364 chars
prompt A_expect 9293 chars      identical: False
block contained: True
```

## A defect this measurement exposed

The corpus was first built naively, and came back with 48 of 61 "surviving
mutants" being string constants — most of them docstrings:

```
L 28  'Run code polish and hardening analysis on a file or directory'
L 73  'Format polish results for rich terminal display.'
```

No behaviour depends on a docstring, so no test can kill such a mutant. The
engine was reporting text changes as weak spots, pointing the user at code that
is perfectly well tested. Fixed in `950f02d`: docstrings are identified by their
position as the first statement of a module, function or class, and skipped.

## Reproducing

```bash
python benchmarks/measure_expectations.py \
    --module src/lmtrust/audit.py --tests tests/test_audit.py --cases 8 \
    --survivors-json .bench/survivors.json \
    --output .bench/measurement.json
```

The script works in a scratch directory and never mutates the repository. A
first version mutated the module in place and restored it in a `finally`; a hard
kill skipped that and left the source mutated, which is why the current version
writes to a temp directory instead.

## What this does not show

- It does not show expectations are harmful. n=14 is too small, and one module
  (`polish.py`) drives most of the gap.
- It does not measure expectations built from **complete** documentation. These
  modules' docstrings are terse ("Format polish results for rich terminal
  display") and say little about edge behaviour, which may be why they add no
  signal.
- It does not test the arm that would matter most: expectations drawn from a
  project whose tests cover *neighbouring* functions well. Here the injected
  existing tests were themselves incomplete, so the model may reasonably have
  reproduced their coverage instead of going beyond it.
