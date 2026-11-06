"""benchmarks/run_benchmark.py — precision/recall for the offline heuristic audit.

Ground truth lives in ``corpus.py``. Every expected finding that is reported
counts as a true positive; anything reported that was not expected counts as a
false positive (including every finding on a ``clean=True`` control file).

Usage:
    python benchmarks/run_benchmark.py
    python benchmarks/run_benchmark.py --min-recall 0.9 --max-clean-findings 0
    python benchmarks/run_benchmark.py --json benchmarks/report.json

Exit code is non-zero when the configured gates are violated, so CI can run it.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from corpus import CORPUS  # noqa: E402

from lmtrust.heuristics import heuristic_audit  # noqa: E402


def evaluate() -> dict:
    """Run the corpus and return the aggregated metrics."""
    true_positives = 0
    false_positives = 0
    false_negatives = 0
    clean_findings = 0
    rows: list[dict] = []

    for case in CORPUS:
        # A case may override the path: rules are allowed to depend on it (e.g.
        # `assert` is a defect in library code and the norm in a test file).
        filename = case.get("filename") or f"{case['name']}.py"
        found = heuristic_audit(
            case["source"],
            filename,
            include_markers=case.get("include_markers", False),
        )
        reported = [f.title for f in found]
        expected = list(case["expected"])

        matched: list[str] = []
        for title in expected:
            if title in reported:
                reported.remove(title)
                matched.append(title)
            else:
                false_negatives += 1

        unexpected = reported
        true_positives += len(matched)
        false_positives += len(unexpected)
        if case.get("clean"):
            clean_findings += len(unexpected)

        rows.append(
            {
                "case": case["name"],
                "clean": bool(case.get("clean")),
                "expected": len(expected),
                "matched": len(matched),
                "unexpected": len(unexpected),
                "missed": [t for t in expected if t not in matched],
                "false_positives": unexpected,
            }
        )

    precision = true_positives / (true_positives + false_positives) if true_positives + false_positives else 1.0
    recall = true_positives / (true_positives + false_negatives) if true_positives + false_negatives else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    return {
        "cases": len(CORPUS),
        "true_positives": true_positives,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "clean_control_findings": clean_findings,
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "rows": rows,
    }


def _scan(path: Path, report: dict) -> None:
    """Report findings on a real tree. No ground truth, so this is a noise signal.

    A high findings-per-KLOC rate on code that is believed correct means the
    rules are too eager; it says nothing about recall.
    """
    if not path.exists():
        print(f"\nscan: {path} does not exist, skipped")
        return

    files = sorted(p for p in path.rglob("*.py") if "__pycache__" not in p.parts)
    total = 0
    line_count = 0
    per_rule: Counter[str] = Counter()

    for file_path in files:
        try:
            source = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        line_count += source.count("\n") + 1
        findings = heuristic_audit(source, str(file_path))
        total += len(findings)
        for finding in findings:
            per_rule[finding.title] += 1

    kilolines = line_count / 1000 if line_count else 0.0
    rate = total / kilolines if kilolines else 0.0

    print(f"\nscan of {path}: {len(files)} files, {line_count} lines")
    print(f"  findings: {total}  ({rate:.2f} per KLOC)")
    for title, count in per_rule.most_common():
        print(f"    {count:>4}  {title}")

    report["scan"] = {
        "path": str(path),
        "files": len(files),
        "lines": line_count,
        "findings": total,
        "per_kloc": round(rate, 2),
        "per_rule": dict(per_rule),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-precision", type=float, default=0.0)
    parser.add_argument("--min-recall", type=float, default=0.0)
    parser.add_argument(
        "--max-clean-findings",
        type=int,
        default=None,
        help="Fail if the false-positive controls produce more than this many findings.",
    )
    parser.add_argument("--json", dest="json_path", default=None)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--scan",
        default=None,
        metavar="PATH",
        help="Additionally scan a real source tree and report findings per KLOC "
        "(no ground truth — a noise signal, not accuracy).",
    )
    args = parser.parse_args(argv)

    report = evaluate()

    print(f"corpus: {report['cases']} cases "
          f"({sum(1 for c in CORPUS if c.get('clean'))} clean controls)")
    print(f"  true positives : {report['true_positives']}")
    print(f"  false positives: {report['false_positives']} "
          f"(on clean controls: {report['clean_control_findings']})")
    print(f"  false negatives: {report['false_negatives']}")
    print(f"  precision      : {report['precision']:.3f}")
    print(f"  recall         : {report['recall']:.3f}")
    print(f"  f1             : {report['f1']:.3f}")

    imperfect = [r for r in report["rows"] if r["missed"] or r["false_positives"]]
    if imperfect:
        print("\ncases that did not match ground truth exactly:")
        for row in imperfect:
            print(f"  {row['case']}: matched {row['matched']}/{row['expected']}")
            for title in row["missed"]:
                print(f"      missed: {title}")
            for title in row["false_positives"]:
                print(f"      unexpected: {title}")

    if args.verbose:
        print("\nall cases:")
        for row in report["rows"]:
            print(f"  {row['case']:<34} expected {row['expected']} matched {row['matched']}")

    if args.scan:
        _scan(Path(args.scan), report)

    if args.json_path:
        out = Path(args.json_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nreport written to {out}")

    failures: list[str] = []
    if report["precision"] < args.min_precision:
        failures.append(
            f"precision {report['precision']:.3f} < {args.min_precision:.3f}"
        )
    if report["recall"] < args.min_recall:
        failures.append(f"recall {report['recall']:.3f} < {args.min_recall:.3f}")
    if (
        args.max_clean_findings is not None
        and report["clean_control_findings"] > args.max_clean_findings
    ):
        failures.append(
            f"{report['clean_control_findings']} finding(s) on clean controls "
            f"> {args.max_clean_findings}"
        )

    if failures:
        print("\nGATE FAILED:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
