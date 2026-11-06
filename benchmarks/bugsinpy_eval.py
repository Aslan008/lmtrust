"""benchmarks/bugsinpy_eval.py — the heuristics against real, already-fixed bugs.

Ground truth is BugsInPy: for each bug it ships the fix as a diff (``bug_patch.txt``)
and the commit the bug was introduced at (``bug.info``). For every bug we fetch
the file as it was **before** the fix, audit it, and ask whether any finding
lands on a line the fix touched. That is *localization* — "does the tool point at
the bug" — not "would it have described the fix".

Read the result honestly. The offline heuristics detect a fixed, small set of
patterns (division by zero, mutable defaults, swallowed exceptions, taint into a
sink, ...). Most real BugsInPy defects are logic errors in loops, conditions and
edge cases, which these rules structurally cannot see. A low hit rate is the
expected outcome, and it is the answer to "does this find real bugs" — as opposed
to the hand-written corpus, which only answers "do the rules work".

Usage:
    python benchmarks/bugsinpy_eval.py                       # default projects
    python benchmarks/bugsinpy_eval.py --projects PySnooper httpie
    python benchmarks/bugsinpy_eval.py --max-bugs 40 --json out.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from lmtrust.heuristics import heuristic_audit  # noqa: E402

META = "https://raw.githubusercontent.com/soarsmu/BugsInPy/master/projects"
UPSTREAM = "https://raw.githubusercontent.com"
API = "https://api.github.com/repos/soarsmu/BugsInPy/contents/projects"
HEADERS = {"User-Agent": "lmtrust-bench"}

DEFAULT_PROJECTS = ("PySnooper", "httpie", "cookiecutter", "luigi")

# BugsInPy stores only the patches; the buggy code lives in each project's own
# upstream repository. `soarsmu/<project>` does not exist — the forks are the
# originals, sometimes under an older owner name.
REPO_CANDIDATES: dict[str, list[str]] = {
    "PySnooper": ["cool-RR/PySnooper"],
    "httpie": ["httpie/httpie", "jkbrzt/httpie"],
    "cookiecutter": ["cookiecutter/cookiecutter"],
    "luigi": ["spotify/luigi"],
    "black": ["psf/black"],
    "fastapi": ["tiangolo/fastapi"],
    "ansible": ["ansible/ansible"],
    "sanic": ["sanic-org/sanic", "huge-success/sanic"],
    "scrapy": ["scrapy/scrapy"],
    "matplotlib": ["matplotlib/matplotlib"],
    "pandas": ["pandas-dev/pandas"],
    "keras": ["keras-team/keras"],
}

_RESOLVED_REPO: dict[str, str] = {}

# How close a finding must be to count as pointing at the bug.
HIT_WINDOW = 0


@dataclass
class BugResult:
    project: str
    bug_id: str
    files: int = 0
    fetched: int = 0
    findings: int = 0
    touched_lines: int = 0
    exact_hits: int = 0
    nearby_hits: int = 0
    error: str = ""

    @property
    def localised(self) -> bool:
        return self.exact_hits > 0

    @property
    def localised_nearby(self) -> bool:
        return self.nearby_hits > 0

    def to_dict(self) -> dict:
        return {
            "project": self.project,
            "bug": self.bug_id,
            "files_in_patch": self.files,
            "files_fetched": self.fetched,
            "findings": self.findings,
            "touched_lines": self.touched_lines,
            "exact_hits": self.exact_hits,
            "nearby_hits": self.nearby_hits,
            "localised": self.localised,
            "error": self.error,
        }


def fetch(url: str, timeout: int = 30) -> str | None:
    """Return the body at *url*, or ``None`` if it cannot be read."""
    request = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        return None


def fetch_buggy_source(project: str, commit: str, path: str, timeout: int) -> str | None:
    """Fetch *path* at *commit* from whichever upstream repo holds this project."""
    known = _RESOLVED_REPO.get(project)
    candidates = [known] if known else [
        *REPO_CANDIDATES.get(project, []),
        f"soarsmu/{project}",
        project,
    ]
    for repo in candidates:
        if repo is None:
            continue
        url = f"{UPSTREAM}/{repo}/{commit}/{path}"
        body = fetch(url, timeout)
        if body is not None:
            _RESOLVED_REPO[project] = repo
            return body
    return None


def list_bug_ids(project: str) -> list[str]:
    body = fetch(f"{API}/{project}/bugs")
    if not body:
        return []
    try:
        entries = json.loads(body)
    except json.JSONDecodeError:
        return []
    if not isinstance(entries, list):
        return []
    return sorted(
        str(entry["name"]) for entry in entries if entry.get("type") == "dir"
    )


def parse_info(text: str) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        info[key.strip()] = value.strip().strip('"')
    return info


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_patch(text: str) -> dict[str, set[int]]:
    """Map each patched file to the old-side lines the fix changed.

    For a hunk that only inserts, the insertion position is recorded instead, so
    an added guard still points at where the bug was.
    """
    touched: dict[str, set[int]] = {}
    current: str | None = None
    old_line = 0
    in_hunk = False
    pending_start: int | None = None
    removals: list[int] = []

    def flush() -> None:
        """Commit the finished hunk: its removed lines, or its insertion point."""
        nonlocal pending_start, removals
        if current is not None and pending_start is not None:
            if removals:
                touched[current].update(removals)
            else:
                # A hunk that only adds lines still marks where the bug was.
                touched[current].add(pending_start)
        pending_start, removals = None, []

    for line in text.splitlines():
        if line.startswith("diff --git "):
            flush()
            parts = line.split()
            current = parts[3][2:] if len(parts) > 3 else None
            if current:
                touched.setdefault(current, set())
            in_hunk = False
            continue
        match = _HUNK_RE.match(line)
        if match and current:
            flush()
            old_line = int(match.group(1))
            pending_start = old_line
            in_hunk = True
            continue
        if not in_hunk or current is None:
            continue
        if line.startswith("-") and not line.startswith("---"):
            removals.append(old_line)
            old_line += 1
        elif line.startswith("+") and not line.startswith("+++"):
            continue
        elif line.startswith("\\"):
            continue
        else:
            old_line += 1
    flush()
    return touched


def evaluate_bug(project: str, bug_id: str, timeout: int) -> BugResult:
    result = BugResult(project=project, bug_id=bug_id)
    info_text = fetch(f"{META}/{project}/bugs/{bug_id}/bug.info", timeout)
    patch_text = fetch(f"{META}/{project}/bugs/{bug_id}/bug_patch.txt", timeout)
    if not info_text or not patch_text:
        result.error = "metadata unavailable"
        return result

    info = parse_info(info_text)
    buggy_commit = info.get("buggy_commit_id", "")
    if not buggy_commit:
        result.error = "no buggy_commit_id"
        return result

    touched = parse_patch(patch_text)
    python_files = {path: lines for path, lines in touched.items() if path.endswith(".py")}
    result.files = len(touched)
    result.touched_lines = sum(len(lines) for lines in python_files.values())

    for path, lines in python_files.items():
        source = fetch_buggy_source(project, buggy_commit, path, timeout)
        if source is None:
            continue
        result.fetched += 1
        findings = heuristic_audit(source, path)
        result.findings += len(findings)
        for finding in findings:
            if finding.line in lines:
                result.exact_hits += 1
            elif any(abs(finding.line - line) <= HIT_WINDOW + 3 for line in lines):
                result.nearby_hits += 1

    if result.fetched == 0:
        result.error = "buggy source could not be fetched"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--projects", nargs="*", default=list(DEFAULT_PROJECTS))
    parser.add_argument("--max-bugs", type=int, default=25, help="Per project.")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args(argv)

    results: list[BugResult] = []
    for project in args.projects:
        bug_ids = list_bug_ids(project)[: args.max_bugs]
        if not bug_ids:
            print(f"{project}: no bugs listed")
            continue
        print(f"{project}: {len(bug_ids)} bug(s)")
        for bug_id in bug_ids:
            result = evaluate_bug(project, bug_id, args.timeout)
            results.append(result)
            mark = "HIT" if result.localised else ("near" if result.localised_nearby else "miss")
            detail = (
                f"{result.exact_hits} exact / {result.nearby_hits} nearby / "
                f"{result.findings} findings over {result.fetched} file(s)"
            )
            suffix = f"  [{result.error}]" if result.error else ""
            print(f"  bug {bug_id:<3} {mark:<4} {detail}{suffix}")

    evaluated = [r for r in results if not r.error]
    localised = [r for r in evaluated if r.localised]
    nearby = [r for r in evaluated if r.localised_nearby]
    total_findings = sum(r.findings for r in evaluated)
    hit_findings = sum(r.exact_hits for r in evaluated)

    print("\n" + "=" * 62)
    print(f"bugs evaluated        : {len(evaluated)} (of {len(results)} attempted)")
    print(f"localised exactly     : {len(localised)}")
    print(f"localised within 3    : {len(nearby)}")
    print(f"findings on buggy code: {total_findings}, of which on the fix: {hit_findings}")
    if evaluated:
        print(f"localization rate     : {len(localised) / len(evaluated) * 100:.1f}%")
    errors = [r for r in results if r.error]
    if errors:
        print(f"skipped               : {len(errors)} (metadata/source unavailable)")

    if args.json_path:
        out = Path(args.json_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "evaluated": len(evaluated),
                    "localised": len(localised),
                    "localised_nearby": len(nearby),
                    "findings": total_findings,
                    "findings_on_fix": hit_findings,
                    "bugs": [r.to_dict() for r in results],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"report written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
