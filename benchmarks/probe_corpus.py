"""probe_corpus.py — labelled ground truth for `lmtrust probe`.

Each case is a small module whose defects are known in advance, so the report is
a measurement rather than an anecdote:

  * ``bugs``   — the defects the tool must find (a missed one is a false negative);
  * ``clean``  — correct code where any finding is a false positive.

Run it directly for the score:

    python -m benchmarks.probe_corpus
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lmtrust.probe import probe_module

CASES: list[dict] = [
    {
        "name": "annotated_mean_of_empty",
        "bugs": ["ZeroDivisionError"],
        "source": '''
def average(values: list) -> float:
    """Return the mean of values."""
    return sum(values) / len(values)
''',
    },
    {
        "name": "annotated_first_char",
        "bugs": ["IndexError"],
        "source": '''
def first_char(text: str) -> str:
    """Return the first character."""
    return text[0]
''',
    },
    {
        "name": "unannotated_last_item",
        "bugs": ["IndexError"],
        "source": '''
def last_item(items):
    return items[-1]
''',
    },
    {
        "name": "unannotated_dict_lookup",
        "bugs": ["KeyError"],
        "source": '''
def setting(config, name):
    return config[name]
''',
    },
    {
        "name": "annotated_ratio",
        "bugs": ["ZeroDivisionError"],
        "source": '''
def ratio(a: int, b: int) -> float:
    """Return a / b."""
    return a / b
''',
    },
    {
        "name": "annotated_parse_int",
        "bugs": ["ValueError"],
        "source": '''
def parse_int(text: str) -> int:
    """Return the number in text."""
    return int(text)
''',
    },
    {
        "name": "annotated_max_of_empty",
        "bugs": ["ValueError"],
        "source": '''
def largest(values: list) -> int:
    """Return the largest value."""
    return max(values)
''',
    },
    {
        "name": "contract_returns_none",
        "bugs": ["WrongReturnType"],
        "source": '''
def count_items(items: list) -> int:
    """Return how many items there are."""
    if not items:
        return None
    return len(items)
''',
    },
    {
        "name": "contract_wrong_type",
        "bugs": ["WrongReturnType"],
        "source": '''
def label(code: str) -> str:
    """Return a label for the code."""
    if not code:
        return 0
    return code
''',
    },
    {
        "name": "annotated_head_index",
        "bugs": ["IndexError"],
        "source": '''
def head(rows: list) -> object:
    """Return the first row."""
    return rows[0]
''',
    },
    # ── controls: correct code, any finding is a false positive ─────────────
    {
        "name": "clean_documented_raise",
        "bugs": [],
        "source": '''
def mean(values: list) -> float:
    """Return the mean.

    Raises:
        ZeroDivisionError: when values is empty.
    """
    return sum(values) / len(values)
''',
    },
    {
        "name": "clean_guarded_division",
        "bugs": [],
        "source": '''
def safe_ratio(a: float, b: float) -> float | None:
    """Return a / b, or None when b is zero."""
    if b == 0:
        return None
    return a / b
''',
    },
    {
        "name": "clean_clamp",
        "bugs": [],
        "source": '''
def clamp(value: int, low: int, high: int) -> int:
    """Return value limited to [low, high]."""
    if value < low:
        return low
    if value > high:
        return high
    return value
''',
    },
    {
        "name": "clean_caught",
        "bugs": [],
        "source": '''
def merge(left: list, right: list) -> list:
    """Return the concatenation of both lists."""
    try:
        return list(left) + list(right)
    except TypeError:
        return []
''',
    },
    {
        "name": "clean_no_arguments",
        "bugs": [],
        "source": '''
def version() -> str:
    """Return the version string."""
    return "1.0"
''',
    },
    {
        "name": "clean_dict_default",
        "bugs": [],
        "source": '''
def lookup(config: dict, name: str) -> str:
    """Return the setting, or an empty string when absent."""
    return config.get(name, "")
''',
    },
]


def run() -> dict:
    """Probe every case and return the score."""
    true_positives = 0
    false_negatives: list[str] = []
    false_positives: list[str] = []
    clean_cases = 0
    bug_cases = 0

    for case in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{case['name']}.py"
            path.write_text(case["source"], encoding="utf-8")
            report = probe_module(path, trust=True, timeout=60)

        if not report.ok:
            raise RuntimeError(f"{case['name']}: {report.error}")

        found = {finding.error_type for finding in report.findings}
        if case["bugs"]:
            bug_cases += 1
            if found & set(case["bugs"]):
                true_positives += 1
            else:
                false_negatives.append(f"{case['name']} (expected {case['bugs']}, got {sorted(found)})")
        else:
            clean_cases += 1
            if report.findings:
                false_positives.append(f"{case['name']} ({sorted(found)})")

    return {
        "bug_cases": bug_cases,
        "clean_cases": clean_cases,
        "detected": true_positives,
        "false_negatives": false_negatives,
        "false_positives": false_positives,
    }


def main() -> int:
    score = run()
    total_bugs = score["bug_cases"]
    detected = score["detected"]
    clean = score["clean_cases"]
    print("lmtrust probe — labelled corpus")
    print("=" * 62)
    print(f"  defect cases       : {total_bugs}")
    print(f"  detected           : {detected}/{total_bugs} "
          f"({detected / total_bugs * 100:.0f}%)" if total_bugs else "  no defect cases")
    print(f"  clean controls     : {clean}")
    print(f"  false positives    : {len(score['false_positives'])}")
    if score["false_negatives"]:
        print("\n  missed:")
        for item in score["false_negatives"]:
            print(f"    - {item}")
    if score["false_positives"]:
        print("\n  false positives:")
        for item in score["false_positives"]:
            print(f"    - {item}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
