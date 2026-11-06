"""benchmarks/scan_external.py — findings per KLOC on code written by other people.

The hand-written corpus in ``corpus.py`` measures whether the rules do what they
claim; it cannot measure how they behave on code they were never written
against. This script does: it scans installed third-party packages (or any
directory) and reports the noise rate and the rules responsible for it.

That is the number that decides whether a scanner stays in CI. A missing finding
is a miss; a rule that fires on ordinary, correct code is what gets the tool
switched off.

Usage:
    python benchmarks/scan_external.py
    python benchmarks/scan_external.py --path src/lmtrust
    python benchmarks/scan_external.py --packages click pytest --json out.json
    python benchmarks/scan_external.py --max-per-kloc 5
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from lmtrust.heuristics import heuristic_audit  # noqa: E402

# Widely used libraries written by other people, already installed as
# dependencies of this project's dev tooling.
DEFAULT_PACKAGES = (
    "click",
    "coverage",
    "hypothesis",
    "pluggy",
    "packaging",
    "requests",
    "pygments",
)


def _package_root(name: str) -> Path | None:
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):  # pragma: no cover - broken install
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    locations = list(spec.submodule_search_locations)
    return Path(locations[0]) if locations else None


# Vendored code is not the target: measuring a project must not drown in its
# virtualenvs. The first run of this script scanned 48882 files across three
# venvs committed inside the project it was pointed at.
_SKIP_PARTS = frozenset(
    {
        "__pycache__",
        "site-packages",
        "node_modules",
        ".git",
        ".tox",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        ".hypothesis",
        "build",
        "dist",
    }
)


def _is_vendored(path: Path, root: Path) -> bool:
    """True if *path* sits inside a vendored directory **below** the scan root.

    The check is relative on purpose: scanning an installed package means the
    root itself lives under ``site-packages``, and testing absolute parts would
    skip every file in it — which is exactly the bug this replaced.
    """
    try:
        parts = path.relative_to(root).parts
    except ValueError:  # pragma: no cover - path outside root
        parts = path.parts
    if _SKIP_PARTS.intersection(parts):
        return True
    return any(
        part.startswith(("venv", ".venv")) or part.endswith("venv") for part in parts
    )


def scan_path(root: Path, excludes: list[str] | None = None) -> dict:
    """Scan every ``*.py`` file under *root* and summarise the findings.

    ``excludes`` are matched as substrings against any part of the path, so a
    directory holding extracted wheels or a second checkout can be kept out of
    the measurement.
    """
    excludes = [e.lower() for e in (excludes or [])]
    files = [
        p
        for p in root.rglob("*.py")
        if not _is_vendored(p, root)
        and not any(e in str(p).lower() for e in excludes)
    ]
    per_rule: Counter[str] = Counter()
    per_severity: Counter[str] = Counter()
    lines = 0
    total = 0
    examples: dict[str, str] = {}

    for file_path in files:
        try:
            source = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        lines += source.count("\n") + 1
        for finding in heuristic_audit(source, str(file_path)):
            total += 1
            per_rule[finding.title] += 1
            per_severity[finding.severity] += 1
            examples.setdefault(finding.title, f"{file_path}:{finding.line}")

    kilolines = lines / 1000 if lines else 0.0
    return {
        "files": len(files),
        "lines": lines,
        "findings": total,
        "per_kloc": round(total / kilolines, 2) if kilolines else 0.0,
        "per_rule": dict(per_rule.most_common()),
        "per_severity": dict(per_severity),
        "examples": examples,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packages", nargs="*", default=list(DEFAULT_PACKAGES))
    parser.add_argument("--path", default=None, help="Scan one directory instead of packages.")
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Skip paths containing this substring (repeatable), e.g. a cache "
        "of extracted wheels or a second checkout of the same code.",
    )
    parser.add_argument("--json", dest="json_path", default=None)
    parser.add_argument(
        "--max-per-kloc",
        type=float,
        default=None,
        help="Fail if the aggregate noise rate exceeds this.",
    )
    args = parser.parse_args(argv)

    report: dict = {"targets": {}}
    total_lines = 0
    total_findings = 0
    aggregate_rules: Counter[str] = Counter()
    aggregate_severity: Counter[str] = Counter()

    if args.path:
        root = Path(args.path)
        result = scan_path(root, args.exclude)
        report["targets"][str(root)] = result
        total_lines += result["lines"]
        total_findings += result["findings"]
        aggregate_rules.update(result["per_rule"])
        aggregate_severity.update(result["per_severity"])
        print(f"{root}: {result['files']} files, {result['lines']} lines, "
              f"{result['findings']} findings ({result['per_kloc']:.2f}/KLOC)")
    else:
        print(f"{'package':<14}{'files':>7}{'lines':>9}{'findings':>10}{'per KLOC':>10}")
        print("-" * 50)
        for name in args.packages:
            root = _package_root(name)
            if root is None:
                print(f"{name:<14}{'-':>7}{'-':>9}{'-':>10}{'not installed':>10}")
                continue
            result = scan_path(root)
            report["targets"][name] = result
            total_lines += result["lines"]
            total_findings += result["findings"]
            aggregate_rules.update(result["per_rule"])
            aggregate_severity.update(result["per_severity"])
            print(f"{name:<14}{result['files']:>7}{result['lines']:>9}"
                  f"{result['findings']:>10}{result['per_kloc']:>10.2f}")
        print("-" * 50)

    kilolines = total_lines / 1000 if total_lines else 0.0
    rate = total_findings / kilolines if kilolines else 0.0
    print(f"{'TOTAL':<14}{'':>7}{total_lines:>9}{total_findings:>10}{rate:>10.2f}")

    report["total_lines"] = total_lines
    report["total_findings"] = total_findings
    report["per_kloc"] = round(rate, 2)
    report["per_severity"] = dict(aggregate_severity)

    if aggregate_severity:
        # The raw count flatters nobody: what matters is how much of it is HIGH.
        parts = ", ".join(
            f"{severity} {aggregate_severity[severity]}"
            for severity in ("HIGH", "MEDIUM", "LOW")
            if aggregate_severity[severity]
        )
        print(f"severity: {parts}")

    if aggregate_rules:
        print("\nrules responsible (this is the list to trim if the rate is high):")
        for title, count in aggregate_rules.most_common(15):
            example = ""
            for target in report["targets"].values():
                if title in target.get("examples", {}):
                    example = target["examples"][title]
                    break
            print(f"  {count:>5}  {title}")
            if example:
                print(f"         e.g. {example}")
    else:
        print("\nno findings at all")

    if args.json_path:
        out = Path(args.json_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nreport written to {out}")

    if args.max_per_kloc is not None and rate > args.max_per_kloc:
        print(f"\nGATE FAILED: {rate:.2f} findings/KLOC exceeds {args.max_per_kloc:.2f}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
