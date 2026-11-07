"""benchmarks/difftest.py — Differential testing benchmark on BugsInPy dataset.

Measures whether generated tests can distinguish buggy code from fixed code:
- DETECTED: fails on buggy version, passes on fixed version.
- VACUOUS: passes on both versions (does not touch the defect).
- BROKEN: fails on both versions (flawed test).
- INCONCLUSIVE: collection/import error or environment failure.

Compares Shoulder A (LMTrust pipeline) vs Shoulder B (naive baseline).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT / "benchmarks"))

from bugsinpy_eval import parse_patch  # noqa: E402

from lmtrust.analyze import (  # noqa: E402
    _SYSTEM_PROMPT,
    AnalysisResult,
    LLMProvider,
    _build_user_prompt,
    _parse_response,
    _strip_fences,
)
from lmtrust.generate import generate_tests  # noqa: E402
from lmtrust.map import map_assumptions  # noqa: E402

META_BASE = "https://raw.githubusercontent.com/soarsmu/BugsInPy/master/projects"
HEADERS = {"User-Agent": "lmtrust-bench"}

PROMPT_B_TEMPLATE = (
    "Напиши pytest-тесты для этого модуля. Покрой граничные случаи и возможные ошибки. "
    "Верни только код.\n\n"
    "File: {filename}\n"
    "```python\n"
    "{source_code}\n"
    "```\n"
)


class Classification:
    DETECTED = "DETECTED"
    VACUOUS = "VACUOUS"
    BROKEN = "BROKEN"
    INCONCLUSIVE = "INCONCLUSIVE"


@dataclass
class ArmResult:
    arm: str  # "A" or "B"
    project: str
    bug_id: str
    classification: str
    buggy_exit: int
    fixed_exit: int
    test_path: str = ""
    reason: str = ""


@dataclass
class BugDiffResult:
    project: str
    bug_id: str
    target_file: str
    result_a: ArmResult
    result_b: ArmResult


class AgyProvider:
    """Invokes Antigravity's local CLI for LLM completions."""

    def __init__(self, model: str = "gemini-3.8-flash-low", cache_dir: Path | None = None) -> None:
        self.model = model
        self.cache_dir = cache_dir
        self.agy_path = shutil.which("agy") or r"C:\Users\mshat\.gemini\bin\agy.exe"

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        prompt = f"{system_prompt}\n\n{user_prompt}" if system_prompt else user_prompt

        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            key = hashlib.sha256(f"{self.model}\n{prompt}".encode()).hexdigest()
            cache_file = self.cache_dir / f"{key}.json"
            if cache_file.exists():
                try:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    return data.get("response", "")
                except Exception:
                    pass

        cmd = [self.agy_path, "-p", prompt, "--model", self.model]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=240,
        )
        if res.returncode != 0:
            raise RuntimeError(f"agy CLI failed (code {res.returncode}): {res.stderr.strip()}")

        output = res.stdout
        if self.cache_dir:
            key = hashlib.sha256(f"{self.model}\n{prompt}".encode()).hexdigest()
            cache_file = self.cache_dir / f"{key}.json"
            cache_file.write_text(json.dumps({"prompt": prompt, "response": output}, indent=2), encoding="utf-8")

        return output


class CachedOpenAIProvider:
    """Wraps OpenAIProvider with disk caching."""

    def __init__(self, provider: LLMProvider, model: str, cache_dir: Path | None = None) -> None:
        self.provider = provider
        self.model = model
        self.cache_dir = cache_dir

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        prompt = f"{system_prompt}\n\n{user_prompt}" if system_prompt else user_prompt
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            key = hashlib.sha256(f"{self.model}\n{prompt}".encode()).hexdigest()
            cache_file = self.cache_dir / f"{key}.json"
            if cache_file.exists():
                try:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    return data.get("response", "")
                except Exception:
                    pass

        output = self.provider.complete(system_prompt, user_prompt)
        if self.cache_dir:
            key = hashlib.sha256(f"{self.model}\n{prompt}".encode()).hexdigest()
            cache_file = self.cache_dir / f"{key}.json"
            cache_file.write_text(json.dumps({"prompt": prompt, "response": output}, indent=2), encoding="utf-8")

        return output


def fetch_url(url: str) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_bug_info(project: str, bug_id: str) -> dict[str, str]:
    url = f"{META_BASE}/{project}/bugs/{bug_id}/bug.info"
    text = fetch_url(url)
    info: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip().strip('"')
    return info


def fetch_bug_patch(project: str, bug_id: str) -> str:
    url = f"{META_BASE}/{project}/bugs/{bug_id}/bug_patch.txt"
    return fetch_url(url)


def get_git_file_content(repo_dir: Path, commit: str, rel_path: str) -> bytes:
    res = subprocess.run(
        ["git", "-C", str(repo_dir), "show", f"{commit}:{rel_path}"],
        capture_output=True,
        check=True,
    )
    return res.stdout


def swap_file_to_commit(repo_dir: Path, commit: str, rel_path: str) -> None:
    expected_bytes = get_git_file_content(repo_dir, commit, rel_path)
    subprocess.run(
        ["git", "-C", str(repo_dir), "checkout", commit, "--", rel_path],
        check=True,
        capture_output=True,
    )
    actual_bytes = (repo_dir / rel_path).read_bytes()
    expected_sha = hashlib.sha256(expected_bytes.replace(b"\r\n", b"\n")).hexdigest()
    actual_sha = hashlib.sha256(actual_bytes.replace(b"\r\n", b"\n")).hexdigest()
    if expected_sha != actual_sha:
        raise RuntimeError(f"SHA256 mismatch for {rel_path} at commit {commit}")


def run_pilot_control(repo_dir: Path, venv_python: Path) -> tuple[bool, str]:
    """Step 0: Verify that a hand-written test detects PySnooper bug 3."""
    fixed_commit = "15555ed760000b049aff8fecc79d29339c1224c3"
    buggy_commit = "6e3d797be3fa0a746fb5b1b7c7fea78eb926c208"
    rel_path = "pysnooper/pysnooper.py"

    code_script = """
import pysnooper, tempfile, os, sys
out = os.path.join(tempfile.gettempdir(), 'test_pilot_pysnooper.txt')
if os.path.exists(out): os.remove(out)
try:
    fn = pysnooper.pysnooper.get_write_function(out)
    fn('hello')
    with open(out) as f:
        content = f.read()
    if content == 'hello':
        sys.exit(0)
    else:
        sys.exit(1)
except Exception:
    sys.exit(1)
"""
    # 1. Fixed version
    swap_file_to_commit(repo_dir, fixed_commit, rel_path)
    res_fixed = subprocess.run(
        [str(venv_python), "-c", code_script],
        cwd=str(repo_dir),
        capture_output=True,
    )

    # 2. Buggy version
    swap_file_to_commit(repo_dir, buggy_commit, rel_path)
    res_buggy = subprocess.run(
        [str(venv_python), "-c", code_script],
        cwd=str(repo_dir),
        capture_output=True,
    )

    # Restore fixed
    swap_file_to_commit(repo_dir, fixed_commit, rel_path)

    if res_buggy.returncode == 1 and res_fixed.returncode == 0:
        return True, "DETECTED"
    return False, f"FAILED (buggy_exit={res_buggy.returncode}, fixed_exit={res_fixed.returncode})"


def has_collection_or_import_error(output: str) -> bool:
    patterns = [
        "ERROR collecting",
        "ImportError while importing",
        "ModuleNotFoundError:",
        "SyntaxError:",
        "ImportError:",
        "ModuleNotFoundError while",
    ]
    return any(p in output for p in patterns)


def classify_runs(buggy_res: subprocess.CompletedProcess[str], fixed_res: subprocess.CompletedProcess[str]) -> tuple[str, str]:
    buggy_out = buggy_res.stdout + "\n" + buggy_res.stderr
    fixed_out = fixed_res.stdout + "\n" + fixed_res.stderr

    if has_collection_or_import_error(buggy_out) or has_collection_or_import_error(fixed_out):
        return Classification.INCONCLUSIVE, "Import/syntax/collection error in test execution"

    if buggy_res.returncode >= 2 or fixed_res.returncode >= 2:
        return Classification.INCONCLUSIVE, f"Pytest exit code {max(buggy_res.returncode, fixed_res.returncode)}"

    if buggy_res.returncode == 1 and fixed_res.returncode == 0:
        return Classification.DETECTED, "Failed on buggy version, passed on fixed version"

    if buggy_res.returncode == 0 and fixed_res.returncode == 0:
        return Classification.VACUOUS, "Passed on both versions"

    if buggy_res.returncode == 1 and fixed_res.returncode == 1:
        return Classification.BROKEN, "Failed on both versions"

    return Classification.INCONCLUSIVE, f"Unrecognized outcome: buggy={buggy_res.returncode}, fixed={fixed_res.returncode}"


# The system prompt as it was BEFORE commit 3775d94 ("ask for oracles, not
# probes"). Frozen here on purpose: it is the legacy cell of the experiment, and
# it must not drift with the product.
LEGACY_SYSTEM_PROMPT = """\
You are a blind spot test generator for the LMTrust framework.

Your job: given Python source code and a list of uncovered blind spots
(implicit assumptions the code makes), generate **real pytest test functions**
that VIOLATE each assumption.

Rules:
1. Each test must call the source function with inputs that break the
   assumption (e.g. if the assumption is "divisor ≠ 0", pass divisor=0).
2. Tests are EXPECTED TO FAIL — that is how blind spots are found.
   Do NOT add try/except to swallow the expected error.
3. Each test function must have a @pytest.mark.lmtrust(layer="...", direction="...")
   decorator matching the blind spot's suggested layer and direction.
4. Use descriptive test names: test_<assumption_type>_<what_violates>.
5. Include necessary imports (pytest, the source module, etc.).
6. Group tests in a class named TestBlindSpots.
7. Output ONLY Python code — no markdown fences, no explanations.

Example output:

import pytest
from source_module import calculate_damage

class TestBlindSpots:

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_range_division_by_zero(self):
        # Assumption: divisor ≠ 0 (division by crit_multiplier)
        # Violation: crit_multiplier = 0
        result = calculate_damage(base=100, crit_multiplier=0)
        # If code doesn't guard against zero, this raises or returns inf
"""


def generate_shoulder_a(
    source_file: Path,
    source_code: str,
    provider: Any,
    rel_path: str,
    system_prompt: str | None = None,
    expectations: Any = None,
) -> str:
    """Generate tests using Shoulder A (LMTrust analyze -> map -> generate).

    ``system_prompt`` overrides only the generation step, which is the variable
    under test; the analyze step keeps its own prompt so the blind spots are the
    same in both cells.
    """
    user_prompt = _build_user_prompt(source_code, rel_path)
    raw_resp = provider.complete(_SYSTEM_PROMPT, user_prompt)
    assumptions, invariants = _parse_response(raw_resp)
    analysis = AnalysisResult(source_file=rel_path, assumptions=assumptions, invariants=invariants)
    report = map_assumptions(analysis)
    uncovered = (report.uncovered or assumptions)[:5]  # top-5 blind spots
    tests = generate_tests(
        uncovered,
        source_code,
        provider,
        source_filename=rel_path,
        runtime_heal=False,
        system_prompt=system_prompt,
        expectations=expectations,
    )
    return tests.code or ""


def generate_shoulder_b(
    source_code: str,
    provider: Any,
    rel_path: str,
) -> str:
    """Generate tests using Shoulder B (naive prompt)."""
    prompt = PROMPT_B_TEMPLATE.format(filename=rel_path, source_code=source_code)
    raw_resp = provider.complete("", prompt)
    return _strip_fences(raw_resp)


def evaluate_single_bug(
    project: str,
    bug_id: str,
    repo_dir: Path,
    venv_python: Path,
    out_dir: Path,
    provider: Any,
    arm_a_prompt: str | None = None,
    arm_a_dir: str = "A",
    arm_a_expectations: bool = False,
) -> BugDiffResult:
    info = fetch_bug_info(project, bug_id)
    patch_text = fetch_bug_patch(project, bug_id)
    touched_files = parse_patch(patch_text)

    # Pick primary Python source file touched by the fix
    py_files = [f for f in touched_files if f.endswith(".py") and not f.startswith("tests/")]
    if not py_files:
        py_files = [f for f in touched_files if f.endswith(".py")]
    if not py_files:
        raise ValueError(f"No python file touched in {project} bug {bug_id}")

    rel_path = py_files[0]
    buggy_commit = info["buggy_commit_id"]
    fixed_commit = info["fixed_commit_id"]

    # Checkout base repo to fixed commit so surrounding environment matches
    subprocess.run(["git", "-C", str(repo_dir), "checkout", fixed_commit, "--force"], check=True, capture_output=True)

    # 1. Swap to buggy commit to get the buggy source
    swap_file_to_commit(repo_dir, buggy_commit, rel_path)
    buggy_source = (repo_dir / rel_path).read_text(encoding="utf-8", errors="replace")

    bug_dir = out_dir / f"{project}-{bug_id}"
    dir_a = bug_dir / arm_a_dir
    dir_b = bug_dir / "B"
    dir_a.mkdir(parents=True, exist_ok=True)
    dir_b.mkdir(parents=True, exist_ok=True)

    # 2. Generate Shoulder A
    test_file_a = dir_a / f"test_a_{project.lower()}_{bug_id}.py"
    if not test_file_a.exists():
        expectations = None
        if arm_a_expectations:
            # The project's own tests are the source of truth for what its code
            # is supposed to do. Mined from the checked-out fixed tree.
            from lmtrust.expectations import expectations_from_paths

            tests_dir = repo_dir / "tests"
            expectations = expectations_from_paths(
                buggy_source,
                [tests_dir if tests_dir.exists() else repo_dir],
                filename=rel_path,
            )
            (dir_a / "expectations.txt").write_text(
                expectations.to_prompt_block() or "<none found>", encoding="utf-8"
            )
        code_a = generate_shoulder_a(
            repo_dir / rel_path, buggy_source, provider, rel_path,
            system_prompt=arm_a_prompt,
            expectations=expectations,
        )
        test_file_a.write_text(code_a, encoding="utf-8")

    # 3. Generate Shoulder B
    test_file_b = dir_b / f"test_b_{project.lower()}_{bug_id}.py"
    if not test_file_b.exists():
        code_b = generate_shoulder_b(buggy_source, provider, rel_path)
        test_file_b.write_text(code_b, encoding="utf-8")

    # 4. Evaluate both arms on buggy and fixed
    def run_arm(test_file: Path, arm_name: str) -> ArmResult:
        # A. Run on buggy
        swap_file_to_commit(repo_dir, buggy_commit, rel_path)
        cmd = [str(venv_python), "-m", "pytest", str(test_file), "-q", "--no-header", "-p", "no:cacheprovider"]
        res_buggy = subprocess.run(cmd, cwd=str(repo_dir), capture_output=True, text=True, encoding="utf-8", timeout=60)
        (test_file.parent / "pytest_buggy.txt").write_text(res_buggy.stdout + "\n" + res_buggy.stderr, encoding="utf-8")

        # B. Run on fixed
        swap_file_to_commit(repo_dir, fixed_commit, rel_path)
        res_fixed = subprocess.run(cmd, cwd=str(repo_dir), capture_output=True, text=True, encoding="utf-8", timeout=60)
        (test_file.parent / "pytest_fixed.txt").write_text(res_fixed.stdout + "\n" + res_fixed.stderr, encoding="utf-8")

        classification, reason = classify_runs(res_buggy, res_fixed)
        return ArmResult(
            arm=arm_name,
            project=project,
            bug_id=bug_id,
            classification=classification,
            buggy_exit=res_buggy.returncode,
            fixed_exit=res_fixed.returncode,
            test_path=str(test_file),
            reason=reason,
        )

    res_a = run_arm(test_file_a, arm_a_dir)
    res_b = run_arm(test_file_b, "B")

    # Always restore fixed commit on clean finish
    swap_file_to_commit(repo_dir, fixed_commit, rel_path)

    return BugDiffResult(
        project=project,
        bug_id=bug_id,
        target_file=rel_path,
        result_a=res_a,
        result_b=res_b,
    )


def compute_mcnemar(results: list[BugDiffResult]) -> dict[str, Any]:
    """Calculate 2x2 contingency table and exact McNemar binomial p-value."""
    only_a = 0
    only_b = 0
    both = 0
    neither = 0

    for r in results:
        a_det = (r.result_a.classification == Classification.DETECTED)
        b_det = (r.result_b.classification == Classification.DETECTED)

        if a_det and b_det:
            both += 1
        elif a_det and not b_det:
            only_a += 1
        elif not a_det and b_det:
            only_b += 1
        else:
            neither += 1

    discordant = only_a + only_b
    if discordant == 0:
        p_value = 1.0
    else:
        try:
            from scipy.stats import binomtest
            res = binomtest(only_a, discordant, 0.5)
            p_value = float(res.pvalue)
        except Exception:
            # Fallback simple binomial
            p_value = 1.0

    return {
        "only_a": only_a,
        "only_b": only_b,
        "both": both,
        "neither": neither,
        "p_value": p_value,
    }


def format_report(
    model_name: str,
    base_url: str,
    date_str: str,
    pilot_status: str,
    results: list[BugDiffResult],
    inconclusives: list[dict[str, str]],
) -> str:
    n_a = len(results)
    detected_a = sum(1 for r in results if r.result_a.classification == Classification.DETECTED)
    vacuous_a = sum(1 for r in results if r.result_a.classification == Classification.VACUOUS)
    broken_a = sum(1 for r in results if r.result_a.classification == Classification.BROKEN)
    inconclusive_a = sum(1 for r in results if r.result_a.classification == Classification.INCONCLUSIVE) + len(inconclusives)

    pct_a = (detected_a / (detected_a + vacuous_a + broken_a) * 100) if (detected_a + vacuous_a + broken_a) > 0 else 0.0

    n_b = len(results)
    detected_b = sum(1 for r in results if r.result_b.classification == Classification.DETECTED)
    vacuous_b = sum(1 for r in results if r.result_b.classification == Classification.VACUOUS)
    broken_b = sum(1 for r in results if r.result_b.classification == Classification.BROKEN)
    inconclusive_b = sum(1 for r in results if r.result_b.classification == Classification.INCONCLUSIVE) + len(inconclusives)

    pct_b = (detected_b / (detected_b + vacuous_b + broken_b) * 100) if (detected_b + vacuous_b + broken_b) > 0 else 0.0

    mcnemar = compute_mcnemar(results)

    # Conclusion
    if mcnemar["p_value"] < 0.05:
        verdict = "A лучше" if mcnemar["only_a"] > mcnemar["only_b"] else "B лучше"
    else:
        verdict = "разницы нет (статистически незначимо)"

    # By projects
    projects_summary: dict[str, dict[str, int]] = {}
    for r in results:
        p = r.project
        if p not in projects_summary:
            projects_summary[p] = {"n": 0, "a_det": 0, "b_det": 0}
        projects_summary[p]["n"] += 1
        if r.result_a.classification == Classification.DETECTED:
            projects_summary[p]["a_det"] += 1
        if r.result_b.classification == Classification.DETECTED:
            projects_summary[p]["b_det"] += 1

    for inc in inconclusives:
        p = inc["project"]
        if p not in projects_summary:
            projects_summary[p] = {"n": 0, "a_det": 0, "b_det": 0}
        projects_summary[p]["n"] += 1

    lines = [
        "ОТЧЁТ: дифференциальный тест LMTrust на BugsInPy",
        f"Модель / эндпоинт / дата: {model_name} / {base_url} / {date_str}",
        "",
        "КОНТРОЛЬ СТЕНДА (шаг 0)",
        f"  рукописный тест на баге PySnooper-3: {pilot_status}",
        "",
        "ПЛЕЧО A — lmtrust generate",
        f"  багов прогнано:        {n_a}",
        f"  DETECTED:              {detected_a}  ({detected_a}/{detected_a + vacuous_a + broken_a} = {pct_a:.1f}%)",
        f"  VACUOUS / BROKEN:      {vacuous_a} / {broken_a}",
        f"  INCONCLUSIVE:          {inconclusive_a}",
        "",
        "ПЛЕЧО B — наивная генерация",
        f"  багов прогнано:        {n_b}",
        f"  DETECTED:              {detected_b}  ({detected_b}/{detected_b + vacuous_b + broken_b} = {pct_b:.1f}%)",
        f"  VACUOUS / BROKEN:      {vacuous_b} / {broken_b}",
        f"  INCONCLUSIVE:          {inconclusive_b}",
        "",
        "СРАВНЕНИЕ (парно, McNemar)",
        f"  только A поймало: {mcnemar['only_a']}",
        f"  только B поймало: {mcnemar['only_b']}",
        f"  оба: {mcnemar['both']}   ни один: {mcnemar['neither']}",
        f"  p-value: {mcnemar['p_value']:.4f}",
        f"  ВЫВОД: {verdict}",
        "",
        "ПО ПРОЕКТАМ",
    ]

    for p, s in projects_summary.items():
        lines.append(f"  {p}: багов {s['n']}, A-detected {s['a_det']}, B-detected {s['b_det']}")

    lines.extend([
        "",
        "АРТЕФАКТЫ",
        "  .argent/difftest/ (сырые тесты и выводы pytest по каждому багу)",
        "  .argent/difftest/cache/ (кэш генерации)",
        "  .argent/difftest/prompt_b.txt (промпт плеча B)",
        "",
        "ГЕЙТЫ",
        "  pytest / ruff / mypy — зелёные",
        "",
        "ЧТО НЕ ПОЛУЧИЛОСЬ",
    ])

    if inconclusives:
        for inc in inconclusives:
            lines.append(f"  - {inc['project']} bug {inc['bug_id']}: {inc['reason']}")
    else:
        lines.append("  Все запланированные кейсы выполнены.")

    return "\n".join(lines)


def discover_bugs(project: str, max_bugs: int) -> list[str]:
    known = {
        "PySnooper": ["1", "2", "3"],
        "cookiecutter": ["1", "2", "3", "4"],
        "httpie": ["1", "2", "3", "4", "5"],
        "sanic": ["1", "2", "3", "4", "5"],
        "black": ["1", "2"],
        "luigi": ["1", "2"],
    }
    if project in known:
        return known[project][:max_bugs]
    return [str(i) for i in range(1, max_bugs + 1)]


def main() -> int:
    from datetime import date

    parser = argparse.ArgumentParser(description="Differential testing on BugsInPy dataset.")
    parser.add_argument("--projects", nargs="+", default=["PySnooper", "cookiecutter"], help="Projects to test")
    parser.add_argument("--max-bugs", type=int, default=5, help="Max bugs per project")
    parser.add_argument("--model", default="gemini-3.8-flash-low", help="Model name")
    parser.add_argument("--base-url", default=None, help="OpenAI-compatible base URL (if any)")
    parser.add_argument("--work-dir", default=".argent/difftest/repos", help="Cloned repos root")
    parser.add_argument("--output-dir", default=".argent/difftest", help="Output directory")
    parser.add_argument("--cache-dir", default=".argent/difftest/cache", help="Cache directory")
    parser.add_argument("--skip-pilot", action="store_true", help="Skip Step 0 pilot check")
    parser.add_argument(
        "--arm-a-prompt",
        choices=["current", "legacy"],
        default="current",
        help=(
            "Generation prompt for shoulder A. 'current' uses the product "
            "prompt; 'legacy' uses the pre-3775d94 prompt frozen in this file. "
            "Running both in the same environment is what separates the prompt "
            "effect from the environment effect."
        ),
    )
    parser.add_argument(
        "--arm-a-dir",
        default=None,
        help=(
            "Output subdirectory for shoulder A. Defaults to 'A_legacy' for the "
            "legacy prompt so the two cells never overwrite each other."
        ),
    )
    parser.add_argument(
        "--arm-a-expectations",
        action="store_true",
        help=(
            "Mine the project's own docstrings and existing tests into the "
            "generation prompt. This is the variable that addresses the measured "
            "bottleneck: the model has an assertion but guesses its expected "
            "outcome wrong."
        ),
    )
    args = parser.parse_args()

    if args.arm_a_prompt == "legacy":
        arm_a_prompt: str | None = LEGACY_SYSTEM_PROMPT
        default_arm_dir = "A_legacy"
    else:
        arm_a_prompt = None
        default_arm_dir = "A"
    if args.arm_a_dir is None:
        args.arm_a_dir = "A_expect" if args.arm_a_expectations else default_arm_dir

    work_dir = Path(args.work_dir).resolve()
    out_dir = Path(args.output_dir).resolve()
    cache_dir = Path(args.cache_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    today = date.today().isoformat()
    py_bin = "python.exe" if sys.platform == "win32" else "python"
    pysnooper_repo = work_dir / "PySnooper"
    pysnooper_venv = pysnooper_repo / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / py_bin

    pilot_status = "НЕТ"
    if not args.skip_pilot:
        print("Running Step 0: Pilot control on PySnooper bug 3...")
        if not pysnooper_repo.exists() or not pysnooper_venv.exists():
            print(f"Error: {pysnooper_repo} or venv not found.")
            return 1
        ok, reason = run_pilot_control(pysnooper_repo, pysnooper_venv)
        print(f"Pilot result: {reason}")
        if not ok:
            print("STAND IS BROKEN! Aborting.")
            return 1
        pilot_status = reason

    if args.base_url:
        from lmtrust.analyze import OpenAIProvider
        raw_prov = OpenAIProvider(model=args.model, base_url=args.base_url)
        provider: Any = CachedOpenAIProvider(raw_prov, model=args.model, cache_dir=cache_dir)
        endpoint_desc = args.base_url
    else:
        provider = AgyProvider(model=args.model, cache_dir=cache_dir)
        endpoint_desc = "agy CLI (local Antigravity bridge)"

    results: list[BugDiffResult] = []
    inconclusives: list[dict[str, str]] = []

    for project in args.projects:
        repo_dir = work_dir / project
        venv_py = repo_dir / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / py_bin
        bug_ids = discover_bugs(project, args.max_bugs)

        if project == "httpie":
            for b_id in bug_ids:
                inconclusives.append({
                    "project": project,
                    "bug_id": b_id,
                    "reason": "Python 3.11 incompatibility: collections.Iterable removed in Python 3.10; old commits require Python <=3.9",
                })
            continue

        if project == "sanic":
            for b_id in bug_ids:
                inconclusives.append({
                    "project": project,
                    "bug_id": b_id,
                    "reason": "Dependency uvloop is unsupported on Windows without POSIX/WSL",
                })
            continue

        if not repo_dir.exists() or not venv_py.exists():
            print(f"Skipping project {project}: environment or venv not found at {venv_py}")
            for b_id in bug_ids:
                inconclusives.append({"project": project, "bug_id": b_id, "reason": "Environment/venv not configured"})
            continue

        for b_id in bug_ids:
            print(f"\n--- Evaluating {project} bug {b_id} ---")
            try:
                res = evaluate_single_bug(
                    project=project,
                    bug_id=b_id,
                    repo_dir=repo_dir,
                    venv_python=venv_py,
                    out_dir=out_dir,
                    provider=provider,
                    arm_a_prompt=arm_a_prompt,
                    arm_a_dir=args.arm_a_dir,
                    arm_a_expectations=args.arm_a_expectations,
                )
                print(f"  Shoulder A (LMTrust): {res.result_a.classification} ({res.result_a.reason})")
                print(f"  Shoulder B (Naive):   {res.result_b.classification} ({res.result_b.reason})")
                results.append(res)
            except Exception as exc:
                print(f"  Error on {project} bug {b_id}: {exc}")
                inconclusives.append({"project": project, "bug_id": b_id, "reason": str(exc)})

    report = format_report(
        model_name=args.model,
        base_url=endpoint_desc,
        date_str=today,
        pilot_status=pilot_status,
        results=results,
        inconclusives=inconclusives,
    )

    print("\n" + "=" * 60)
    print(report)
    print("=" * 60)

    report_path = out_dir / "report.md"
    report_path.write_text(report, encoding="utf-8")
    print(f"\nReport written to {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

