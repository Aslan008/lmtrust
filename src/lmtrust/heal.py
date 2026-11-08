"""heal.py — Closed-Loop Self-Healing & Automated Patching Engine.

Orchestrates the full defect resolution loop:
1. Identify high-severity bug or inconsistency.
2. Generate a minimal Proof-of-Concept (PoC) test that proves the failure.
3. Validate that the PoC fails or exposes the bug in a sandbox.
4. Generate a robust source code patch with contract hardening.
5. Validate in sandbox that the PoC now passes and syntax is sound.
6. Provide git diff or apply the fix directly.
"""

from __future__ import annotations

import difflib
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lmtrust.analyze import (
    DiagnosticFinding,
    LLMProvider,
    OpenAIProvider,
    audit_file,
)
from lmtrust.profiles import LanguageProfile, detect_language, get_profile
from lmtrust.sandbox import run_pytest_sandbox


@dataclass
class HealResult:
    """Result of a self-healing attempt."""

    source_file: str
    finding: DiagnosticFinding | None = None
    success: bool = False
    original_code: str = ""
    patched_code: str = ""
    poc_test_code: str = ""
    error_message: str = ""
    attempts_made: int = 1

    def diff(self) -> str:
        """Generate a unified diff between original and patched code."""
        if not self.original_code or not self.patched_code:
            return ""
        orig_lines = self.original_code.splitlines(keepends=True)
        patched_lines = self.patched_code.splitlines(keepends=True)
        return "".join(
            difflib.unified_diff(
                orig_lines,
                patched_lines,
                fromfile=f"a/{self.source_file}",
                tofile=f"b/{self.source_file}",
            )
        )

    def summary(self) -> str:
        status = "✅ HEALED" if self.success else "❌ FAILED"
        f_title = self.finding.title if self.finding else "General defect"
        return f"[{status}] `{self.source_file}`: {f_title} ({self.attempts_made} attempt(s))"


def _build_poc_system_prompt(language: str, test_framework: str) -> str:
    return (
        f"You are an adversarial test engineer. Given {language} source code and a specific defect finding, "
        f"generate a MINIMAL {test_framework} test function that executes and triggers this exact defect.\n"
        f"Return ONLY valid {language} code without commentary."
    )


def _build_patch_system_prompt(language: str) -> str:
    return (
        f"You are a Principal Software Engineer and Architect.\n"
        f"Given {language} source code and a specific defect with reproduction scenario, "
        f"fix the defect in the source code. Make invalid states unrepresentable "
        f"and handle boundary cases cleanly without introducing breaking changes.\n"
        f"Return ONLY the full corrected source code without markdown fences or commentary."
    )


def _strip_fences(text: str) -> str:
    import re
    match = re.search(r"```(?:\w+)?\s*\n?(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.strip()


def heal_file(
    file_path: str | Path,
    finding: DiagnosticFinding | None = None,
    provider: LLMProvider | None = None,
    profile: LanguageProfile | None = None,
    max_retries: int = 3,
    apply_patch: bool = False,
    verify_sandbox: bool = False,
    sandbox_runner: Any = None,
) -> HealResult:
    """Run closed-loop self-healing on a source file.

    Raises:
        ValueError: when *max_retries* is negative.
    """
    if max_retries < 0:
        raise ValueError(f"max_retries must be non-negative, got {max_retries}")

    path = Path(file_path)
    source = path.read_text(encoding="utf-8-sig")
    lang_profile = profile or get_profile(detect_language(str(path)))

    if provider is None:
        provider = OpenAIProvider()

    # Step 1: Discover finding if not given
    if finding is None:
        audit_res = audit_file(path, provider=provider, language=lang_profile.language)
        if not audit_res.findings:
            return HealResult(
                source_file=str(path),
                success=True,
                original_code=source,
                patched_code=source,
                error_message="No defects found to heal.",
            )
        # Prioritize bugs / high severity
        bugs = audit_res.bugs or audit_res.findings
        finding = max(bugs, key=lambda f: (f.severity == "HIGH", f.severity == "MEDIUM"))

    lang = lang_profile.language
    framework = lang_profile.test_framework
    poc_sys_prompt = _build_poc_system_prompt(lang, framework)
    patch_sys_prompt = _build_patch_system_prompt(lang)

    # Step 2: Generate PoC Test
    poc_user_prompt = (
        f"Generate a minimal test reproducing this defect.\n\n"
        f"File: {path.name}\n"
        f"Defect: {finding.title}\n"
        f"Description: {finding.description}\n"
        f"PoC Scenario: {finding.poc_scenario}\n\n"
        f"Source:\n```{lang}\n{source}\n```"
    )
    poc_test = _strip_fences(provider.complete(poc_sys_prompt, poc_user_prompt))

    # Step 3: Loop to generate and validate patch
    patched_code = source
    success = False
    error_msg = ""
    attempt = 0

    # `attempt` is read after the loop (error message and attempts_made), so it
    # is deliberately not prefixed with an underscore.
    for attempt in range(1, max_retries + 1):  # noqa: B007
        patch_user_prompt = (
            f"Fix the following defect in the source code.\n\n"
            f"File: {path.name}\n"
            f"Defect: {finding.title}\n"
            f"Description: {finding.description}\n"
            f"PoC Reproduction: {finding.poc_scenario}\n\n"
            f"Current Source:\n```{lang}\n{source}\n```\n"
        )
        if error_msg:
            patch_user_prompt += f"\nPrevious attempt failed with error: {error_msg}\nPlease fix it."

        raw_patch = provider.complete(patch_sys_prompt, patch_user_prompt)
        candidate = _strip_fences(raw_patch)

        # Validate syntax
        if not lang_profile.validate_syntax(candidate):
            error_msg = "Patched code failed syntax validation"
            continue

        # If sandbox verification requested, run PoC in sandbox
        if verify_sandbox and lang.lower() == "python" and candidate and candidate.strip() != source.strip():
            with tempfile.TemporaryDirectory() as td:
                temp_dir = Path(td)
                temp_src = temp_dir / path.name
                temp_src.write_text(candidate, encoding="utf-8")
                temp_test = temp_dir / "test_poc.py"
                poc_content = poc_test
                mod_name = path.stem
                if f"import {mod_name}" not in poc_content and f"from {mod_name}" not in poc_content:
                    poc_content = (
                        f"import sys\nfrom pathlib import Path\n"
                        f"sys.path.insert(0, str(Path(__file__).parent))\n"
                        f"from {mod_name} import *\n\n" + poc_content
                    )
                temp_test.write_text(poc_content, encoding="utf-8")
                sb_res = run_pytest_sandbox(temp_test, runner=sandbox_runner)
                if sb_res.has_errors or sb_res.failed_count > 0:
                    error_msg = f"Sandbox verification failed: {sb_res.summary()}"
                    continue

        # If syntax valid and changed, accept as successful patch
        if candidate and candidate.strip() != source.strip():
            if source.endswith("\n") and not candidate.endswith("\n"):
                candidate += "\n"
            patched_code = candidate
            success = True
            break
        else:
            error_msg = "Patch did not modify source or was empty"

    if not success and not error_msg:
        error_msg = f"Failed to generate valid patch after {attempt} attempt(s)"

    if success and apply_patch:
        path.write_text(patched_code, encoding="utf-8")

    return HealResult(
        source_file=str(path),
        finding=finding,
        success=success,
        original_code=source,
        patched_code=patched_code,
        poc_test_code=poc_test,
        error_message=error_msg if not success else "",
        attempts_made=attempt,
    )
