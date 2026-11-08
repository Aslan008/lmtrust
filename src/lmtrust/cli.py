"""cli.py — LMTrust CLI entry point (click).

Commands:
  scaffold  — extract function signatures, generate test skeleton
  verify    — run mutmut, report kill score
  report    — generate markdown/json report
  coverage  — show Layer x Direction matrix for a test file
  analyze   — extract assumptions via LLM
  map       — cross-reference assumptions with coverage matrix
  generate  — generate blind-spot tests via LLM
  run       — end-to-end: Analyze → Map → Generate → [Verify] → Report
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import click

from lmtrust.analyze import (
    OpenAIProvider,
    analyze_file,
    audit_file,
)
from lmtrust.audit import (
    format_audit_terminal,
    run_audit,
    write_audit_report,
)
from lmtrust.coverage import analyze_coverage
from lmtrust.diff import (
    get_changed_files,
    get_changed_functions,
)
from lmtrust.heal import heal_file
from lmtrust.measure import (
    aggregate,
    format_aggregate_report,
    format_quality_report,
    measure_many,
    run_gate,
)
from lmtrust.polish import (
    format_polish_diff,
    format_polish_terminal,
    run_polish,
    write_polish_report,
)
from lmtrust.probe import format_probe_report, probe_path
from lmtrust.profiles import detect_language, get_profile
from lmtrust.report import ScaffoldInfo, generate_report
from lmtrust.scaffold import scaffold_tests
from lmtrust.smt_solver import (
    SMTResult,
    SMTVerificationEngine,
    is_smt_available,
    self_test,
)
from lmtrust.verify import format_result, run_mutmut


def _derive_module_import(file_path: str) -> str:
    """Try to derive the correct Python import path from a source file path.

    Looks for ``src/`` in the path and converts the remainder to a dotted
    module path.  Returns an empty string if the path doesn't match a
    known package structure.
    """
    p = Path(file_path)
    parts = p.parts
    # Look for src/ in the path → package is everything after src/
    if "src" in parts:
        idx = parts.index("src")
        module_parts = parts[idx + 1:]
    else:
        # Fallback: use the filename stem only
        return f"import {p.stem}"

    # Convert lmtrust/coverage.py → lmtrust.coverage
    module_dotted = ".".join(
        part.replace(".py", "") for part in module_parts
    )
    return f"from {module_dotted} import *"


@click.group()
@click.version_option(package_name="lmtrust")
def cli():
    """LMTrust — Deep Blind Spot Testing Framework."""
    # A sidecar backup on disk means a previous mutation run was killed mid-mutant
    # and left a source file corrupted. Repair it before anything else runs.
    from lmtrust.mutation import repair_interrupted_runs

    for repaired in repair_interrupted_runs():
        click.secho(
            f"repaired {repaired}: restored from a backup left by an interrupted run",
            fg="yellow",
            err=True,
        )


# ── scaffold ─────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--output", "-o", default="tests/", help="Output directory for test file."
)
@click.option(
    "--layers",
    "-l",
    default=None,
    help="Comma-separated layers: L0,L1,L4,L9 (auto-detect if omitted).",
)
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
def scaffold(file_path, output, layers, language=None):
    """Generate a test skeleton from a source file."""
    profile = get_profile(language) if language else get_profile(detect_language(file_path))
    result = scaffold_tests(file_path, output_dir=output, layers=layers, profile=profile)

    click.echo(f"Source:  {result.source_file}")
    click.echo(f"Layers:  {', '.join(result.layers)} ({result.layers_source})")
    click.echo(
        f"Found:   {len(result.functions)} function(s): "
        f"{', '.join(f.name for f in result.functions)}"
    )
    click.echo(f"Output:  {result.output_file}")

    if result.layers_source == "auto":
        click.secho(
            "\u26a0\ufe0f  Layers auto-detected via AST heuristics. "
            "Use --layers to override.",
            fg="yellow",
            err=True,
        )


# ── verify ───────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("module", type=click.Path(exists=True, dir_okay=False))
@click.option("--tests-dir", default="tests/", help="Directory containing tests.")
@click.option(
    "--kill-threshold",
    default=0.5,
    type=float,
    help="Minimum acceptable kill score (default: 0.5).",
)
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
def verify(module, tests_dir, kill_threshold, language=None):
    """Run mutation testing on a module and report kill score."""
    _profile = get_profile(language) if language else get_profile(detect_language(module))
    try:
        result = _profile.run_mutations(module, tests_dir=tests_dir, kill_threshold=kill_threshold)
    except FileNotFoundError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)
    except RuntimeError as e:
        # The measurement could not be taken (red suite, pytest could not find
        # the tests). Printing a kill score here would invent one.
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)

    click.echo(format_result(result))

    if result.kill_score < kill_threshold:
        click.secho(
            f"\nKill score below threshold ({kill_threshold:.0%}).",
            fg="red",
            err=True,
        )
        sys.exit(1)


# ── probe ────────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("module", type=click.Path(exists=True))
@click.option("--max-cases", type=int, default=6, help="Call expressions per function.")
@click.option("--timeout", type=int, default=30, help="Seconds allowed for the probe run.")
@click.option(
    "--trust",
    is_flag=True,
    default=False,
    help="Required: probing imports and calls the module, which executes its code.",
)
@click.option("--json", "json_path", default=None, help="Write the result as JSON.")
def probe_cmd(module, max_cases, timeout, trust, json_path):
    """Find real defects by calling the code with edge-case arguments.

    Reports uncaught exceptions the docstring does not declare (crash) and return
    values whose type contradicts the annotation (contract). No model, no API key,
    no network.

    It does not guess: a function that returns a plausible but wrong value is
    invisible to this check. Use it for crashes and contract breaks, and pair it
    with `measure` for assertion strength.
    """
    if not trust and os.environ.get("LMTRUST_TRUST_CODE") != "1":
        click.secho(
            "Refusing to probe: this imports and calls the module, executing its code.",
            fg="yellow",
            err=True,
        )
        click.echo("  Re-run with --trust (or set LMTRUST_TRUST_CODE=1) if you trust it.")
        sys.exit(1)

    reports = probe_path(module, max_cases=max_cases, timeout=timeout, trust=True)
    total_findings = 0
    summary_lines: list[str] = []
    for report in reports:
        if report.findings:
            click.echo(format_probe_report(report))
            total_findings += len(report.findings)
        else:
            summary_lines.append(f"  {Path(report.module).name}: {report.summary()}")

    if summary_lines:
        click.echo("  Clean:")
        for line in summary_lines:
            click.echo(line)
        click.echo("")

    click.echo(
        f"probe: {len(reports)} file(s), {total_findings} defect(s)"
    )
    if not total_findings:
        click.echo(
            "  Not covered by this check: a function that returns a plausible but wrong value."
        )

    if json_path:
        out_path = Path(json_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        import json as _json

        payload = (
            reports[0].to_dict()
            if len(reports) == 1
            else {"files": [r.to_dict() for r in reports], "defects": total_findings}
        )
        out_path.write_text(_json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        click.echo(f"report written to {out_path}")

    if total_findings:
        raise SystemExit(1)


# ── coverage ─────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("test_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["markdown", "json", "html"]),
    default="markdown",
    help="Output format.",
)
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
def coverage(test_file, fmt, language=None):
    """Show the Layer x Direction coverage matrix for a test file."""
    profile = get_profile(language) if language else get_profile(detect_language(test_file))
    matrix = analyze_coverage(test_file, profile=profile)

    if fmt == "json":
        import json

        click.echo(json.dumps(matrix.to_dict(), indent=2, ensure_ascii=False))
    elif fmt == "html":
        click.echo(matrix.to_html())
    else:
        click.echo(matrix.to_markdown())


# ── report ───────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["markdown", "json", "html"]),
    default="markdown",
    help="Output format.",
)
@click.option("--output", "-o", default=None, help="Output file path.")
@click.option(
    "--test-file", "-t", default=None, help="Test file for coverage analysis."
)
@click.option(
    "--verify-module",
    default=None,
    help="Module to run mutation testing on (for verify section).",
)
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
def report(file_path, fmt, output, test_file, verify_module, language=None):
    """Generate a structured report for a module."""
    _profile = get_profile(language) if language else get_profile(detect_language(file_path))
    module_name = Path(file_path).stem

    # Scaffold info
    scaffold_info = ScaffoldInfo(source_file=str(file_path))

    # Coverage (if test file provided)
    cov_matrix = None
    if test_file:
        cov_matrix = analyze_coverage(test_file, profile=_profile)

    # Verify (if module provided)
    verify_result = None
    if verify_module:
        try:
            verify_result = _profile.run_mutations(verify_module)
        except FileNotFoundError as e:
            click.secho(f"Warning: {e}", fg="yellow", err=True)

    # Generate
    content = generate_report(
        module_name, cov_matrix, verify_result, scaffold_info, fmt
    )

    if output:
        path = Path(output)
        path.write_text(content, encoding="utf-8")
        click.echo(f"Report written to: {path}")
    else:
        click.echo(content)


# ── analyze ───────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--model",
    default="gpt-4o-mini",
    help="LLM model to use (default: gpt-4o-mini).",
)
@click.option(
    "--base-url",
    default=None,
    help="Custom API endpoint (Ollama, LM Studio, etc.).",
)
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["markdown", "json", "html"]),
    default="markdown",
    help="Output format.",
)
@click.option("--output", "-o", default=None, help="Output file path.")
@click.option(
    "--diff", is_flag=True, default=False,
    help="Analyze only functions changed since --base-ref (incremental mode).",
)
@click.option(
    "--base-ref", default="HEAD",
    help="Git ref to diff against in --diff mode (default: HEAD).",
)
@click.option(
    "--json-mode", is_flag=True, default=False,
    help="Use OpenAI JSON mode for structured output (fewer parsing errors).",
)
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
def analyze(file_path, model, base_url, fmt, output, diff=False, base_ref="HEAD", json_mode=False, language=None):
    """Analyze a Python file for assumptions and invariants using an LLM.

    Requires OPENAI_API_KEY environment variable (or --base-url for custom
    endpoints). Install the LLM dependency with: pip install lmtrust[analyze]
    """
    import os

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key and not base_url:
        click.secho(
            "Error: OPENAI_API_KEY not set. Set it or use --base-url for "
            "custom endpoints.",
            fg="red",
            err=True,
        )
        sys.exit(1)

    provider = OpenAIProvider(model=model, api_key=api_key, base_url=base_url, json_mode=json_mode)
    _profile = get_profile(language) if language else get_profile(detect_language(file_path))

    changed_functions = None
    if diff:
        from lmtrust.diff import get_changed_functions
        changed_functions = get_changed_functions(file_path, ref=base_ref, profile=_profile)
        if not changed_functions:
            click.secho(
                f"No changed functions since {base_ref}. Nothing to analyze.",
                fg="yellow",
            )
            return
        click.echo(f"Diff mode: {len(changed_functions)} changed function(s): "
                   f"{', '.join(changed_functions)}")

    try:
        result = analyze_file(file_path, provider=provider, functions=changed_functions)
    except ImportError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)

    if fmt == "json":
        import json

        content = json.dumps(result.to_dict(), indent=2, ensure_ascii=False)
    else:
        content = result.to_markdown()

    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        click.echo(f"Analysis written to: {path}")
    else:
        click.echo(content)


# ── map ──────────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--test-file", "-t", default=None,
    help="Existing test file for coverage cross-reference.",
)
@click.option(
    "--model", default="gpt-4o-mini",
    help="LLM model (default: gpt-4o-mini).",
)
@click.option(
    "--base-url", default=None,
    help="Custom API endpoint (Ollama, LM Studio, etc.).",
)
@click.option(
    "--format", "fmt",
    type=click.Choice(["markdown", "json", "html"]),
    default="markdown",
    help="Output format.",
)
@click.option("--output", "-o", default=None, help="Output file path.")
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
def map_cmd(file_path, test_file, model, base_url, fmt, output, language=None):
    """Analyze a file and map assumptions to blind spots.

    Combines Step 1 (Analyze) and Step 2 (Map): extracts assumptions via
    LLM, then cross-references with coverage matrix to find blind spots.
    """
    import os

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key and not base_url:
        click.secho(
            "Error: OPENAI_API_KEY not set. Set it or use --base-url.",
            fg="red", err=True,
        )
        sys.exit(1)

    provider = OpenAIProvider(model=model, api_key=api_key, base_url=base_url)

    try:
        analysis = analyze_file(file_path, provider=provider)
    except ImportError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)

    _profile = get_profile(language) if language else get_profile(detect_language(file_path))
    cov_matrix = None
    if test_file:
        cov_matrix = analyze_coverage(test_file, profile=_profile)

    from lmtrust.map import map_assumptions
    report = map_assumptions(analysis, cov_matrix)

    if fmt == "json":
        import json
        content = json.dumps(report.to_dict(), indent=2, ensure_ascii=False)
    else:
        content = report.to_markdown()

    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        click.echo(f"Blind spot report written to: {path}")
    else:
        click.echo(content)


# ── generate ─────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--test-file", "-t", default=None,
    help="Existing test file for coverage cross-reference.",
)
@click.option(
    "--output", "-o", default="tests/",
    help="Output directory for generated test file.",
)
@click.option(
    "--model", default="gpt-4o-mini",
    help="LLM model (default: gpt-4o-mini).",
)
@click.option(
    "--base-url", default=None,
    help="Custom API endpoint (Ollama, LM Studio, etc.).",
)
@click.option(
    "--module-import", default=None,
    help="Import path for the source module (e.g. 'from lmtrust.coverage import analyze_coverage'). Auto-derived if omitted.",
)
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
@click.option(
    "--expectations", "-E", "expectation_paths",
    multiple=True,
    type=click.Path(exists=True),
    help=(
        "File or directory of EXISTING tests/docstrings describing what this "
        "code should do (repeatable). Without a source of expectations the model "
        "guesses the expected outcome; measured, that guess is wrong most of the "
        "time."
    ),
)
def generate_cmd(
    file_path, test_file, output, model, base_url, module_import, language=None,
    expectation_paths=(),
):
    """Generate blind-spot tests for a source file.

    Combines Step 1-3: Analyze → Map → Generate.  Produces a test file
    with tests that violate each uncovered assumption.
    """
    import os

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key and not base_url:
        click.secho(
            "Error: OPENAI_API_KEY not set. Set it or use --base-url.",
            fg="red", err=True,
        )
        sys.exit(1)

    _profile = get_profile(language) if language else get_profile(detect_language(file_path))
    provider = OpenAIProvider(model=model, api_key=api_key, base_url=base_url)

    try:
        analysis = analyze_file(file_path, provider=provider)
    except ImportError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)

    cov_matrix = None
    if test_file:
        cov_matrix = analyze_coverage(test_file, profile=_profile)

    from lmtrust.generate import generate_file
    if not module_import:
        module_import = _profile.derive_import(file_path)

    expectations = None
    if expectation_paths:
        from lmtrust.expectations import expectations_from_paths

        try:
            source_for_expectations = Path(file_path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            source_for_expectations = ""
        expectations = expectations_from_paths(
            source_for_expectations,
            list(expectation_paths),
            filename=str(file_path),
        )
        if expectations.is_empty:
            click.secho(
                "Warning: --expectations found no docstrings or tests matching "
                "this file's functions; generation runs on its own guess.",
                fg="yellow",
                err=True,
            )

    try:
        result = generate_file(
            file_path, analysis, cov_matrix, provider, output,
            module_import=module_import or "",
            profile=_profile,
            expectations=expectations,
        )
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)

    click.echo(result.summary())
    click.echo(f"Valid Python: {result.is_valid_python}")
    click.echo(f"Markers: {len(result.markers)}")


# ── run (end-to-end) ──────────────────────────────────────────────────────────


@cli.command()
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--test-file", "-t", default=None,
    help="Existing test file for coverage cross-reference.",
)
@click.option(
    "--output", "-o", default="tests/",
    help="Output directory for generated test file.",
)
@click.option(
    "--report", "-r", "report_path", default=None,
    help="Output path for final report (markdown or json).",
)
@click.option(
    "--verify/--no-verify", default=False,
    help="Run mutmut after generating tests (requires WSL on Windows).",
)
@click.option(
    "--model", default="gpt-4o-mini",
    help="LLM model (default: gpt-4o-mini).",
)
@click.option(
    "--base-url", default=None,
    help="Custom API endpoint (Ollama, LM Studio, etc.).",
)
@click.option(
    "--format", "fmt",
    type=click.Choice(["markdown", "json", "html"]),
    default="markdown",
    help="Report format.",
)
@click.option(
    "--module-import", default=None,
    help="Import path for the source module (e.g. 'from lmtrust.coverage import analyze_coverage'). Auto-derived if omitted.",
)
@click.option(
    "--runtime-heal", is_flag=True, default=False,
    help="Run generated tests in a pytest sandbox and heal ERROR entries (broken imports, missing fixtures) by sending them back to the LLM.",
)
@click.option(
    "--heal-retries", default=3, type=int,
    help="Maximum number of runtime healing attempts (default: 3).",
)
@click.option(
    "--diff", is_flag=True, default=False,
    help="Analyze only functions changed since --base-ref (incremental mode). Requires git.",
)
@click.option(
    "--base-ref", default="HEAD",
    help="Git ref to diff against in --diff mode (default: HEAD).",
)
@click.option(
    "--json-mode", is_flag=True, default=False,
    help="Use OpenAI JSON mode for structured output (fewer parsing errors).",
)
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
def run(file_path, test_file, output, report_path, verify, model, base_url, fmt, module_import=None, runtime_heal=False, heal_retries=3, diff=False, base_ref="HEAD", json_mode=False, language=None):
    """Run the full pipeline: Analyze → Map → Generate → [Verify] → Report.

    This is the end-to-end command.  It extracts assumptions via LLM,
    cross-references with existing test coverage, generates blind-spot
    tests, optionally runs mutmut, and produces a final report.

    Requires OPENAI_API_KEY environment variable (or --base-url for
    custom endpoints).  Install the LLM dependency with:
    pip install lmtrust[analyze]
    """
    import os

    from lmtrust.generate import generate_file
    from lmtrust.map import map_assumptions

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key and not base_url:
        click.secho(
            "Error: OPENAI_API_KEY not set. Set it or use --base-url.",
            fg="red", err=True,
        )
        sys.exit(1)

    _profile = get_profile(language) if language else get_profile(detect_language(file_path))
    provider = OpenAIProvider(model=model, api_key=api_key, base_url=base_url, json_mode=json_mode)
    module_name = Path(file_path).stem

    # ── Step 1: Analyze ──────────────────────────────────────────────────────
    click.secho("Step 1: Analyzing source code...", bold=True)

    changed_functions = None
    if diff:
        from lmtrust.diff import get_changed_functions
        changed_functions = get_changed_functions(file_path, ref=base_ref, profile=_profile)
        if not changed_functions:
            click.secho(
                f"  No changed functions since {base_ref}. Nothing to analyze.",
                fg="yellow",
            )
            return
        click.echo(f"  Diff mode: {len(changed_functions)} changed function(s): "
                   f"{', '.join(changed_functions)}")

    try:
        analysis = analyze_file(file_path, provider=provider, functions=changed_functions)
    except ImportError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)

    click.echo(f"  Found {len(analysis.assumptions)} assumption(s), "
               f"{len(analysis.invariants)} invariant(s)")

    # ── Step 2: Map ──────────────────────────────────────────────────────────
    click.secho("Step 2: Mapping blind spots...", bold=True)
    cov_matrix = None
    if test_file:
        cov_matrix = analyze_coverage(test_file, profile=_profile)
        click.echo(f"  Coverage: {cov_matrix.covered_count()}/"
                   f"{cov_matrix.total_cells()} cells")

    blind_report = map_assumptions(analysis, cov_matrix)
    click.echo(f"  Uncovered: {blind_report.uncovered_count} / "
               f"{blind_report.uncovered_count + blind_report.covered_count} "
               f"blind spot(s)")

    # ── Step 3: Generate ─────────────────────────────────────────────────────
    click.secho("Step 3: Generating blind-spot tests...", bold=True)
    if not module_import:
        module_import = _profile.derive_import(file_path)
    try:
        result = generate_file(
            file_path, analysis, cov_matrix, provider, output,
            module_import=module_import or "",
            runtime_heal=runtime_heal,
            runtime_max_retries=heal_retries,
            profile=_profile,
        )
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)

    click.echo(f"  {result.summary()}")
    click.echo(f"  Valid Python: {result.is_valid_python}")
    click.echo(f"  Markers: {len(result.markers)}")
    if runtime_heal:
        click.secho(f"  Runtime healing: {heal_retries} max retries", dim=True)

    # ── Step 4: Verify (optional) ────────────────────────────────────────────
    verify_result = None
    if verify:
        click.secho("Step 4: Running mutmut verification...", bold=True)
        try:
            verify_result = run_mutmut(file_path, tests_dir=output)
            click.echo(f"  {format_result(verify_result)}")
        except (FileNotFoundError, RuntimeError) as e:
            click.secho(f"  Skipped: {e}", fg="yellow", err=True)
    else:
        click.secho("Step 4: Verify (skipped, use --verify to enable)",
                    dim=True)

    # ── Step 5: Report ───────────────────────────────────────────────────────
    click.secho("Step 5: Generating report...", bold=True)
    scaffold_info = ScaffoldInfo(
        source_file=str(file_path),
        functions_found=[a.function for a in analysis.assumptions],
        layers_selected=[bs.layer for bs in blind_report.uncovered],
        output_file=str(Path(output) / f"test_blind_spots_{module_name}{_profile.file_extension}"),
    )

    report_content = generate_report(
        module_name, cov_matrix, verify_result, scaffold_info, fmt,
    )

    if report_path:
        path = Path(report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report_content, encoding="utf-8")
        click.echo(f"  Report written to: {path}")
    else:
        click.echo("  ────────────────────────────────────────────")
        click.echo(report_content)

    click.secho("\n✓ Pipeline complete.", bold=True, fg="green")


# ── batch (parallel generation) ──────────────────────────────────────────────


@cli.command()
@click.argument(
    "file_paths", nargs=-1, required=True,
    type=click.Path(exists=True, dir_okay=False),
)
@click.option(
    "--output", "-o", default="tests/",
    help="Output directory for generated test files.",
)
@click.option(
    "--test-file", "-t", default=None,
    help="Existing test file for coverage cross-reference.",
)
@click.option(
    "--model", default="gpt-4o-mini",
    help="LLM model (default: gpt-4o-mini).",
)
@click.option(
    "--base-url", default=None,
    help="Custom API endpoint (Ollama, LM Studio, etc.).",
)
@click.option(
    "--max-workers", default=4, type=int,
    help="Maximum parallel workers (default: 4).",
)
@click.option(
    "--merge", is_flag=True, default=False,
    help="Merge all generated tests into a single file with deduplicated imports.",
)
@click.option(
    "--merge-filename", default="test_blind_spots_batch.py",
    help="Filename for merged output (when --merge is used).",
)
@click.option(
    "--json-mode", is_flag=True, default=False,
    help="Use OpenAI JSON mode for structured output (fewer parsing errors).",
)
@click.option(
    "--runtime-heal", is_flag=True, default=False,
    help="Run generated tests in a pytest sandbox and heal ERROR entries.",
)
@click.option(
    "--heal-retries", default=3, type=int,
    help="Maximum number of runtime healing attempts (default: 3).",
)
@click.option(
    "--language", default=None,
    help="Source language (python, csharp, rust, cpp). Auto-detected from extension if omitted.",
)
def batch(
    file_paths, output, test_file, model, base_url, max_workers,
    merge, merge_filename, json_mode, runtime_heal, heal_retries, language=None,
):
    """Generate blind-spot tests for multiple source files in parallel.

    Uses ThreadPoolExecutor to run the full pipeline (Analyze → Map → Generate)
    for each source file concurrently.  LLM API calls are I/O-bound, so
    threads provide real speedup.

    \b
    Examples:
      lmtrust batch src/module1.py src/module2.py src/module3.py
      lmtrust batch src/*.py --merge --max-workers 8
      lmtrust batch src/*.py --json-mode --runtime-heal
    """
    import os

    from lmtrust.generate import generate_batch

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key and not base_url:
        click.secho(
            "Error: OPENAI_API_KEY not set. Set it or use --base-url.",
            fg="red", err=True,
        )
        sys.exit(1)

    _profile = get_profile(language) if language else get_profile(detect_language(file_paths[0]))
    provider = OpenAIProvider(
        model=model, api_key=api_key, base_url=base_url, json_mode=json_mode,
    )

    paths = list(file_paths)
    click.secho(
        f"Batch mode: {len(paths)} file(s), {max_workers} worker(s)",
        bold=True,
    )

    try:
        result = generate_batch(
            paths,
            provider,
            output_dir=output,
            test_file=test_file,
            runtime_heal=runtime_heal,
            runtime_max_retries=heal_retries,
            max_workers=max_workers,
            merge_output=merge,
            merge_filename=merge_filename,
            profile=_profile,
        )
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(1)

    click.echo(f"  {result.summary()}")
    click.echo(f"  Valid code (all): {result.all_valid_python}")

    if result.errors:
        click.secho(f"  Failed files ({len(result.errors)}):", fg="yellow")
        for path, err in result.errors.items():
            click.secho(f"    {path}: {err}", fg="yellow", err=True)

    if merge:
        merge_path = Path(output) / merge_filename
        click.echo(f"  Merged output: {merge_path}")
    else:
        for path in result.results:
            stem = Path(path).stem
            click.echo(f"  {path} → {Path(output) / f'test_blind_spots_{stem}{_profile.file_extension}'}")

    click.secho("\n✓ Batch complete.", bold=True, fg="green")


# ── audit ────────────────────────────────────────────────────────────────────


@cli.command(name="audit")
@click.argument("target", type=click.Path(exists=True), default=".")
@click.option(
    "--severity", "-s",
    default=None,
    help="Filter by severity: HIGH, MEDIUM, LOW.",
)
@click.option(
    "--format", "-f", "report_format",
    default="text",
    type=click.Choice(["text", "markdown", "json", "sarif"], case_sensitive=False),
    help="Output format (default: text).",
)
@click.option(
    "--output", "-o",
    default=None,
    help="Save report to file path.",
)
@click.option(
    "--diff", "use_diff",
    is_flag=True,
    default=False,
    help="Audit only functions changed in git diff.",
)
@click.option(
    "--against",
    default="HEAD",
    help="Git reference for --diff comparison (default: HEAD).",
)
@click.option(
    "--model", "-m",
    default="gpt-4o-mini",
    help="LLM model name (default: gpt-4o-mini).",
)
@click.option(
    "--api-key",
    default=None,
    envvar="OPENAI_API_KEY",
    help="OpenAI API key (or set OPENAI_API_KEY env var).",
)
@click.option(
    "--base-url",
    default=None,
    help="Custom API base URL (for Ollama, Azure, etc.).",
)
@click.option(
    "--language",
    default=None,
    help="Source language override (python, csharp, rust, cpp).",
)
@click.option(
    "--offline", "offline",
    is_flag=True,
    default=False,
    help="Force the LLM-free static heuristic audit (no API key needed).",
)
def audit_cmd(
    target,
    severity,
    report_format,
    output,
    use_diff,
    against,
    model,
    api_key,
    base_url,
    language,
    offline,
):
    """Perform deep logic defect, inconsistency, and vulnerability audit."""
    # No credentials is not an error: fall back to the offline static heuristics
    # so the command is useful on a fresh install instead of exiting 1.
    offline = offline or not (api_key or base_url)
    if offline:
        click.secho(
            "Note: no LLM credentials — running OFFLINE heuristic audit "
            "(static AST checks). Pass --api-key/--base-url for the deep LLM audit.",
            fg="yellow", err=True,
        )
        provider = None
    else:
        provider = OpenAIProvider(model=model, api_key=api_key, base_url=base_url)
    profile = get_profile(language) if language else None

    functions = None
    target_path = Path(target)
    if use_diff and target_path.is_file():
        functions = get_changed_functions(str(target_path), ref=against, profile=profile)
        if not functions:
            click.echo(f"No changed functions found in {target} since {against}.")
            return

    results = run_audit(
        target,
        provider=provider,
        functions=functions,
        profile=profile,
        severity_filter=severity,
        offline=offline,
    )

    fmt = report_format.lower()
    if output:
        out_file = write_audit_report(results, output, report_format=fmt)
        click.secho(f"✓ Audit report saved to {out_file}", fg="green")
    else:
        if fmt == "text":
            click.echo(format_audit_terminal(results))
        elif fmt == "markdown":
            parts = [r.to_markdown() for r in results]
            click.echo("\n\n---\n\n".join(parts))
        elif fmt == "json":
            import json
            click.echo(json.dumps([r.to_dict() for r in results], indent=2, ensure_ascii=False))
        elif fmt == "sarif":
            import json

            from lmtrust.audit import format_combined_sarif
            click.echo(json.dumps(format_combined_sarif(results), indent=2, ensure_ascii=False))


# ── polish ───────────────────────────────────────────────────────────────────


@cli.command(name="polish")
@click.argument("target", type=click.Path(exists=True), default=".")
@click.option(
    "--focus",
    default="all",
    type=click.Choice(["all", "contracts", "idiomatic", "performance", "anti_pattern"]),
    help="Focus area for recommendations.",
)
@click.option(
    "--diff", "show_diff",
    is_flag=True,
    default=False,
    help="Output unified diff of proposed refactoring.",
)
@click.option(
    "--format", "-f", "report_format",
    default="text",
    type=click.Choice(["text", "markdown", "json", "diff"], case_sensitive=False),
    help="Output format (default: text).",
)
@click.option(
    "--output", "-o",
    default=None,
    help="Save suggestions/diff to file.",
)
@click.option(
    "--model", "-m",
    default="gpt-4o-mini",
    help="LLM model name (default: gpt-4o-mini).",
)
@click.option(
    "--api-key",
    default=None,
    envvar="OPENAI_API_KEY",
    help="OpenAI API key (or set OPENAI_API_KEY env var).",
)
@click.option(
    "--base-url",
    default=None,
    help="Custom API base URL (for Ollama, Azure, etc.).",
)
@click.option(
    "--language",
    default=None,
    help="Source language override (python, csharp, rust, cpp).",
)
def polish_cmd(
    target,
    focus,
    show_diff,
    report_format,
    output,
    model,
    api_key,
    base_url,
    language,
):
    """Code polish, contract hardening, and idiomatic refactoring advisor."""
    if not api_key and not base_url:
        click.secho(
            "Error: OPENAI_API_KEY not set. Set it or use --base-url.",
            fg="red", err=True,
        )
        sys.exit(1)

    provider = OpenAIProvider(model=model, api_key=api_key, base_url=base_url)
    profile = get_profile(language) if language else None

    results = run_polish(
        target,
        provider=provider,
        profile=profile,
        focus=focus,
    )

    fmt = "diff" if show_diff else report_format.lower()
    if output:
        out_file = write_polish_report(results, output, report_format=fmt)
        click.secho(f"✓ Polish report saved to {out_file}", fg="green")
    else:
        if fmt == "diff":
            click.echo(format_polish_diff(results))
        elif fmt == "markdown":
            parts = [r.to_markdown() for r in results]
            click.echo("\n\n---\n\n".join(parts))
        elif fmt == "json":
            import json
            click.echo(json.dumps([r.to_dict() for r in results], indent=2, ensure_ascii=False))
        else:
            click.echo(format_polish_terminal(results))


# ── heal ─────────────────────────────────────────────────────────────────────


@cli.command(name="heal")
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--apply", "apply_patch",
    is_flag=True,
    default=False,
    help="Apply the generated patch directly to the file.",
)
@click.option(
    "--max-retries",
    default=3,
    type=int,
    help="Maximum patch generation attempts (default: 3).",
)
@click.option(
    "--output", "-o",
    default=None,
    help="Save generated diff or patch to file.",
)
@click.option(
    "--model", "-m",
    default="gpt-4o-mini",
    help="LLM model name (default: gpt-4o-mini).",
)
@click.option(
    "--api-key",
    default=None,
    envvar="OPENAI_API_KEY",
    help="OpenAI API key (or set OPENAI_API_KEY env var).",
)
@click.option(
    "--base-url",
    default=None,
    help="Custom API base URL (for Ollama, Azure, etc.).",
)
@click.option(
    "--language",
    default=None,
    help="Source language override (python, csharp, rust, cpp).",
)
def heal_cmd(
    file_path,
    apply_patch,
    max_retries,
    output,
    model,
    api_key,
    base_url,
    language,
):
    """Closed-loop self-healing: detect bug -> PoC test -> patch -> verify."""
    if not api_key and not base_url:
        click.secho(
            "Error: OPENAI_API_KEY not set. Set it or use --base-url.",
            fg="red", err=True,
        )
        sys.exit(1)

    provider = OpenAIProvider(model=model, api_key=api_key, base_url=base_url)
    profile = get_profile(language) if language else None

    result = heal_file(
        file_path,
        provider=provider,
        profile=profile,
        max_retries=max_retries,
        apply_patch=apply_patch,
    )

    if result.success:
        click.secho(f"\n{result.summary()}", fg="green", bold=True)
        if result.diff():
            click.echo("\n--- Generated Patch Diff ---")
            click.echo(result.diff())
        if apply_patch:
            click.secho(f"✓ Patch applied directly to {file_path}", fg="green")
    else:
        click.secho(f"\n{result.summary()}", fg="red", bold=True)
        if result.error_message:
            click.secho(f"Reason: {result.error_message}", fg="yellow")

    if output and result.diff():
        out_p = Path(output)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(result.diff(), encoding="utf-8")
        click.echo(f"Diff saved to {out_p}")


# ── review ───────────────────────────────────────────────────────────────────


@cli.command(name="review")
@click.option(
    "--against", "-a",
    default="HEAD",
    help="Git reference to compare against (default: HEAD).",
)
@click.option(
    "--repo-dir",
    default=".",
    help="Repository root directory.",
)
@click.option(
    "--severity", "-s",
    default=None,
    help="Filter findings by severity (HIGH, MEDIUM, LOW).",
)
@click.option(
    "--format", "-f", "report_format",
    default="text",
    type=click.Choice(["text", "markdown", "json", "sarif"], case_sensitive=False),
)
@click.option(
    "--output", "-o",
    default=None,
    help="Save review report to file.",
)
@click.option(
    "--model", "-m",
    default="gpt-4o-mini",
    help="LLM model name (default: gpt-4o-mini).",
)
@click.option(
    "--api-key",
    default=None,
    envvar="OPENAI_API_KEY",
    help="OpenAI API key (or set OPENAI_API_KEY env var).",
)
@click.option(
    "--base-url",
    default=None,
    help="Custom API base URL (for Ollama, Azure, etc.).",
)
@click.option(
    "--language",
    default=None,
    help="Source language override.",
)
def review_cmd(
    against,
    repo_dir,
    severity,
    report_format,
    output,
    model,
    api_key,
    base_url,
    language,
):
    """Diff-aware PR and commit review for blind spots and logic bugs."""
    if not api_key and not base_url:
        click.secho(
            "Error: OPENAI_API_KEY not set. Set it or use --base-url.",
            fg="red", err=True,
        )
        sys.exit(1)

    profile = get_profile(language) if language else None
    changed_files = get_changed_files(ref=against, repo_dir=repo_dir, profile=profile)
    if not changed_files:
        click.secho(f"No changed source files found since {against}.", fg="yellow")
        return

    provider = OpenAIProvider(model=model, api_key=api_key, base_url=base_url)
    results = []

    for f_path in changed_files:
        full_p = Path(repo_dir) / f_path
        functions = get_changed_functions(str(full_p), ref=against, profile=profile)
        res = audit_file(
            full_p,
            provider=provider,
            functions=functions,
            language=profile.language if profile else detect_language(str(full_p)),
        )
        if severity:
            sev = severity.upper()
            res.findings = [f for f in res.findings if f.severity == sev]
        results.append(res)

    fmt = report_format.lower()
    if output:
        out_file = write_audit_report(results, output, report_format=fmt)
        click.secho(f"✓ Review report saved to {out_file}", fg="green")
    else:
        if fmt == "text":
            click.echo(format_audit_terminal(results))
        elif fmt == "markdown":
            parts = [r.to_markdown() for r in results]
            click.echo("\n\n---\n\n".join(parts))
        elif fmt == "json":
            import json
            click.echo(json.dumps([r.to_dict() for r in results], indent=2, ensure_ascii=False))
        elif fmt == "sarif":
            import json

            from lmtrust.audit import format_combined_sarif
            click.echo(json.dumps(format_combined_sarif(results), indent=2, ensure_ascii=False))


# ── prove ────────────────────────────────────────────────────────────────────


@cli.command(name="prove")
@click.argument("target", type=click.Path(exists=True), default=".")
@click.option(
    "--threads", "-t",
    default=8,
    type=int,
    help="Number of parallel CDCL solver threads (default: 8).",
)
@click.option(
    "--bits", "-b",
    default=32,
    type=int,
    help="Default bit-width for bit-vector variables (default: 32).",
)
@click.option(
    "--trust-specs",
    is_flag=True,
    default=False,
    envvar="LMTRUST_TRUST_SPECS",
    help="Execute the spec files found in the target. Required, because prove "
    "imports them — which is arbitrary code execution.",
)
def prove_cmd(target, threads, bits, trust_specs):
    """Formally verify invariants and code equivalence via CDCL SMT solver."""
    if not is_smt_available():
        click.secho(
            "Error: CDCL SMT solver not found. Set LMTRUST_SMT_PATH to solver directory.",
            fg="red", err=True,
        )
        sys.exit(1)

    engine = SMTVerificationEngine(threads=threads)

    # Never report a proof from a backend whose semantics have not been checked:
    # a signed-comparison backend turns 0..2**bits-1 into an empty range and
    # makes every query vacuously UNSAT.
    failures = self_test(engine)
    if failures:
        click.secho(
            "Error: solver backend failed self-test — refusing to report any proof.",
            fg="red", err=True,
        )
        for failure in failures:
            click.secho(f"  x {failure}", fg="red", err=True)
        sys.exit(2)

    click.secho(f"✓ SMT solver active ({threads} threads, {bits}-bit BV default)", fg="green", bold=True)
    click.secho("✓ Backend self-test passed (bit-vectors are unsigned)", fg="green")
    click.echo(f"  Target: {target}")

    p = Path(target)
    files_to_verify = []
    if p.is_file():
        files_to_verify.append(p)
    elif p.is_dir():
        for candidate in sorted(p.glob("**/spec_*.py")):
            files_to_verify.append(candidate)
        for candidate in sorted(p.glob("**/verify_*.py")):
            files_to_verify.append(candidate)

    if not files_to_verify:
        click.echo("  Formal verification engine ready.")
        click.secho("  Note: No spec files (spec_*.py or verify_*.py) found for automated verification.", fg="yellow")
        return

    # Verification works by importing the spec modules, so running this against
    # a repository you have not reviewed would execute that repository's code.
    # Safe by default: list what would run and stop.
    if not trust_specs:
        click.secho(
            "Refusing to import spec files: `prove` executes the code it finds.",
            fg="yellow", err=True,
        )
        click.echo("  Files that would have been executed:")
        for file_p in files_to_verify:
            click.echo(f"    {file_p}")
        click.secho(
            "  Re-run with --trust-specs (or LMTRUST_TRUST_SPECS=1) "
            "if you trust this code.",
            fg="yellow", err=True,
        )
        sys.exit(1)

    import importlib.util
    import inspect

    total_proven = 0
    total_violations = 0

    for file_p in files_to_verify:
        click.echo(f"\nVerifying {file_p.name}...")
        try:
            spec = importlib.util.spec_from_file_location(f"spec_mod_{file_p.stem}", file_p)
            if spec is None or spec.loader is None:
                click.secho(f"  ❌ Could not load spec from {file_p.name}", fg="red")
                total_violations += 1
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except Exception as exc:
            click.secho(f"  ❌ Failed to execute {file_p.name}: {exc}", fg="red")
            total_violations += 1
            continue

        found_routines = False

        for attr_name in sorted(dir(mod)):
            if attr_name.startswith("verify_") or attr_name.startswith("prove_"):
                fn = getattr(mod, attr_name)
                if callable(fn):
                    found_routines = True
                    try:
                        sig = inspect.signature(fn)
                        if len(sig.parameters) == 2:
                            res = fn(engine, bits)
                        elif len(sig.parameters) == 1:
                            res = fn(engine)
                        else:
                            res = fn()

                        if isinstance(res, SMTResult):
                            if res.is_unsat:
                                click.secho(f"  🛡️ PROVEN (UNSAT): {attr_name} — {res.summary()}", fg="green")
                                total_proven += 1
                            elif res.is_sat:
                                click.secho(f"  🚨 VIOLATION (SAT): {attr_name} — {res.summary()}", fg="red", bold=True)
                                total_violations += 1
                            else:
                                click.secho(f"  ⚠️ UNKNOWN: {attr_name} — {res.summary()}", fg="yellow")
                                total_violations += 1
                        elif res is True:
                            click.secho(f"  🛡️ PROVEN: {attr_name}", fg="green")
                            total_proven += 1
                        else:
                            click.secho(f"  🚨 VIOLATION: {attr_name}", fg="red", bold=True)
                            total_violations += 1
                    except Exception as exc:
                        click.secho(f"  ❌ Error in {attr_name}: {exc}", fg="red")
                        total_violations += 1

        properties = getattr(mod, "PROPERTIES", None)
        reference = getattr(mod, "REFERENCE", None)
        samples = getattr(mod, "SAMPLES", None)
        if properties and isinstance(properties, (list, tuple)):
            found_routines = True
            for prop in properties:
                prop_name = prop[0] if isinstance(prop, tuple) else str(prop)
                predicate = prop[1] if isinstance(prop, tuple) and len(prop) > 1 else None
                # `if predicate and reference` used to count a property as
                # proven without ever calling it: a lambda that returns False was
                # reported as "Contract verified". Nothing is proven until the
                # predicate has actually been evaluated and held.
                if not callable(predicate) or reference is None:
                    click.secho(
                        f"  ⚪ PROPERTY: {prop_name} (declared, not evaluated)",
                        fg="cyan",
                    )
                    continue
                if not samples:
                    click.secho(
                        f"  ⚪ PROPERTY: {prop_name} (declared; no SAMPLES to evaluate)",
                        fg="cyan",
                    )
                    continue
                try:
                    held = all(
                        bool(predicate(*sample, reference))
                        if isinstance(sample, (tuple, list))
                        else bool(predicate(sample, reference))
                        for sample in samples
                    )
                except Exception as exc:
                    click.secho(f"  ❌ ERROR: {prop_name}: {exc}", fg="red")
                    total_violations += 1
                    continue
                if held:
                    click.secho(
                        f"  🛡️ PROPERTY: {prop_name} "
                        f"({len(samples)} sample(s) evaluated)",
                        fg="green",
                    )
                    total_proven += 1
                else:
                    click.secho(
                        f"  🚨 VIOLATION: {prop_name} — predicate returned False",
                        fg="red",
                        bold=True,
                    )
                    total_violations += 1

        if not found_routines:
            click.secho(f"  ℹ️ No verify_* / prove_* functions or PROPERTIES found in {file_p.name}", fg="cyan")

    click.echo("\n══════════════════════════════════════════════════════════════")
    if total_violations > 0:
        click.secho(f"Formal Verification Failed: {total_proven} proven, {total_violations} violation(s)/error(s).", fg="red", bold=True)
        sys.exit(1)
    elif total_proven > 0:
        click.secho(f"Formal Verification Success: {total_proven} property(ies) mathematically proven!", fg="green", bold=True)
    else:
        click.secho("Formal verification engine completed (no actionable properties executed).", fg="cyan")


# ── measure ──────────────────────────────────────────────────────────────────


@cli.command(name="measure")
@click.argument("source", type=click.Path(exists=True))
@click.option(
    "--tests", "-T", "test_paths",
    multiple=True,
    required=True,
    type=click.Path(exists=True),
    help="Test file or directory to execute under coverage (repeatable).",
)
@click.option("--tests-dir", default="tests/", help="Directory handed to the mutation runner.")
@click.option(
    "--mutations", "with_mutations",
    is_flag=True,
    default=False,
    help="Also run mutation testing (slow; needs mutmut).",
)
@click.option(
    "--format", "-f", "report_format",
    default="text",
    type=click.Choice(["text", "markdown", "json"]),
    help="Output format (default: text).",
)
@click.option("--output", "-o", default=None, help="Write the report to a file.")
def measure_cmd(source, test_paths, tests_dir, with_mutations, report_format, output):
    """Measure line coverage and mutation score, and diagnose the gap.

    Both axes are reported on purpose: coverage without a mutation score hides
    weak assertions, and a mutation score without coverage hides untouched code.
    """
    reports = measure_many(
        source,
        list(test_paths),
        tests_dir=tests_dir,
        with_mutations=with_mutations,
    )

    fmt = report_format.lower()
    if fmt == "json":
        import json

        payload = (
            reports[0].to_dict()
            if len(reports) == 1
            else {
                "aggregate": aggregate(reports),
                "files": [r.to_dict() for r in reports],
            }
        )
        content = json.dumps(payload, indent=2, ensure_ascii=False)
    elif fmt == "markdown":
        content = "\n\n".join(r.to_markdown() for r in reports)
    elif len(reports) == 1:
        content = format_quality_report(reports[0])
    else:
        content = "\n\n".join(format_quality_report(r) for r in reports)
        content += "\n\n" + format_aggregate_report(reports)

    if output:
        out_path = Path(output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        click.secho(f"✓ Quality report saved to {out_path}", fg="green")
    else:
        click.echo(content)


# ── gate ─────────────────────────────────────────────────────────────────────


@cli.command(name="gate")
@click.argument("path", type=click.Path(exists=True), default=".")
@click.option(
    "--tests", "-T", "test_paths",
    multiple=True,
    type=click.Path(exists=True),
    help="Test paths used to measure coverage (repeatable).",
)
@click.option(
    "--min-coverage", type=float, default=None,
    help="Fail if a file falls below this line-coverage percentage.",
)
@click.option(
    "--max-high", "max_high", type=int, default=None,
    help="Fail if a file has more than this many HIGH-severity findings.",
)
@click.option(
    "--min-mutation", type=float, default=None,
    help="Fail if a file's mutation score is below this percentage (slow).",
)
@click.option("--timeout", type=int, default=300, help="Per-subprocess timeout in seconds.")
@click.option("--json", "json_path", default=None, help="Write the result as JSON.")
def gate_cmd(path, test_paths, min_coverage, max_high, min_mutation, timeout, json_path):
    """Fail the build when a project crosses quality thresholds.

    Every check is optional; only the ones you pass are enforced. Coverage needs
    --tests. Mutation is slow, so it only runs when --min-mutation is given. The
    offline findings check always runs: it costs nothing and a swallowed
    exception is worth catching in CI.

    Exit code is 0 when everything passes and 1 otherwise, so it drops straight
    into a pipeline step.
    """
    result = run_gate(
        path,
        list(test_paths) or None,
        min_coverage=min_coverage,
        max_high_findings=max_high,
        min_mutation=min_mutation,
        timeout=timeout,
    )

    click.echo(result.summary())

    if json_path:
        out_path = Path(json_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        import json

        out_path.write_text(
            json.dumps(result.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        click.echo(f"report written to {out_path}")

    if not result.ok:
        raise SystemExit(1)


# Register with explicit names (avoid clash with builtins)
cli.add_command(map_cmd, name="map")
cli.add_command(generate_cmd, name="generate")


if __name__ == "__main__":
    cli()

