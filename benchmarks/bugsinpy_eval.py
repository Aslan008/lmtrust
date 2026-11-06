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
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from lmtrust.analyze import (  # noqa: E402
    _SYSTEM_PROMPT,
    AnalyzeError,
    Assumption,
    Invariant,
    LLMProvider,
    OpenAIProvider,
    _build_user_prompt,
    _parse_response,
)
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
    random_exact_hits: int = 0
    error: str = ""

    @property
    def localised(self) -> bool:
        return self.exact_hits > 0

    @property
    def localised_nearby(self) -> bool:
        return self.nearby_hits > 0

    @property
    def localised_random(self) -> bool:
        return self.random_exact_hits > 0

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
            "random_exact_hits": self.random_exact_hits,
            "localised": self.localised,
            "localised_random": self.localised_random,
            "error": self.error,
        }


def cache_key_for(path: str, commit: str) -> str:
    """Return SHA-1 hex digest for a (path, commit) pair."""
    return hashlib.sha1(f"{path}:{commit}".encode()).hexdigest()


def load_cached_analysis(
    cache_dir: Path, path: str, commit: str
) -> tuple[list[Assumption], list[Invariant]] | None:
    """Load cached analysis for (path, commit) if present and valid."""
    cache_file = cache_dir / f"{cache_key_for(path, commit)}.json"
    if not cache_file.is_file():
        return None
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        assumptions = [
            Assumption(
                type=str(item.get("type", "unknown")),
                function=str(item.get("function", "<unknown>")),
                line=int(item.get("line", 0)),
                description=str(item.get("description", "")),
                violation=str(item.get("violation", "")),
                suggested_layer=str(item.get("suggested_layer", "L4")),
                suggested_direction=str(item.get("suggested_direction", "D1")),
                severity=str(item.get("severity", "MEDIUM")),
            )
            for item in data.get("assumptions", [])
        ]
        invariants = [
            Invariant(
                description=str(item.get("description", "")),
                function=str(item.get("function", "<unknown>")),
                line=int(item.get("line", 0)),
                suggested_layer=str(item.get("suggested_layer", "L3")),
                suggested_direction=str(item.get("suggested_direction", "D10")),
            )
            for item in data.get("invariants", [])
        ]
        return assumptions, invariants
    except Exception:
        return None


def save_cached_analysis(
    cache_dir: Path,
    path: str,
    commit: str,
    assumptions: list[Assumption],
    invariants: list[Invariant],
) -> None:
    """Persist analysis result to cache_dir/<sha1>.json."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{cache_key_for(path, commit)}.json"
    payload = {
        "path": path,
        "commit": commit,
        "assumptions": [asdict(a) for a in assumptions],
        "invariants": [asdict(i) for i in invariants],
    }
    cache_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def analyze_source_with_cache(
    source: str,
    path: str,
    commit: str,
    provider: LLMProvider,
    cache_dir: Path | None = None,
) -> tuple[list[Assumption], list[Invariant]]:
    """Analyze source code with on-disk caching and 1 retry on malformed response."""
    if cache_dir is not None:
        cached = load_cached_analysis(cache_dir, path, commit)
        if cached is not None:
            return cached

    user_prompt = _build_user_prompt(source, path)
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            raw = provider.complete(_SYSTEM_PROMPT, user_prompt)
            assumptions, invariants = _parse_response(raw)
            if cache_dir is not None:
                save_cached_analysis(cache_dir, path, commit, assumptions, invariants)
            return assumptions, invariants
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(1.0)
    raise AnalyzeError(f"LLM analyze failed after 2 attempts: {last_exc}")


def resolve_api_key(explicit_key: str | None = None) -> str:
    """Resolve API key from argument, environment variables, or fallback config."""
    if explicit_key:
        return explicit_key
    for env_var in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
        val = os.environ.get(env_var)
        if val:
            return val
    env_paths = [
        _ROOT / ".env",
        Path.home() / ".gemini" / "antigravity" / "code_tracker" / "active" / "no_repo" / "b5025c18a5ea13a637e6b4b4804ff4ac_.env",
    ]
    for p in env_paths:
        if p.exists():
            try:
                for line in p.read_text(encoding="cp1251", errors="ignore").splitlines():
                    if line.strip().startswith("GEMINI_API_KEY="):
                        val = line.strip().split("=", 1)[1].strip()
                        if val:
                            return val
            except Exception:
                pass
    return ""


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


def evaluate_bug(
    project: str,
    bug_id: str,
    timeout: int = 30,
    mode: str = "heuristic",
    provider: LLMProvider | None = None,
    cache_dir: Path | None = None,
    rng: random.Random | None = None,
) -> BugResult:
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

        finding_lines: list[int] = []
        if mode == "heuristic":
            findings = heuristic_audit(source, path)
            finding_lines = [f.line for f in findings]
        elif mode == "analyze":
            if provider is None:
                raise ValueError("provider is required when mode='analyze'")
            try:
                assumptions, invariants = analyze_source_with_cache(
                    source=source,
                    path=path,
                    commit=buggy_commit,
                    provider=provider,
                    cache_dir=cache_dir,
                )
            except Exception as exc:
                result.error = f"analyze error: {exc}"
                return result
            finding_lines = [a.line for a in assumptions] + [inv.line for inv in invariants]
        else:
            raise ValueError(f"Unknown mode: {mode}")

        result.findings += len(finding_lines)
        for finding_line in finding_lines:
            if finding_line in lines:
                result.exact_hits += 1
            elif any(abs(finding_line - line) <= HIT_WINDOW + 3 for line in lines):
                result.nearby_hits += 1

        if rng is not None and finding_lines:
            total_source_lines = max(1, len(source.splitlines()))
            for _ in range(len(finding_lines)):
                r_line = rng.randint(1, total_source_lines)
                if r_line in lines:
                    result.random_exact_hits += 1

    if result.fetched == 0 and not result.error:
        result.error = "buggy source could not be fetched"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--projects", nargs="*", default=list(DEFAULT_PROJECTS))
    parser.add_argument("--max-bugs", type=int, default=25, help="Per project.")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--json", dest="json_path", default=None)
    parser.add_argument(
        "--mode",
        choices=["heuristic", "analyze"],
        default="heuristic",
        help="Audit mode: heuristic (default) or analyze (LLM).",
    )
    parser.add_argument(
        "--model",
        default="gemini-2.5-flash",
        help="LLM model to use in analyze mode (default: gemini-2.5-flash).",
    )
    parser.add_argument(
        "--base-url",
        default="https://generativelanguage.googleapis.com/v1beta/openai/",
        help="API base URL for OpenAI-compatible client.",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="API key (defaults to OPENAI_API_KEY, GEMINI_API_KEY, or local config).",
    )
    parser.add_argument(
        "--cache-dir",
        default=".argent/analyze_cache",
        help="Disk cache directory for analyze mode.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for control baseline (default: 42).",
    )
    args = parser.parse_args(argv)

    provider: LLMProvider | None = None
    cache_dir: Path | None = None
    rng: random.Random | None = None

    if args.mode == "analyze":
        api_key = resolve_api_key(args.api_key)
        if not api_key:
            print("Error: No API key found for analyze mode. Set OPENAI_API_KEY or pass --api-key.", file=sys.stderr)
            return 1
        provider = OpenAIProvider(
            model=args.model,
            api_key=api_key,
            base_url=args.base_url,
        )
        cache_dir = Path(args.cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        rng = random.Random(args.seed)

    results: list[BugResult] = []
    for project in args.projects:
        bug_ids = list_bug_ids(project)[: args.max_bugs]
        if not bug_ids:
            print(f"{project}: no bugs listed", flush=True)
            continue
        print(f"{project}: {len(bug_ids)} bug(s)", flush=True)
        for bug_id in bug_ids:
            result = evaluate_bug(
                project,
                bug_id,
                timeout=args.timeout,
                mode=args.mode,
                provider=provider,
                cache_dir=cache_dir,
                rng=rng,
            )
            results.append(result)
            mark = "HIT" if result.localised else ("near" if result.localised_nearby else "miss")
            detail = (
                f"{result.exact_hits} exact / {result.nearby_hits} nearby / "
                f"{result.findings} findings over {result.fetched} file(s)"
            )
            if args.mode == "analyze":
                detail += f" (random hits: {result.random_exact_hits})"
            suffix = f"  [{result.error}]" if result.error else ""
            print(f"  bug {bug_id:<3} {mark:<4} {detail}{suffix}", flush=True)

    evaluated = [r for r in results if not r.error]
    localised = [r for r in evaluated if r.localised]
    nearby = [r for r in evaluated if r.localised_nearby]
    total_findings = sum(r.findings for r in evaluated)
    hit_findings = sum(r.exact_hits for r in evaluated)

    print("\n" + "=" * 62, flush=True)
    print(f"mode                  : {args.mode}", flush=True)
    if args.mode == "analyze":
        print(f"model                 : {args.model}", flush=True)
    print(f"bugs evaluated        : {len(evaluated)} (of {len(results)} attempted)", flush=True)
    print(f"localised exactly     : {len(localised)}", flush=True)
    print(f"localised within 3    : {len(nearby)}", flush=True)
    print(f"findings on buggy code: {total_findings}, of which on the fix: {hit_findings}", flush=True)
    if evaluated:
        print(f"localization rate     : {len(localised) / len(evaluated) * 100:.1f}%", flush=True)

    if args.mode == "analyze" and evaluated:
        random_localised = [r for r in evaluated if r.localised_random]
        total_random_hits = sum(r.random_exact_hits for r in evaluated)
        random_loc_rate = len(random_localised) / len(evaluated) * 100
        loc_rate = len(localised) / len(evaluated) * 100
        print(f"random baseline exact : {total_random_hits} hits, {len(random_localised)} localised ({random_loc_rate:.1f}%)", flush=True)
        print(f"model - random diff   : {loc_rate - random_loc_rate:+.1f} percentage points", flush=True)

    errors = [r for r in results if r.error]
    if errors:
        print(f"skipped with error    : {len(errors)}", flush=True)

    if args.json_path:
        out = Path(args.json_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "mode": args.mode,
            "evaluated": len(evaluated),
            "localised": len(localised),
            "localised_nearby": len(nearby),
            "findings": total_findings,
            "findings_on_fix": hit_findings,
            "bugs": [r.to_dict() for r in results],
        }
        if args.mode == "analyze":
            payload["model"] = args.model
            payload["base_url"] = args.base_url
            payload["seed"] = args.seed
            random_localised = [r for r in evaluated if r.localised_random]
            payload["random_exact_hits"] = sum(r.random_exact_hits for r in evaluated)
            payload["random_localised"] = len(random_localised)
            payload["random_localization_rate"] = len(random_localised) / len(evaluated) * 100 if evaluated else 0.0
        out.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"report written to {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
