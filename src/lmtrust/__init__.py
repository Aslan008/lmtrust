"""LMTrust — Deep Blind Spot Testing Framework.

Automates the mechanical parts of the SKILL.md pipeline:
  - coverage: Layer x Direction matrix from pytest markers
  - verify:   mutmut wrapper for mutation testing
  - report:   structured markdown/json reports
  - scaffold: test skeleton generator from AST analysis

The semantic parts (analyze, map, generate) remain the job of an LLM
via SKILL.md — this framework does NOT replace them.
"""

from lmtrust._meta import __version__  # noqa: F401  (public re-export)
from lmtrust.analyze import (
    AnalysisResult,
    AnalyzeError,
    Assumption,
    AuditResult,
    CallableProvider,
    DiagnosticFinding,
    DiagnosticKind,
    Invariant,
    LLMProvider,
    OpenAIProvider,
    PolishResult,
    PolishSuggestion,
    analyze_file,
    analyze_source,
    audit_file,
    audit_source,
    polish_file,
    polish_source,
)
from lmtrust.audit import (
    format_audit_terminal,
    format_combined_sarif,
    run_audit,
    write_audit_report,
)
from lmtrust.cache import CacheProvider
from lmtrust.coverage import CoverageMatrix, TestItem, analyze_coverage
from lmtrust.diff import get_changed_files, get_changed_functions
from lmtrust.generate import (
    BatchResult,
    GeneratedTests,
    GenerateError,
    generate_batch,
    generate_file,
    generate_tests,
)
from lmtrust.heal import (
    HealResult,
    heal_file,
)
from lmtrust.heuristics import heuristic_audit
from lmtrust.map import BlindSpot, BlindSpotReport, map_assumptions
from lmtrust.polish import (
    format_polish_diff,
    format_polish_terminal,
    run_polish,
    write_polish_report,
)
from lmtrust.profile import (
    FunctionInfo,
    LanguageProfile,
    TestError,
    TestRunResult,
)
from lmtrust.profiles import detect_language, get_profile
from lmtrust.profiles.cpp import CppProfile
from lmtrust.profiles.csharp import CSharpProfile
from lmtrust.profiles.python import PythonProfile
from lmtrust.profiles.rust import RustProfile
from lmtrust.report import generate_report
from lmtrust.sandbox import (
    PytestError,
    PytestResult,
    format_errors_for_prompt,
    parse_pytest_output,
    run_pytest_sandbox,
)
from lmtrust.scaffold import scaffold_tests
from lmtrust.smt_solver import (
    SMTResult,
    SMTVerificationEngine,
    get_smt_module,
    is_smt_available,
)
from lmtrust.verify import VerifyResult, parse_mutmut_results, run_mutmut
from lmtrust.xray import (
    XrayAvailability,
    XrayResult,
    XrayUnavailable,
    run_xray,
)
from lmtrust.xray import availability as xray_availability

__all__ = [
    "AnalysisResult",
    "AnalyzeError",
    "Assumption",
    "AuditResult",
    "BatchResult",
    "BlindSpot",
    "BlindSpotReport",
    "CSharpProfile",
    "CacheProvider",
    "CallableProvider",
    "CoverageMatrix",
    "CppProfile",
    "DiagnosticFinding",
    "DiagnosticKind",
    "FunctionInfo",
    "GenerateError",
    "GeneratedTests",
    "HealResult",
    "Invariant",
    "LLMProvider",
    "LanguageProfile",
    "OpenAIProvider",
    "PolishResult",
    "PolishSuggestion",
    "PytestError",
    "PytestResult",
    "PythonProfile",
    "RustProfile",
    "SMTResult",
    "SMTVerificationEngine",
    "TestError",
    "TestItem",
    "TestRunResult",
    "VerifyResult",
    "XrayAvailability",
    "XrayResult",
    "XrayUnavailable",
    "analyze_coverage",
    "analyze_file",
    "analyze_source",
    "audit_file",
    "audit_source",
    "detect_language",
    "format_audit_terminal",
    "format_combined_sarif",
    "format_errors_for_prompt",
    "format_polish_diff",
    "format_polish_terminal",
    "generate_batch",
    "generate_file",
    "generate_report",
    "generate_tests",
    "get_changed_files",
    "get_changed_functions",
    "get_profile",
    "get_smt_module",
    "heal_file",
    "heuristic_audit",
    "is_smt_available",
    "map_assumptions",
    "parse_mutmut_results",
    "parse_pytest_output",
    "polish_file",
    "polish_source",
    "run_audit",
    "run_mutmut",
    "run_polish",
    "run_pytest_sandbox",
    "run_xray",
    "scaffold_tests",
    "write_audit_report",
    "write_polish_report",
    "xray_availability",
]