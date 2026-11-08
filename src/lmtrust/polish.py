"""polish.py — Code Polish, Hardening, and Idiomatic Refactoring engine.

Analyzes source code to identify contract hardening ("Parse, don't validate"),
ergonomics, idiomatic cleanups, and anti-pattern mitigations.
"""

from __future__ import annotations

import json
from pathlib import Path

from lmtrust.analyze import (
    LLMProvider,
    PolishResult,
    polish_file,
)
from lmtrust.profiles import LanguageProfile, detect_language, get_profile


def run_polish(
    target: str | Path,
    provider: LLMProvider | None = None,
    functions: list[str] | None = None,
    profile: LanguageProfile | None = None,
    focus: str = "all",
    recursive: bool = True,
) -> list[PolishResult]:
    """Run code polish and hardening analysis on a file or directory."""
    target_path = Path(target)
    if not target_path.exists():
        raise FileNotFoundError(f"Target path not found: {target}")

    results: list[PolishResult] = []

    if target_path.is_file():
        lang_profile = profile or get_profile(detect_language(str(target_path)))
        res = polish_file(
            target_path,
            provider=provider,
            functions=functions,
            focus=focus,
            language=lang_profile.language,
        )
        results.append(res)
        return results

    if target_path.is_dir():
        pattern = "**/*" if recursive else "*"
        matched_files: list[Path] = []
        exts = {".py", ".cs", ".rs", ".cpp", ".hpp", ".c", ".h", ".cc"}
        for p in target_path.glob(pattern):
            if p.is_file() and p.suffix.lower() in exts and not any(part.startswith(".") for part in p.parts):
                if not any(ignored in p.parts for ignored in ("__pycache__", "venv", ".venv", "target", "bin", "obj", "node_modules")):
                    matched_files.append(p)

        for file_path in sorted(matched_files):
            lang_profile = profile or get_profile(detect_language(str(file_path)))
            try:
                res = polish_file(
                    file_path,
                    provider=provider,
                    focus=focus,
                    language=lang_profile.language,
                )
                results.append(res)
            except (UnicodeDecodeError, PermissionError):
                continue

    return results


def format_polish_terminal(results: PolishResult | list[PolishResult]) -> str:
    """Format polish results for rich terminal display."""
    if isinstance(results, PolishResult):
        results = [results]

    total_suggestions = sum(len(r.suggestions) for r in results)
    lines: list[str] = [
        "══════════════════════════════════════════════════════════════════════════════",
        f"  LMTrust Code Polish & Hardening Advisor ({len(results)} file(s))",
        f"  Total Suggestions: {total_suggestions}",
        "══════════════════════════════════════════════════════════════════════════════",
        "",
    ]

    if total_suggestions == 0:
        lines.append("  ✨ Code is clean, idiomatic, and robust. No changes suggested.")
        lines.append("")
        return "\n".join(lines)

    for r in results:
        if not r.suggestions:
            continue
        lines.append(f"File: {r.source_file} ({len(r.suggestions)} suggestion(s))")
        lines.append("  ────────────────────────────────────────────────────────────────────────────")
        for i, s in enumerate(r.suggestions, 1):
            lines.append(f"  {i}. [{s.category.upper()}] {s.title} (`{s.function}:{s.line}`)")
            lines.append(f"     Rationale: {s.rationale}")
            lines.append("     Before:")
            for b_line in s.before_snippet.splitlines():
                lines.append(f"       - {b_line}")
            lines.append("     After (Proposed):")
            for a_line in s.after_snippet.splitlines():
                lines.append(f"       + {a_line}")
            lines.append("")
        lines.append("")

    return "\n".join(lines)


def format_polish_diff(results: PolishResult | list[PolishResult]) -> str:
    """Generate a combined unified diff from polish suggestions."""
    if isinstance(results, PolishResult):
        results = [results]

    diff_blocks: list[str] = []
    for r in results:
        if r.suggestions:
            diff_blocks.append(r.to_diff())
    return "\n\n".join(diff_blocks)


def write_polish_report(
    results: PolishResult | list[PolishResult],
    output_path: str | Path,
    report_format: str = "markdown",
) -> Path:
    """Write polish report or diff to file.

    Raises:
        ValueError: when *fmt* is not one of the supported formats.
    """
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    if isinstance(results, PolishResult):
        results_list = [results]
    else:
        results_list = list(results)

    fmt = report_format.lower()
    if fmt == "diff" or fmt == "patch":
        content = format_polish_diff(results_list)
    elif fmt == "json":
        data = {
            "files": [r.to_dict() for r in results_list],
            "total_suggestions": sum(len(r.suggestions) for r in results_list),
        }
        content = json.dumps(data, indent=2, ensure_ascii=False)
    elif fmt == "text":
        content = format_polish_terminal(results_list)
    elif fmt in ("markdown", "md"):
        parts = [r.to_markdown() for r in results_list]
        content = "\n\n---\n\n".join(parts)
    else:
        raise ValueError(f"Unsupported report format: {report_format}. Supported formats: 'markdown', 'diff', 'json', 'text'")

    out_p.write_text(content, encoding="utf-8")
    return out_p
