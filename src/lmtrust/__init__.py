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

from lmtrust.coverage import CoverageMatrix, TestItem, analyze_coverage
from lmtrust.verify import VerifyResult, run_mutmut, parse_mutmut_results
from lmtrust.report import generate_report
from lmtrust.scaffold import scaffold_tests
from lmtrust.analyze import (
    AnalysisResult,
    Assumption,
    Invariant,
    LLMProvider,
    CallableProvider,
    OpenAIProvider,
    AnalyzeError,
    analyze_source,
    analyze_file,
    DiagnosticKind,
    DiagnosticFinding,
    AuditResult,
    PolishSuggestion,
    PolishResult,
    audit_source,
    audit_file,
    polish_source,
    polish_file,
)
from lmtrust.audit import (
    run_audit,
    format_audit_terminal,
    write_audit_report,
    format_combined_sarif,
)
from lmtrust.heuristics import heuristic_audit
from lmtrust.polish import (
    run_polish,
    format_polish_terminal,
    format_polish_diff,
    write_polish_report,
)
from lmtrust.heal import (
    HealResult,
    heal_file,
)
from lmtrust.smt_solver import (
    is_smt_available,
    get_smt_module,
    SMTResult,
    SMTVerificationEngine,
)
from lmtrust.map import BlindSpot, BlindSpotReport, map_assumptions
from lmtrust.generate import (
    GeneratedTests,
    GenerateError,
    generate_tests,
    generate_file,
    BatchResult,
    generate_batch,
)
from lmtrust.cache import CacheProvider
from lmtrust.sandbox import (
    PytestError,
    PytestResult,
    run_pytest_sandbox,
    parse_pytest_output,
    format_errors_for_prompt,
)
from lmtrust.diff import get_changed_files, get_changed_functions
from lmtrust.profile import (
    LanguageProfile,
    TestError,
    TestRunResult,
    FunctionInfo,
)
from lmtrust.profiles import get_profile, detect_language
from lmtrust.profiles.python import PythonProfile
from lmtrust.profiles.csharp import CSharpProfile
from lmtrust.profiles.rust import RustProfile
from lmtrust.profiles.cpp import CppProfile

__all__ = [
    "CoverageMatrix",
    "TestItem",
    "analyze_coverage",
    "VerifyResult",
    "run_mutmut",
    "parse_mutmut_results",
    "generate_report",
    "scaffold_tests",
    "AnalysisResult",
    "Assumption",
    "Invariant",
    "LLMProvider",
    "CallableProvider",
    "OpenAIProvider",
    "AnalyzeError",
    "analyze_source",
    "analyze_file",
    "DiagnosticKind",
    "DiagnosticFinding",
    "AuditResult",
    "PolishSuggestion",
    "PolishResult",
    "audit_source",
    "audit_file",
    "polish_source",
    "polish_file",
    "run_audit",
    "format_audit_terminal",
    "write_audit_report",
    "format_combined_sarif",
    "heuristic_audit",
    "run_polish",
    "format_polish_terminal",
    "format_polish_diff",
    "write_polish_report",
    "HealResult",
    "heal_file",
    "is_smt_available",
    "get_smt_module",
    "SMTResult",
    "SMTVerificationEngine",
    "BlindSpot",
    "BlindSpotReport",
    "map_assumptions",
    "GeneratedTests",
    "GenerateError",
    "generate_tests",
    "generate_file",
    "BatchResult",
    "generate_batch",
    "CacheProvider",
    "PytestError",
    "PytestResult",
    "run_pytest_sandbox",
    "parse_pytest_output",
    "format_errors_for_prompt",
    "get_changed_files",
    "get_changed_functions",
    "LanguageProfile",
    "TestError",
    "TestRunResult",
    "FunctionInfo",
    "get_profile",
    "detect_language",
    "PythonProfile",
    "CSharpProfile",
    "RustProfile",
    "CppProfile",
]