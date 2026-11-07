"""test_probe_corpus.py — the labelled corpus must stay at 100% / 0 false positives.

`benchmarks/probe_corpus.py` holds functions whose defects are known in advance.
Measuring once proves nothing about tomorrow, so the score itself is a test: if a
change makes `probe` miss a defect or start reporting correct code, this fails.
"""

from __future__ import annotations

from benchmarks.probe_corpus import CASES, run


def test_the_corpus_has_both_defects_and_controls():
    assert sum(1 for case in CASES if case["bugs"]) >= 8
    assert sum(1 for case in CASES if not case["bugs"]) >= 4


def test_every_known_defect_is_found():
    score = run()
    assert score["detected"] == score["bug_cases"], score["false_negatives"]


def test_correct_code_produces_no_findings():
    score = run()
    assert score["false_positives"] == [], score["false_positives"]
