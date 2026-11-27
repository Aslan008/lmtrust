"""generate.py — Step 3: Generate test functions for each blind spot.

Takes the uncovered blind spots from :mod:`lmtrust.map` plus the original
source code and asks an LLM to generate **real** pytest test functions
that violate each assumption.  The generated tests are expected to fail —
that is how blind spots are found.

The module reuses the ``LLMProvider`` abstraction from :mod:`lmtrust.analyze`
so any provider (OpenAI, Ollama, custom callable) works here too.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from lmtrust.analyze import (
    AnalysisResult,
    LLMProvider,
    _strip_fences,
)
from lmtrust.coverage import CoverageMatrix
from lmtrust.map import BlindSpot, map_assumptions
from lmtrust.profile import LanguageProfile
from lmtrust.sandbox import (
    PytestError,
    format_errors_for_prompt,
    run_pytest_sandbox,
)

# ─── Constants ───────────────────────────────────────────────────────────────

MAX_RETRIES = 3
"""Maximum number of LLM retry attempts when self-healing syntax errors."""


# ─── Exceptions ───────────────────────────────────────────────────────────────


class GenerateError(Exception):
    """Raised when the LLM response cannot be parsed as Python code."""


# ─── Data Structures ───────────────────────────────────────────────────────────


@dataclass
class GeneratedTests:
    """Result of generating blind-spot tests."""

    code: str                       # full Python test-file content
    test_count: int                 # number of test functions found
    blind_spots_covered: int       # how many uncovered blind spots have tests
    markers: list[tuple[str, str]] = field(default_factory=list)
    # (layer, direction) pairs extracted from generated markers

    @property
    def is_valid_python(self) -> bool:
        """True if the generated code parses without SyntaxError."""
        if self.code is None:
            return False
        try:
            ast.parse(self.code)
            return True
        except SyntaxError:
            return False

    def summary(self) -> str:
        return (
            f"Generated {self.test_count} test(s) "
            f"for {self.blind_spots_covered} blind spot(s)"
        )

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "test_count": self.test_count,
            "blind_spots_covered": self.blind_spots_covered,
            "markers": self.markers,
            "is_valid_python": self.is_valid_python,
        }


# ─── Prompt Construction ───────────────────────────────────────────────────────


_SYSTEM_PROMPT = """\
You are a blind spot test generator for the LMTrust framework.

Your job: given Python source code and a list of uncovered blind spots
(implicit assumptions the code makes), generate **real pytest test functions**
that would CATCH a violation of each assumption.

THE ONE RULE THAT MATTERS: every test must be an ORACLE, never a probe.

  - An oracle asserts the RESULT the code is supposed to produce when the
    assumption is violated. It passes on correct code and fails on code that
    breaks the promise, which is what makes it able to find a bug.
  - A probe only calls the function with a violating input and lets whatever
    happens fail the test. It fails on correct code too, so it cannot tell a
    working guard from a bug — it proves nothing.

Rules:
1. Every test must contain at least one assertion, or a pytest.raises block
   naming the deliberate error the code should raise.
2. NEVER write a test that only calls the function and relies on it raising.
   A bare `calculate_damage(base=100, crit_multiplier=0)` with no assertion is
   forbidden — that is a probe.
3. Assert what the code SHOULD do, judged from the assumption and the function's
   documented intent — not what it happens to do right now. If the current
   output contradicts the assumption, the assumption wins.
4. pytest.raises is allowed only when rejecting the input is the correct
   behaviour, and it must name a deliberate exception (ValueError, TypeError,
   ZeroDivisionError, ...). NEVER assert an accidental implementation error:
   pytest.raises(NameError), AttributeError, UnboundLocalError, or a KeyError
   leaking from internals locks the bug in as if it were correct behaviour.
5. Each test function must have a @pytest.mark.lmtrust(layer="...", direction="...")
   decorator matching the blind spot's suggested layer and direction.
6. Use descriptive test names: test_<assumption_type>_<what_violates>.
7. Include necessary imports (pytest, the source module, etc.).
8. Group tests in a class named TestBlindSpots.
9. Output ONLY Python code — no markdown fences, no explanations.

Example output:

import pytest
from source_module import calculate_damage

class TestBlindSpots:

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_range_zero_divisor_rejected(self):
        # Assumption: divisor ≠ 0 (division by crit_multiplier)
        # Violation: crit_multiplier = 0 must be rejected, not produce inf
        with pytest.raises(ValueError):
            calculate_damage(base=100, crit_multiplier=0)

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_range_zero_divisor_uses_documented_fallback(self):
        # Assumption: divisor ≠ 0 (division by crit_multiplier)
        # Violation: a zero divisor yields the documented 1.0 multiplier
        assert calculate_damage(base=100, crit_multiplier=0) == 100.0
"""


def _build_generation_prompt(
    blind_spots: list[BlindSpot],
    source_code: str,
    source_filename: str = "source.py",
    module_import: str = "",
    profile: LanguageProfile | None = None,
    expectations_block: str = "",
) -> str:
    """Build the user prompt with source code and blind spot list.

    Parameters
    ----------
    module_import
        The correct import path for the source module
        (e.g. ``"from lmtrust.coverage import analyze_coverage"``
        or ``"using MyProject;"``).
        If provided, the LLM is instructed to use this exact import
        instead of guessing.
    profile
        Optional LanguageProfile. When provided, uses the profile's
        language for code fences and test framework references.
    expectations_block
        Pre-rendered statement of intended behaviour (docstrings and existing
        tests). Placed before the blind spots so the model asserts what the
        project says instead of guessing — guessing is what produced tests that
        fail on correct code.
    """
    # Determine language-specific text
    if profile is not None:
        lang = profile.language
        fence_lang = "csharp" if lang == "csharp" else lang
        test_framework = profile.test_framework
        if lang == "csharp":
            marker_syntax = "[Lmtrust(Layer=..., Direction=...)] attribute"
        elif lang == "rust":
            marker_syntax = '#[lmtrust(layer = "...", direction = "...")] attribute'
        elif lang in ("cpp", "c++"):
            marker_syntax = "[[lmtrust(layer = \"...\", direction = \"...\")]] attribute or TEST(TestSuiteName, ...)"
        else:
            marker_syntax = "@pytest.mark.lmtrust marker"
        test_ref = f"{test_framework} test methods"
        suffix = profile.generation_prompt_suffix(module_import)
    else:
        fence_lang = "python"
        test_framework = "pytest"
        marker_syntax = "@pytest.mark.lmtrust marker"
        test_ref = "Python test file with pytest tests"
        suffix = None

    lines = [
        f"## Source code ({source_filename})",
        "",
        f"```{fence_lang}",
        source_code,
        "```",
        "",
    ]

    if expectations_block:
        lines.extend([expectations_block, ""])

    lines.extend([
        f"## Uncovered blind spots ({len(blind_spots)})",
        "",
        "| # | Severity | Layer | Dir | Function | Assumption | Violation |",
        "|---|----------|-------|-----|----------|------------|-----------|",
    ])

    for i, bs in enumerate(blind_spots, 1):
        a = bs.assumption
        lines.append(
            f"| {i} | {bs.severity} | {bs.layer} | {bs.direction} "
            f"| {a.function} | {a.description} | {a.violation} |"
        )

    lines.extend([
        "",
        f"Generate a complete {test_ref} for each blind spot listed above. "
        "Each test must feed the violating input AND assert the outcome the code "
        "is supposed to produce — a test that only calls the function and waits "
        "for an exception cannot tell a working guard from a bug. "
        f"Include the {marker_syntax}.",
    ])

    # Import section — use profile's suffix if available, else built-in
    if suffix:
        lines.append(suffix)
    elif module_import:
        lines.extend([
            "",
            "## Required import",
            "",
            "Use this exact import to access the source module:",
            f"```{fence_lang}",
            f"{module_import}",
            "```",
            "Do NOT guess the import path — use the one above.",
        ])

    return "\n".join(lines)


# ─── Response Parsing ─────────────────────────────────────────────────────────


def _parse_generated_code(
    response: str, profile: LanguageProfile | None = None,
) -> str:
    """Extract code from the LLM response.

    Strips markdown fences if present, then validates that the result
    is non-empty and has valid syntax.

    When *profile* is provided, uses ``profile.validate_syntax()`` instead
    of the built-in ``ast.parse`` for language-agnostic validation.
    """
    if response is None:
        raise GenerateError(
            "LLM response is None — provider returned no content."
        )
    code = _strip_fences(response)

    # Reject empty / whitespace-only responses
    if not code.strip():
        raise GenerateError(
            "Generated code is empty — LLM returned no code."
        )

    # Validate syntax — via profile or built-in
    if profile is not None:
        if not profile.validate_syntax(code):
            raise GenerateError(
                "Generated code has syntax errors (rejected by profile)"
            )
    else:
        try:
            ast.parse(code)
        except SyntaxError as exc:
            raise GenerateError(
                f"Generated code has syntax errors: {exc}"
            ) from exc

    return code


def _count_test_functions(code: str) -> int:
    """Count ``def test_*`` functions in generated code."""
    if code is None:
        raise TypeError("code must be a string")
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return 0

    count = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            count += 1
    return count


def _extract_markers(code: str) -> list[tuple[str, str]]:
    """Extract (layer, direction) pairs from @pytest.mark.lmtrust markers."""
    markers: list[tuple[str, str]] = []
    pattern = re.compile(
        r'lmtrust\s*\(\s*'
        r'(?:layer\s*=\s*["\'](?P<l1>[^"\']+)["\']\s*,\s*direction\s*=\s*["\'](?P<d1>[^"\']+)["\']|'
        r'direction\s*=\s*["\'](?P<d2>[^"\']+)["\']\s*,\s*layer\s*=\s*["\'](?P<l2>[^"\']+)["\'])'
        r'\s*\)',
        re.DOTALL,
    )
    for match in pattern.finditer(code):
        layer = match.group("l1") or match.group("l2")
        direction = match.group("d1") or match.group("d2")
        markers.append((layer, direction))
    return markers


# ─── Self-Healing Helpers ─────────────────────────────────────────────────────


def _build_retry_prompt(
    error_msg: str,
    previous_code: str,
    original_prompt: str,
    profile: LanguageProfile | None = None,
) -> str:
    """Build a retry prompt when the previous LLM response had syntax errors.

    Parameters
    ----------
    error_msg
        The error message from the failed parse attempt.
    previous_code
        The broken code the LLM produced (truncated to 500 chars for brevity).
    original_prompt
        The original user prompt, appended for context.
    profile
        Optional LanguageProfile for language-specific fence/output text.
    """
    snippet = previous_code[:500] if previous_code else "(empty)"
    if profile is not None:
        if profile.language == "csharp":
            fence_lang = "csharp"
            lang_name = "C#"
        elif profile.language in ("cpp", "c++"):
            fence_lang = "cpp"
            lang_name = "C++"
        else:
            fence_lang = profile.language
            lang_name = profile.language.capitalize()
    else:
        fence_lang = "python"
        lang_name = "Python"
    return (
        f"Your previous response contained an error:\n\n"
        f"  {error_msg}\n\n"
        f"The broken code was:\n\n"
        f"```{fence_lang}\n{snippet}\n```\n\n"
        f"Please fix the error and return the full corrected code.\n"
        f"Output ONLY {lang_name} code — no markdown fences, no explanations.\n\n"
        f"---\nOriginal request:\n{original_prompt}"
    )


def _check_undefined_names(code: str) -> list[str]:
    """Lightweight AST check for potentially undefined names.

    Returns a list of warning messages for names that are *used* (loaded)
    but not imported, defined, or assigned anywhere at module level.

    This is a **heuristic** — false positives are common for function
    parameters, loop variables, and builtins.  Results are advisory only:
    they are appended to the retry prompt to give the LLM more context.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []

    # Collect all defined/imported names
    defined: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                defined.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                defined.add(alias.asname or alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defined.add(node.name)
            for arg in node.args.args + node.args.posonlyargs + node.args.kwonlyargs:
                defined.add(arg.arg)
            if node.args.vararg:
                defined.add(node.args.vararg.arg)
            if node.args.kwarg:
                defined.add(node.args.kwarg.arg)
        elif isinstance(node, ast.ClassDef):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    defined.add(target.id)
        elif isinstance(node, ast.AnnAssign) or isinstance(node, ast.For):
            if isinstance(node.target, ast.Name):
                defined.add(node.target.id)
        elif isinstance(node, ast.With):
            for item in node.items:
                if item.optional_vars and isinstance(item.optional_vars, ast.Name):
                    defined.add(item.optional_vars.id)

    # Builtins and common names always available
    import builtins
    defined.update(dir(builtins))
    defined.update({"self", "cls", "pytest", "True", "False", "None", "__name__"})

    # Find names that are loaded but not defined
    warnings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in defined and not node.id.startswith("_"):
                warnings.append(f"Name '{node.id}' is used but may not be defined")

    return warnings


# ─── Runtime Healing Helpers ───────────────────────────────────────────────────


def _build_runtime_retry_prompt(
    pytest_output: str,
    errors: list[PytestError],
    previous_code: str,
    original_prompt: str,
) -> str:
    """Build a retry prompt when generated tests have runtime errors.

    Parameters
    ----------
    pytest_output
        Raw pytest stdout+stderr (truncated to 3000 chars).
    errors
        Parsed ERROR entries from :func:`lmtrust.sandbox.parse_pytest_output`.
    previous_code
        The broken test code the LLM produced (truncated to 2000 chars).
    original_prompt
        The original user prompt, appended for context.
    """
    error_summary = format_errors_for_prompt(errors)
    snippet = previous_code[:2000] if previous_code else "(empty)"
    return (
        f"Your previous test code has RUNTIME errors when executed:\n\n"
        f"{error_summary}\n\n"
        f"Full pytest output (truncated):\n"
        f"```\n{pytest_output[:3000]}\n```\n\n"
        f"The broken test code was:\n"
        f"```python\n{snippet}\n```\n\n"
        f"Fix the runtime errors (wrong imports, missing fixtures, "
        f"incorrect mock setup, wrong class names, etc.).\n"
        f"Do NOT change the test logic — only fix the infrastructure "
        f"(imports, fixtures, mocks) so the tests can run.\n"
        f"Output ONLY Python code — no markdown fences, no explanations.\n\n"
        f"---\nOriginal request:\n{original_prompt}"
    )


def _runtime_heal_loop(
    code: str,
    provider: LLMProvider,
    original_prompt: str,
    max_retries: int,
    sandbox_runner: Callable | None = None,
    sandbox_dir: str = ".",
    profile: LanguageProfile | None = None,
) -> str:
    """Runtime healing loop: run tests in sandbox, fix ERROR entries, repeat.

    Only heals **ERROR** entries (broken test setup).  **FAILED** entries
    are left alone — they mean a blind spot was found, which is the goal.

    Parameters
    ----------
    code
        Valid (syntax-checked) test code.
    provider
        LLM provider for retry calls.
    original_prompt
        The original generation prompt, for context in retries.
    max_retries
        Maximum number of runtime healing attempts.
    sandbox_runner
        Optional callable to inject instead of ``subprocess.run``
        (for unit testing, Python profile only).
    sandbox_dir
        Directory to write temp test files in.
    profile
        Optional LanguageProfile. When provided, uses ``profile.run_tests()``
        and ``profile.runtime_heal_prompt()`` instead of pytest-specific
        functions.

    Returns
    -------
    str
        Healed test code (best effort after *max_retries*).
    """
    import os
    import tempfile

    # Determine system prompt and file suffix
    if profile is not None:
        sys_prompt = profile.system_prompt()
        file_suffix = profile.file_extension
    else:
        sys_prompt = _SYSTEM_PROMPT
        file_suffix = ".py"

    current_code = code

    for attempt in range(1, max_retries + 1):
        # Write temp file
        fd, temp_name = tempfile.mkstemp(
            prefix="test_heal_", suffix=file_suffix,
            dir=sandbox_dir,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(current_code)
            temp_path = temp_name

            # Run tests — via profile or built-in pytest sandbox
            if profile is not None:
                result = profile.run_tests(temp_path)
            else:
                result = run_pytest_sandbox(
                    temp_path, runner=sandbox_runner,
                )
        finally:
            try:
                os.unlink(temp_name)
            except OSError:
                # Cleanup only. A locked temp file must not fail a run whose
                # result has already been decided.
                pass

        # Clean — no ERROR entries (FAILED is OK)
        if result.is_clean:
            return current_code

        # Has ERROR entries — build retry prompt
        if profile is not None:
            retry_prompt = profile.runtime_heal_prompt(
                result.output, result.errors, current_code, original_prompt,
            )
        else:
            retry_prompt = _build_runtime_retry_prompt(
                result.output, result.errors, current_code, original_prompt,
            )

        # Invalidate cache so broken response isn't served again
        if hasattr(provider, "invalidate"):
            provider.invalidate(sys_prompt, retry_prompt)

        if attempt < max_retries:
            response = provider.complete(sys_prompt, retry_prompt)
            try:
                current_code = _parse_generated_code(response, profile=profile)
            except GenerateError:
                # Syntax broken too — skip, try again next iteration
                continue
        # else: return best effort after all retries

    return current_code


# ─── Public API ───────────────────────────────────────────────────────────────


def generate_tests(
    blind_spots: list[BlindSpot],
    source_code: str,
    provider: LLMProvider,
    source_filename: str = "source.py",
    module_import: str = "",
    runtime_heal: bool = False,
    runtime_max_retries: int = 3,
    sandbox_runner: Callable | None = None,
    sandbox_dir: str = ".",
    profile: LanguageProfile | None = None,
    extra_context: str = "",
    system_prompt: str | None = None,
    expectations: object | None = None,
) -> GeneratedTests:
    """Generate test functions for uncovered blind spots.

    Parameters
    ----------
    blind_spots
        Uncovered blind spots from :class:`lmtrust.map.BlindSpotReport`.
    source_code
        The original source code being tested.
    provider
        Any :class:`lmtrust.analyze.LLMProvider` implementation.
    source_filename
        Filename for context in the prompt.
    module_import
        Correct import path for the source module
        (e.g. ``"from lmtrust.coverage import analyze_coverage"``).
        If provided, the LLM is instructed to use this exact import.
    runtime_heal
        If ``True``, after syntax validation, run the generated tests
        in a sandbox and heal ERROR entries (broken imports,
        missing fixtures) by sending them back to the LLM.
        FAILED entries (blind spots found) are left alone.
    runtime_max_retries
        Maximum number of runtime healing attempts.
    sandbox_runner
        Optional callable to inject instead of ``subprocess.run``
        for the sandbox (for unit testing, Python profile only).
    sandbox_dir
        Directory to write temp test files in during runtime healing.
    profile
        Optional LanguageProfile. When provided, uses profile methods
        for system prompt, syntax validation, test execution, and
        runtime healing instead of Python-specific functions.
    extra_context
        Text appended to the generation prompt. Used by
        :mod:`lmtrust.feedback` to hand surviving mutants to the next
        round, so the extra guidance reuses the retry and healing logic
        here instead of duplicating it.
    system_prompt
        Override the generation system prompt. When ``None`` the profile's
        prompt (or the built-in one) is used. This exists so two prompts can
        be compared through the same code path rather than by
        reimplementing the generator around each of them.
    expectations
        Material stating what the code is supposed to do — a
        :class:`lmtrust.expectations.Expectations` instance (rendered to a
        prompt block) or an already-rendered string. This is the input that
        addresses the measured bottleneck: the model does not lack an
        assertion, it lacks a correct expectation.

    Returns
    -------
    GeneratedTests
    """
    if provider is None:
        raise ValueError(
            "provider is required for generate_tests(). "
            "Pass an LLMProvider instance."
        )

    if not blind_spots:
        return GeneratedTests(
            code="# No uncovered blind spots to generate tests for.\n",
            test_count=0,
            blind_spots_covered=0,
            markers=[],
        )

    # Only generate tests for uncovered blind spots
    uncovered = [bs for bs in blind_spots if not bs.covered]

    if not uncovered:
        return GeneratedTests(
            code="# All blind spots are already covered by existing tests.\n",
            test_count=0,
            blind_spots_covered=0,
            markers=[],
        )

    # Determine system prompt — an explicit override wins, then the profile,
    # then the built-in. The override exists so a prompt can be A/B tested
    # through the real code path instead of a reimplementation of it.
    if system_prompt is not None:
        sys_prompt = system_prompt
    elif profile is not None:
        sys_prompt = profile.system_prompt()
    else:
        sys_prompt = _SYSTEM_PROMPT

    expectations_block = ""
    if expectations is not None:
        render = getattr(expectations, "to_prompt_block", None)
        expectations_block = render() if callable(render) else str(expectations)

    user_prompt = _build_generation_prompt(
        uncovered, source_code, source_filename, module_import, profile=profile,
        expectations_block=expectations_block,
    )
    if extra_context:
        user_prompt = f"{user_prompt}\n\n{extra_context}"

    # ── Phase 1: Syntax healing retry loop ──────────────────────────────────
    current_prompt = user_prompt
    last_error: GenerateError | None = None
    code = ""

    for attempt in range(1, MAX_RETRIES + 1):
        response = provider.complete(sys_prompt, current_prompt)

        try:
            code = _parse_generated_code(response, profile=profile)
        except GenerateError as exc:
            last_error = exc
            if hasattr(provider, "invalidate"):
                provider.invalidate(sys_prompt, current_prompt)

            if attempt < MAX_RETRIES:
                broken_code = _strip_fences(response) if response else ""
                error_detail = str(exc)
                # Append undefined-name warnings if any
                if profile is not None:
                    name_warnings = profile.check_undefined_names(broken_code)
                else:
                    name_warnings = _check_undefined_names(broken_code)
                if name_warnings:
                    error_detail += "\n\nAdditional issues:\n" + "\n".join(
                        f"  - {w}" for w in name_warnings[:5]
                    )
                current_prompt = _build_retry_prompt(
                    error_detail, broken_code, user_prompt, profile=profile,
                )
                continue

            raise GenerateError(
                f"Failed to generate valid code after {MAX_RETRIES} attempts. "
                f"Last error: {last_error}"
            ) from last_error

        break

    # ── Phase 2: Runtime healing loop ──────────────────────────────────────
    if runtime_heal and code:
        code = _runtime_heal_loop(
            code,
            provider,
            user_prompt,
            runtime_max_retries,
            sandbox_runner=sandbox_runner,
            sandbox_dir=sandbox_dir,
            profile=profile,
        )

    # Count tests and extract markers — via profile or built-in
    if profile is not None:
        test_count = profile.count_test_functions(code)
        markers = profile.extract_markers(code)
    else:
        test_count = _count_test_functions(code)
        markers = _extract_markers(code)

    return GeneratedTests(
        code=code,
        test_count=test_count,
        blind_spots_covered=len(uncovered),
        markers=markers,
    )


def generate_file(
    source_path: str | Path,
    analysis_result: AnalysisResult,
    coverage_matrix: CoverageMatrix | None = None,
    provider: LLMProvider | None = None,
    output_dir: str | Path = "tests/",
    module_import: str = "",
    runtime_heal: bool = False,
    runtime_max_retries: int = 3,
    sandbox_runner: Callable | None = None,
    profile: LanguageProfile | None = None,
    expectations: object | None = None,
) -> GeneratedTests:
    """End-to-end: analyze → map → generate tests for a source file.

    Parameters
    ----------
    source_path
        Path to the source file.
    analysis_result
        Pre-computed analysis result from :func:`lmtrust.analyze.analyze_file`.
    coverage_matrix
        Optional coverage matrix.  If provided, only uncovered blind spots
        get generated tests.
    provider
        LLM provider.  If ``None``, a ``CallableProvider`` must be used
        or this will raise.
    output_dir
        Directory to write the generated test file.
    module_import
        Correct import path for the source module.  If empty and
        *profile* is provided, uses ``profile.derive_import()``.
    runtime_heal
        If ``True``, run generated tests in a sandbox and heal
        ERROR entries (broken imports, missing fixtures) by sending them
        back to the LLM.  FAILED entries are left alone.
    runtime_max_retries
        Maximum number of runtime healing attempts.
    sandbox_runner
        Optional callable to inject instead of ``subprocess.run``
        for the sandbox (for unit testing, Python profile only).
    profile
        Optional LanguageProfile. When provided, uses profile methods
        for generation, validation, and output file extension.

    Returns
    -------
    GeneratedTests
    """
    source_path = Path(source_path)
    source_code = source_path.read_text(encoding="utf-8-sig")

    # Step 2: Map
    report = map_assumptions(analysis_result, coverage_matrix)

    # Step 3: Generate
    if provider is None:
        raise ValueError(
            "provider is required for generate_file(). "
            "Pass an LLMProvider instance."
        )

    # Derive import if not provided and profile is available
    if not module_import and profile is not None:
        module_import = profile.derive_import(source_path)

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    result = generate_tests(
        report.uncovered,
        source_code,
        provider,
        source_filename=source_path.name,
        module_import=module_import,
        runtime_heal=runtime_heal,
        runtime_max_retries=runtime_max_retries,
        sandbox_runner=sandbox_runner,
        sandbox_dir=str(output_dir),
        profile=profile,
        expectations=expectations,
    )

    # Write output — use profile's file extension if available
    if profile is not None:
        ext = profile.file_extension
    else:
        ext = ".py"
    output_file = output_dir / f"test_blind_spots_{source_path.stem}{ext}"
    output_file.write_text(result.code, encoding="utf-8")

    return result

# ─── Batch Generation ───────────────────────────────────────────────────────


@dataclass
class BatchResult:
    """Result of generating tests for multiple source files in parallel.

    Attributes
    ----------
    results
        Mapping of source file path → :class:`GeneratedTests`.
    errors
        Mapping of source file path → exception that occurred.
    """

    results: dict[str, GeneratedTests] = field(default_factory=dict)
    errors: dict[str, Exception] = field(default_factory=dict)

    @property
    def total_tests(self) -> int:
        """Total number of test functions across all generated files."""
        return sum(r.test_count for r in self.results.values())

    @property
    def total_blind_spots(self) -> int:
        """Total blind spots covered across all generated files."""
        return sum(r.blind_spots_covered for r in self.results.values())

    @property
    def success_count(self) -> int:
        """Number of files that generated successfully."""
        return len(self.results)

    @property
    def error_count(self) -> int:
        """Number of files that failed."""
        return len(self.errors)

    @property
    def all_valid_python(self) -> bool:
        """True if every generated file is valid Python."""
        return all(r.is_valid_python for r in self.results.values())

    def summary(self) -> str:
        return (
            f"Batch: {self.success_count} succeeded, {self.error_count} failed, "
            f"{self.total_tests} test(s) for {self.total_blind_spots} blind spot(s)"
        )

    def to_dict(self) -> dict:
        return {
            "results": {k: v.to_dict() for k, v in self.results.items()},
            "errors": {k: str(v) for k, v in self.errors.items()},
            "total_tests": self.total_tests,
            "total_blind_spots": self.total_blind_spots,
            "success_count": self.success_count,
            "error_count": self.error_count,
        }


def _merge_imports(code_blocks: list[str]) -> str:
    """Merge multiple test files, deduplicating import statements.

    Collects all ``import`` and ``from ... import`` statements from
    all blocks, puts them at the top (sorted, deduplicated), then
    appends the non-import body of each block.

    Parameters
    ----------
    code_blocks
        List of Python source code strings to merge.

    Returns
    -------
    str
        Merged Python file with deduplicated imports.
    """
    import_lines: list[str] = []
    body_lines: list[str] = []
    seen_imports: set[str] = set()

    for block in code_blocks:
        try:
            tree = ast.parse(block)
        except SyntaxError:
            # Keep unparseable blocks as-is in body
            body_lines.append(block)
            continue

        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                line = ast.get_source_segment(block, node)
                if line and line not in seen_imports:
                    seen_imports.add(line)
                    import_lines.append(line)
            else:
                segment = ast.get_source_segment(block, node)
                if segment:
                    body_lines.append(segment)

    # `from __future__ import ...` must be the first statement in the file. Leaving
    # it in encounter order produced merged files that compile() rejects with
    # "from __future__ imports must occur at the beginning of the file" — a
    # generated test suite that cannot even be imported.
    future_lines = [line for line in import_lines if _is_future_import(line)]
    other_lines = [line for line in import_lines if not _is_future_import(line)]

    parts = []
    if future_lines:
        parts.append("\n".join(future_lines))
    if other_lines:
        parts.append("\n".join(other_lines))
    if future_lines or other_lines:
        parts.append("")  # blank line after imports
    parts.append("\n\n".join(body_lines))
    return "\n".join(parts)


def _is_future_import(line: str) -> bool:
    """Whether *line* is a `from __future__ import ...` statement."""
    return line.lstrip().startswith("from __future__ import")


def generate_batch(
    source_paths: list[str | Path],
    provider: LLMProvider,
    output_dir: str | Path = "tests/",
    module_imports: dict[str, str] | None = None,
    test_file: str | Path | None = None,
    runtime_heal: bool = False,
    runtime_max_retries: int = 3,
    max_workers: int = 4,
    merge_output: bool = False,
    merge_filename: str = "test_blind_spots_batch.py",
    profile: LanguageProfile | None = None,
) -> BatchResult:
    """Generate blind-spot tests for multiple source files in parallel.

    Uses :class:`concurrent.futures.ThreadPoolExecutor` to run
    :func:`generate_file` concurrently for each source file.  LLM API
    calls are I/O-bound, so threads provide real speedup.

    Parameters
    ----------
    source_paths
        List of Python source file paths to generate tests for.
    provider
        LLM provider instance (shared across threads — must be thread-safe).
    output_dir
        Directory to write generated test files.
    module_imports
        Optional mapping of source path → import string.  Files not
        in the mapping get auto-derived imports.
    test_file
        Optional existing test file for coverage cross-reference
        (applied to all source files).
    runtime_heal
        If ``True``, run generated tests in a pytest sandbox and heal
        ERROR entries.
    runtime_max_retries
        Maximum number of runtime healing attempts per file.
    max_workers
        Maximum number of parallel workers (default: 4).
    merge_output
        If ``True``, merge all generated test files into a single file
        with deduplicated imports instead of separate files per source.
    merge_filename
        Filename for the merged output file (when ``merge_output=True``).

    Returns
    -------
    BatchResult
        Results and errors for each source file.
    """
    import concurrent.futures

    from lmtrust.analyze import analyze_file
    from lmtrust.coverage import analyze_coverage

    if not source_paths:
        return BatchResult()

    if provider is None:
        raise ValueError(
            "provider is required for generate_batch(). "
            "Pass an LLMProvider instance."
        )

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Optional coverage matrix
    cov_matrix = None
    if test_file:
        cov_matrix = analyze_coverage(str(test_file), profile=profile)

    module_imports = module_imports or {}

    def _process_one(src_path: str | Path) -> tuple[str, GeneratedTests | Exception]:
        src_str = str(src_path)
        try:
            analysis = analyze_file(src_str, provider=provider)
            mi = module_imports.get(src_str, "")
            result = generate_file(
                src_path,
                analysis,
                cov_matrix,
                provider,
                output_dir,
                module_import=mi,
                runtime_heal=runtime_heal,
                runtime_max_retries=runtime_max_retries,
                profile=profile,
            )
            return src_str, result
        except Exception as exc:
            return src_str, exc

    batch = BatchResult()

    with concurrent.futures.ThreadPoolExecutor(
        max_workers=max_workers,
    ) as executor:
        futures = {
            executor.submit(_process_one, sp): sp
            for sp in source_paths
        }
        for future in concurrent.futures.as_completed(futures):
            src_str, outcome = future.result()
            if isinstance(outcome, Exception):
                from lmtrust.analyze import AgentPromptReady

                if isinstance(outcome, AgentPromptReady):
                    raise outcome
                batch.errors[src_str] = outcome
            else:
                batch.results[src_str] = outcome

    # Merge output if requested
    if merge_output and batch.results:
        code_blocks = [r.code for r in batch.results.values()]
        merged_code = _merge_imports(code_blocks)
        merged_file = output_dir / merge_filename
        merged_file.write_text(merged_code, encoding="utf-8")

    return batch