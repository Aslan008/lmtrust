"""report.py — structured report generation (markdown / json).

Combines scaffold metadata + verify results + coverage matrix into a
single report.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from lmtrust.coverage import CoverageMatrix
from lmtrust.verify import VerifyResult


@dataclass
class ScaffoldInfo:
    """Metadata from a scaffold run, fed into the report."""

    source_file: str = ""
    functions_found: list[str] = field(default_factory=list)
    layers_selected: list[str] = field(default_factory=list)
    output_file: str = ""


def generate_report(
    module: str,
    coverage: CoverageMatrix | None = None,
    verify_result: VerifyResult | None = None,
    scaffold_info: ScaffoldInfo | None = None,
    fmt: str = "markdown",
) -> str:
    """Generate a report combining all available data.

    Args:
        module: Name of the module under test.
        coverage: Coverage matrix (optional).
        verify_result: mutmut verification result (optional).
        scaffold_info: Scaffold metadata (optional).
        fmt: "markdown" or "json".

    Returns:
        Report as a string.

    Raises:
        ValueError: If ``fmt`` is not "markdown", "json", or "html".
    """
    if fmt not in ("markdown", "json", "html"):
        raise ValueError(
            f'Unsupported format: {fmt!r}. Use "markdown", "json", or "html".'
        )
    if fmt == "json":
        return _generate_json(module, coverage, verify_result, scaffold_info)
    if fmt == "html":
        return _generate_html(module, coverage, verify_result, scaffold_info)
    return _generate_markdown(module, coverage, verify_result, scaffold_info)


def _generate_markdown(
    module: str,
    coverage: CoverageMatrix | None,
    verify_result: VerifyResult | None,
    scaffold_info: ScaffoldInfo | None,
) -> str:
    lines = [f"# LMTrust Report for `{module}`", ""]

    # ── Summary ──────────────────────────────────────────────────────────────
    lines.append("## Summary")
    lines.append("")

    if scaffold_info:
        lines.append(f"- Source file: `{scaffold_info.source_file}`")
        lines.append(f"- Functions found: {len(scaffold_info.functions_found)}")
        lines.append(f"- Layers selected: {', '.join(scaffold_info.layers_selected)}")
        lines.append(f"- Output: `{scaffold_info.output_file}`")
        lines.append("")

    if coverage:
        lines.append(
            f"- Coverage: {coverage.covered_count()}/{coverage.total_cells()} "
            f"({coverage.coverage_pct():.1f}%) — "
            f"{coverage.marker_count()} marker, {coverage.inferred_count()} inferred"
        )

    if verify_result:
        lines.append(
            f"- mutmut kill score: {verify_result.kill_score * 100:.1f}% "
            f"({verify_result.killed}/{verify_result.total})"
        )
        lines.append(f"- Rating: {verify_result.rating_label}")

    lines.append("")

    # ── Coverage Matrix ──────────────────────────────────────────────────────
    if coverage:
        lines.append("## Coverage Matrix")
        lines.append("")
        lines.append(coverage.to_markdown())
        lines.append("")

    # ── Uncovered blind spots ────────────────────────────────────────────────
    if coverage and coverage.uncovered():
        lines.append("## Uncovered blind spots")
        lines.append("")
        for layer, direction in sorted(coverage.uncovered()):
            lines.append(f"- {layer} x {direction}: no test")
        lines.append("")

    # ── Survived mutations ───────────────────────────────────────────────────
    if verify_result and verify_result.survived > 0:
        lines.append("## Survived mutations (uncaught)")
        lines.append("")
        lines.append(
            f"{verify_result.survived} mutation(s) survived — tests did not catch them."
        )
        if verify_result.survived_ids:
            lines.append("")
            lines.append("IDs: " + ", ".join(verify_result.survived_ids))
        lines.append("")
        lines.append("> Action: inspect each survived mutation with `mutmut show <id>`,")
        lines.append("> then strengthen assertions in the corresponding test.")
        lines.append("")

    # ── Test items detail ────────────────────────────────────────────────────
    if coverage and coverage.items:
        lines.append("## Test items")
        lines.append("")
        lines.append("| Test | Layer | Direction | Source | Line |")
        lines.append("|------|-------|-----------|--------|------|")
        for item in sorted(coverage.items, key=lambda i: (i.layer, i.direction, i.lineno)):
            lines.append(
                f"| {item.name} | {item.layer} | {item.direction} | "
                f"{item.source} | {item.lineno} |"
            )
        lines.append("")

    return "\n".join(lines)


def _generate_json(
    module: str,
    coverage: CoverageMatrix | None,
    verify_result: VerifyResult | None,
    scaffold_info: ScaffoldInfo | None,
) -> str:
    data: dict = {"module": module}

    if scaffold_info:
        data["scaffold"] = {
            "source_file": scaffold_info.source_file,
            "functions_found": scaffold_info.functions_found,
            "layers_selected": scaffold_info.layers_selected,
            "output_file": scaffold_info.output_file,
        }

    if coverage:
        data["coverage"] = coverage.to_dict()

    if verify_result:
        data["verify"] = verify_result.to_dict()

    return json.dumps(data, indent=2, ensure_ascii=False, default=str)


def _generate_html(
    module: str,
    coverage: CoverageMatrix | None,
    verify_result: VerifyResult | None,
    scaffold_info: ScaffoldInfo | None,
) -> str:
    """Generate an HTML report with basic styling.

    Wraps the markdown content in a styled HTML template with syntax-friendly
    monospace tables and color-coded coverage status.
    """
    md = _generate_markdown(module, coverage, verify_result, scaffold_info)

    # Escape HTML special characters in the markdown body (but keep our HTML structure)
    import html as html_module
    import re as re_module

    # Convert markdown tables and formatting to HTML
    body = html_module.escape(md)

    # Restore markdown headings → HTML headings
    body = re_module.sub(r'^### (.+)$', r'<h3>\1</h3>', body, flags=re_module.MULTILINE)
    body = re_module.sub(r'^## (.+)$', r'<h2>\1</h2>', body, flags=re_module.MULTILINE)
    body = re_module.sub(r'^# (.+)$', r'<h1>\1</h1>', body, flags=re_module.MULTILINE)

    # Restore markdown bold → HTML bold
    body = re_module.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', body)

    # Restore markdown code spans → HTML code
    body = re_module.sub(r'`([^`]+)`', r'<code>\1</code>', body)

    # Restore markdown links → HTML links
    body = re_module.sub(r'\[([^]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', body)

    # Convert markdown tables to HTML tables
    lines = body.split('\n')
    html_lines: list[str] = []
    in_table = False
    in_header = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('|') and stripped.endswith('|'):
            cells = [c.strip() for c in stripped.split('|')[1:-1]]

            # Skip separator rows (|---|---|)
            if all(re_module.match(r'^-+:?$|^:?-+:?$|^:?-+$|^-$', c) for c in cells):
                in_header = False
                continue

            if not in_table:
                html_lines.append('<table>')
                in_table = True
                in_header = True

            tag = 'th' if in_header else 'td'
            row = '<tr>' + ''.join(f'<{tag}>{c}</{tag}>' for c in cells) + '</tr>'
            html_lines.append(row)
            in_header = False
        else:
            if in_table:
                html_lines.append('</table>')
                in_table = False
            # Convert markdown list items to HTML
            if stripped.startswith('- '):
                content = stripped[2:]
                html_lines.append(f'<li>{content}</li>')
            elif stripped.startswith('&gt; ') or stripped.startswith('> '):
                prefix_len = 5 if stripped.startswith('&gt; ') else 2
                content = stripped[prefix_len:]
                html_lines.append(f'<blockquote>{content}</blockquote>')
            elif stripped:
                html_lines.append(f'<p>{stripped}</p>')

    if in_table:
        html_lines.append('</table>')

    body_html = '\n'.join(html_lines)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>LMTrust Report — {html_module.escape(module)}</title>
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            max-width: 900px;
            margin: 2rem auto;
            padding: 0 1rem;
            color: #1a1a1a;
            background: #fafafa;
        }}
        h1 {{ color: #2c3e50; border-bottom: 2px solid #3498db; padding-bottom: 0.3rem; }}
        h2 {{ color: #2c3e50; margin-top: 2rem; }}
        h3 {{ color: #34495e; }}
        table {{
            border-collapse: collapse;
            width: 100%;
            margin: 1rem 0;
            font-size: 0.9rem;
        }}
        th, td {{
            border: 1px solid #ddd;
            padding: 0.4rem 0.6rem;
            text-align: left;
        }}
        th {{ background: #ecf0f1; font-weight: 600; }}
        tr:nth-child(even) {{ background: #f8f9fa; }}
        code {{
            background: #e8e8e8;
            padding: 0.1rem 0.3rem;
            border-radius: 3px;
            font-family: 'Fira Code', 'Consolas', monospace;
            font-size: 0.85em;
        }}
        blockquote {{
            border-left: 3px solid #f39c12;
            margin: 1rem 0;
            padding: 0.5rem 1rem;
            background: #fef9e7;
            color: #7d6608;
        }}
        li {{ margin: 0.2rem 0; }}
        p {{ line-height: 1.6; }}
    </style>
</head>
<body>
{body_html}
</body>
</html>"""


def write_report(
    module: str,
    output_path: str | Path,
    coverage: CoverageMatrix | None = None,
    verify_result: VerifyResult | None = None,
    scaffold_info: ScaffoldInfo | None = None,
    fmt: str = "markdown",
) -> Path:
    """Generate a report and write it to a file. Returns the path.

    Raises:
        ValueError: when *fmt* is not "markdown", "json" or "html".
    """
    content = generate_report(
        module, coverage, verify_result, scaffold_info, fmt
    )
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path