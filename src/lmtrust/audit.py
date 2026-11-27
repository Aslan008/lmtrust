"""audit.py — Code logic audit, vulnerability, and inconsistency detection engine.

Provides high-level audit workflows across single files, directories, and diffs,
with rich reporting in Terminal, Markdown, JSON, and SARIF formats.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from lmtrust._meta import PROJECT_URL as _PROJECT_URL
from lmtrust._meta import __version__ as _PACKAGE_VERSION
from lmtrust.analyze import (
    AuditResult,
    DiagnosticKind,
    LLMProvider,
    audit_file,
)
from lmtrust.profiles import LanguageProfile, detect_language, get_profile


def run_audit(
    target: str | Path,
    provider: LLMProvider | None = None,
    functions: list[str] | None = None,
    profile: LanguageProfile | None = None,
    severity_filter: str | None = None,
    recursive: bool = True,
    offline: bool = False,
) -> list[AuditResult]:
    """Run audit on a file or directory.

    Args:
        target: File or directory path to audit.
        provider: LLM provider instance. When ``None`` (or ``offline=True``) the
            audit runs offline using the static heuristics.
        functions: Optional function name list (only for single file target).
        profile: Optional LanguageProfile. If omitted, auto-detected.
        severity_filter: If specified, filter findings by severity (e.g. "HIGH").
        recursive: Whether to search directories recursively.
        offline: Force the LLM-free heuristic audit even if a provider is given.

    Returns:
        List of AuditResult objects (one per analyzed file).
    """
    target_path = Path(target)
    if not target_path.exists():
        raise FileNotFoundError(f"Target path not found: {target}")

    results: list[AuditResult] = []

    if target_path.is_file():
        lang_profile = profile or get_profile(detect_language(str(target_path)))
        result = audit_file(
            target_path,
            provider=provider,
            functions=functions,
            language=lang_profile.language,
            offline=offline,
        )
        if severity_filter:
            sev = severity_filter.upper()
            result.findings = [f for f in result.findings if f.severity == sev]
        results.append(result)
        return results

    if target_path.is_dir():
        pattern = "**/*" if recursive else "*"
        matched_files: list[Path] = []

        # Extensions to consider
        exts = {".py", ".cs", ".rs", ".cpp", ".hpp", ".c", ".h", ".cc", ".lean"}
        for p in target_path.glob(pattern):
            if p.is_file() and p.suffix.lower() in exts and not any(part.startswith(".") for part in p.parts):
                # Skip virtualenv and cache dirs
                if not any(ignored in p.parts for ignored in ("__pycache__", "venv", ".venv", "target", "bin", "obj", "node_modules")):
                    matched_files.append(p)

        for file_path in sorted(matched_files):
            lang_profile = profile or get_profile(detect_language(str(file_path)))
            try:
                res = audit_file(
                    file_path,
                    provider=provider,
                    language=lang_profile.language,
                    offline=offline,
                )
            except (UnicodeDecodeError, PermissionError):
                continue

            if severity_filter:
                sev = severity_filter.upper()
                res.findings = [f for f in res.findings if f.severity == sev]
            results.append(res)

    return results


def format_audit_terminal(
    results: AuditResult | list[AuditResult],
    verbose: bool = False,
) -> str:
    """Format audit results for terminal display."""
    if isinstance(results, AuditResult):
        results = [results]

    total_files = len(results)
    total_findings = sum(len(r.findings) for r in results)
    total_bugs = sum(len(r.bugs) for r in results)
    total_inconsistencies = sum(len(r.inconsistencies) for r in results)
    total_high = sum(r.high_severity_count for r in results)

    lines: list[str] = []
    lines.append("══════════════════════════════════════════════════════════════════════════════")
    lines.append(f"  LMTrust Logic & Security Audit Report ({total_files} file(s) scanned)")
    lines.append(f"  Summary: {total_findings} finding(s) | {total_bugs} Bug(s) | {total_inconsistencies} Inconsistency(ies) | {total_high} HIGH severity")
    lines.append("══════════════════════════════════════════════════════════════════════════════")
    lines.append("")

    if total_findings == 0:
        lines.append("  ✅ No critical bugs or logical inconsistencies found.")
        lines.append("")
        return "\n".join(lines)

    for r in results:
        if not r.findings and not verbose:
            continue
        lines.append(f"File: {r.source_file}")
        lines.append(f"  {r.summary()}")
        lines.append("  ────────────────────────────────────────────────────────────────────────────")

        for f in r.findings:
            icon = "🚨" if f.kind in (DiagnosticKind.LOGIC_BUG, DiagnosticKind.VULNERABILITY) else ("⚠️" if f.kind == DiagnosticKind.INCONSISTENCY else "💡")
            lines.append(f"  {icon} [{f.severity}] {f.title} (line {f.line} in `{f.function}`)")
            lines.append(f"     Kind: {f.kind} | Layer/Dir: {f.suggested_layer}/{f.suggested_direction}")
            lines.append(f"     Issue: {f.description}")
            if f.poc_scenario and f.poc_scenario != "N/A":
                lines.append(f"     PoC Reproduction: {f.poc_scenario}")
            lines.append(f"     Action: {f.suggested_action}")
            lines.append("")
        lines.append("")

    return "\n".join(lines)


def format_combined_sarif(results: list[AuditResult]) -> dict[str, Any]:
    """Combine multiple AuditResults into a single SARIF v2.1.0 document."""
    rules_map: dict[str, dict[str, Any]] = {}
    sarif_results: list[dict[str, Any]] = []

    level_map = {
        "CRITICAL": "error",
        "HIGH": "error",
        "MEDIUM": "warning",
        "LOW": "note",
    }

    for r in results:
        for f in r.findings:
            rule_id = f"LMTRUST-{f.kind}-{f.suggested_layer}"
            if rule_id not in rules_map:
                rules_map[rule_id] = {
                    "id": rule_id,
                    "name": f"{f.kind} in {f.suggested_layer}",
                    "shortDescription": {"text": f.title},
                    "fullDescription": {"text": f.description},
                }

            sarif_results.append({
                "ruleId": rule_id,
                "level": level_map.get(f.severity.upper(), "warning"),
                "message": {"text": f"{f.title}: {f.description} (PoC: {f.poc_scenario})"},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": r.source_file.replace("\\", "/")},
                            "region": {"startLine": max(1, f.line)},
                        }
                    }
                ],
            })

    return {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "LMTrust",
                        "informationUri": _PROJECT_URL,
                        "version": _PACKAGE_VERSION,
                        "rules": list(rules_map.values()),
                    }
                },
                "results": sarif_results,
            }
        ],
    }


def write_audit_report(
    results: AuditResult | list[AuditResult],
    output_path: str | Path,
    report_format: str = "markdown",
) -> Path:
    """Write audit report to file in Markdown, JSON, or SARIF format.

    Raises:
        ValueError: when *fmt* is not one of the four supported formats. Callers
            pass a format name, so an unknown one is a caller mistake rather than
            a result worth writing.
    """
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    if isinstance(results, AuditResult):
        results_list = [results]
    else:
        results_list = list(results)

    fmt = report_format.lower()
    if fmt == "json":
        data = {
            "files": [r.to_dict() for r in results_list],
            "total_findings": sum(len(r.findings) for r in results_list),
            "total_bugs": sum(len(r.bugs) for r in results_list),
            "total_inconsistencies": sum(len(r.inconsistencies) for r in results_list),
            "total_high": sum(r.high_severity_count for r in results_list),
        }
        content = json.dumps(data, indent=2, ensure_ascii=False)
    elif fmt == "sarif":
        sarif_data = format_combined_sarif(results_list)
        content = json.dumps(sarif_data, indent=2, ensure_ascii=False)
    elif fmt == "text":
        content = format_audit_terminal(results_list)
    elif fmt in ("markdown", "md"):
        parts = [r.to_markdown() for r in results_list]
        content = "\n\n---\n\n".join(parts)
    else:
        raise ValueError(f"Unsupported report format: {report_format}. Supported formats: 'markdown', 'json', 'sarif', 'text'")

    out_p.write_text(content, encoding="utf-8")
    return out_p
