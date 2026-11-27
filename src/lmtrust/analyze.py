"""analyze.py — LLM-based assumption extraction (Step 1 of LMTrust pipeline).

The framework owns the mechanics: prompt construction, API call, JSON parsing,
formatting. The LLM owns the semantics: identifying assumptions, invariants,
and blind spots in code.

Provider-agnostic: any LLMProvider implementation works. Default is OpenAIProvider
(requires `pip install lmtrust[analyze]`). For testing, use CallableProvider.
"""

from __future__ import annotations

import json
import os
import re
import sys
import warnings
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Protocol, runtime_checkable

# Imported explicitly (not via the package) so this stays acyclic: lmtrust/__init__
# imports this module, and _meta imports nothing from lmtrust.
from lmtrust._meta import PROJECT_URL as _PROJECT_URL
from lmtrust._meta import __version__ as _PACKAGE_VERSION

# ─── Exceptions ────────────────────────────────────────────────────────────────


class AnalyzeError(Exception):
    """Raised when LLM response cannot be parsed."""


# ─── Data Structures ───────────────────────────────────────────────────────────


class DiagnosticKind:
    """Categories of findings discovered during code audit."""

    LOGIC_BUG = "LOGIC_BUG"
    INCONSISTENCY = "INCONSISTENCY"
    VULNERABILITY = "VULNERABILITY"
    ASSUMPTION = "ASSUMPTION"
    CODE_SMELL = "CODE_SMELL"
    PERFORMANCE = "PERFORMANCE"
    CONTRACT_GAP = "CONTRACT_GAP"

    # ClassVar: DiagnosticKind is a constant namespace, never instantiated.
    ALL: ClassVar[set[str]] = {
        LOGIC_BUG,
        INCONSISTENCY,
        VULNERABILITY,
        ASSUMPTION,
        CODE_SMELL,
        PERFORMANCE,
        CONTRACT_GAP,
    }


@dataclass
class DiagnosticFinding:
    """A specific flaw, logic inconsistency, bug or smell in code."""

    kind: str               # DiagnosticKind constant
    title: str              # Brief headline e.g. "Division by zero on empty sequence"
    function: str           # Target function/method
    line: int               # Best-effort line number
    description: str        # Explanation of the defect and why it occurs
    poc_scenario: str       # Minimal reproduction call or input snippet
    suggested_layer: str    # "L4", "L8", "L9", etc.
    suggested_direction: str  # "D1", "D6", etc.
    severity: str = "MEDIUM"  # "HIGH", "MEDIUM", "LOW"
    suggested_action: str = "test"  # "test", "patch", "refactor"


@dataclass
class AuditResult:
    """Result of deep logic, bug, and inconsistency audit."""

    source_file: str
    findings: list[DiagnosticFinding] = field(default_factory=list)

    @property
    def bugs(self) -> list[DiagnosticFinding]:
        return [
            f for f in self.findings
            if f.kind in (DiagnosticKind.LOGIC_BUG, DiagnosticKind.VULNERABILITY)
        ]

    @property
    def inconsistencies(self) -> list[DiagnosticFinding]:
        return [
            f for f in self.findings
            if f.kind == DiagnosticKind.INCONSISTENCY
        ]

    @property
    def smells(self) -> list[DiagnosticFinding]:
        return [
            f for f in self.findings
            if f.kind in (
                DiagnosticKind.CODE_SMELL,
                DiagnosticKind.PERFORMANCE,
                DiagnosticKind.CONTRACT_GAP,
            )
        ]

    @property
    def high_severity_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "HIGH")

    @property
    def medium_severity_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "MEDIUM")

    @property
    def low_severity_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "LOW")

    def summary(self) -> str:
        return (
            f"Findings: {len(self.findings)} "
            f"({self.high_severity_count} HIGH, "
            f"{self.medium_severity_count} MEDIUM, "
            f"{self.low_severity_count} LOW) | "
            f"Bugs: {len(self.bugs)}, "
            f"Inconsistencies: {len(self.inconsistencies)}, "
            f"Smells: {len(self.smells)}"
        )

    def to_markdown(self) -> str:
        lines: list[str] = [
            f"# LMTrust Audit Report: `{self.source_file}`",
            "",
            f"**{self.summary()}**",
            "",
        ]

        if not self.findings:
            lines.append("✅ _No critical bugs or logical inconsistencies found._\n")
            return "\n".join(lines)

        if self.bugs:
            lines.append("## 🚨 Logic Bugs & Vulnerabilities")
            lines.append("")
            for i, b in enumerate(self.bugs, 1):
                lines.append(f"### {i}. [{b.severity}] {b.title} (`{b.function}:{b.line}`)")
                lines.append(f"- **Description:** {b.description}")
                lines.append(f"- **Proof-of-Concept / Reproduction:** `{b.poc_scenario}`")
                lines.append(f"- **Layer / Direction:** {b.suggested_layer} / {b.suggested_direction}")
                lines.append(f"- **Action:** `{b.suggested_action}`")
                lines.append("")

        if self.inconsistencies:
            lines.append("## ⚠️ Logical Inconsistencies & Contract Mismatches")
            lines.append("")
            for i, inc in enumerate(self.inconsistencies, 1):
                lines.append(f"### {i}. [{inc.severity}] {inc.title} (`{inc.function}:{inc.line}`)")
                lines.append(f"- **Description:** {inc.description}")
                lines.append(f"- **Reproduction Scenario:** `{inc.poc_scenario}`")
                lines.append(f"- **Layer / Direction:** {inc.suggested_layer} / {inc.suggested_direction}")
                lines.append("")

        if self.smells:
            lines.append("## 💡 Code Smells & Improvement Areas")
            lines.append("")
            for i, s in enumerate(self.smells, 1):
                lines.append(f"### {i}. [{s.severity}] {s.title} (`{s.function}:{s.line}`)")
                lines.append(f"- **Category:** `{s.kind}`")
                lines.append(f"- **Details:** {s.description}")
                lines.append(f"- **Layer / Direction:** {s.suggested_layer} / {s.suggested_direction}")
                lines.append("")

        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_file": self.source_file,
            "findings": [asdict(f) for f in self.findings],
            "summary": {
                "total": len(self.findings),
                "high": self.high_severity_count,
                "medium": self.medium_severity_count,
                "low": self.low_severity_count,
                "bugs": len(self.bugs),
                "inconsistencies": len(self.inconsistencies),
                "smells": len(self.smells),
            },
        }

    def to_sarif(self) -> dict[str, Any]:
        """Convert findings into standard SARIF v2.1.0 format."""
        rules_map: dict[str, dict[str, Any]] = {}
        sarif_results: list[dict[str, Any]] = []

        level_map = {
            "HIGH": "error",
            "MEDIUM": "warning",
            "LOW": "note",
        }

        for f in self.findings:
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
                            "artifactLocation": {"uri": self.source_file},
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


@dataclass
class PolishSuggestion:
    """A concrete code polish, hardening or refactoring recommendation."""

    title: str
    function: str
    line: int
    category: str           # "contract_hardening", "idiomatic", "performance", "anti_pattern"
    description: str
    before_snippet: str
    after_snippet: str
    rationale: str
    severity: str = "MEDIUM"


@dataclass
class PolishResult:
    """Result of code polish and hardening analysis."""

    source_file: str
    suggestions: list[PolishSuggestion] = field(default_factory=list)

    def summary(self) -> str:
        return f"Polish suggestions for `{self.source_file}`: {len(self.suggestions)} items"

    def to_markdown(self) -> str:
        lines: list[str] = [
            f"# LMTrust Polish & Hardening Report: `{self.source_file}`",
            "",
            f"**{self.summary()}**",
            "",
        ]
        if not self.suggestions:
            lines.append("✨ _Code is already clean, idiomatic, and robust._\n")
            return "\n".join(lines)

        for i, s in enumerate(self.suggestions, 1):
            lines.append(f"## {i}. {s.title} (`{s.function}:{s.line}`)")
            lines.append(f"- **Category:** `{s.category}`")
            lines.append(f"- **Rationale:** {s.rationale}")
            lines.append("")
            lines.append("```python")
            lines.append(f"# Before ({s.function}):")
            lines.append(s.before_snippet)
            lines.append("")
            lines.append("# After (Polished):")
            lines.append(s.after_snippet)
            lines.append("```")
            lines.append("")

        return "\n".join(lines)

    def to_diff(self) -> str:
        """Construct a unified-diff-like representation of changes."""
        diff_lines: list[str] = [
            f"--- a/{self.source_file}",
            f"+++ b/{self.source_file}",
        ]
        for s in self.suggestions:
            diff_lines.append(f"@@ -{s.line},1 +{s.line},1 @@ # {s.title}")
            for line in s.before_snippet.splitlines():
                diff_lines.append(f"- {line}")
            for line in s.after_snippet.splitlines():
                diff_lines.append(f"+ {line}")
        return "\n".join(diff_lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_file": self.source_file,
            "suggestions": [asdict(s) for s in self.suggestions],
            "total_suggestions": len(self.suggestions),
        }


@dataclass
class Assumption:
    """An implicit assumption the code makes (potential blind spot)."""

    type: str               # "range", "non_negative", "non_empty", etc.
    function: str           # containing function/method name
    line: int               # line number (best-effort from LLM)
    description: str        # "divisor ≠ 0 (division by crit_multiplier)"
    violation: str          # "crit_multiplier = 0"
    suggested_layer: str    # "L4"
    suggested_direction: str  # "D1"
    severity: str           # "HIGH", "MEDIUM", "LOW"


@dataclass
class Invariant:
    """A property that should ALWAYS hold true."""

    description: str        # "damage ≥ 0"
    function: str
    line: int
    suggested_layer: str    # "L3"
    suggested_direction: str  # "D10"


@dataclass
class AnalysisResult:
    """Result of analyzing a source file for assumptions and invariants."""

    source_file: str
    assumptions: list[Assumption] = field(default_factory=list)
    invariants: list[Invariant] = field(default_factory=list)

    @property
    def high_severity_count(self) -> int:
        return sum(1 for a in self.assumptions if a.severity == "HIGH")

    @property
    def medium_severity_count(self) -> int:
        return sum(1 for a in self.assumptions if a.severity == "MEDIUM")

    @property
    def low_severity_count(self) -> int:
        return sum(1 for a in self.assumptions if a.severity == "LOW")

    def summary(self) -> str:
        """One-line summary."""
        return (
            f"Assumptions: {len(self.assumptions)} "
            f"({self.high_severity_count} HIGH, "
            f"{self.medium_severity_count} MEDIUM, "
            f"{self.low_severity_count} LOW) | "
            f"Invariants: {len(self.invariants)}"
        )

    def to_markdown(self) -> str:
        """Formatted markdown report."""
        lines: list[str] = []
        lines.append(f"# LMTrust Analysis: `{self.source_file}`")
        lines.append("")
        lines.append(f"**{self.summary()}**")
        lines.append("")

        if self.assumptions:
            lines.append("## Assumptions (Blind Spots)")
            lines.append("")
            lines.append(
                "| # | Type | Function | Line | Description | Violation | "
                "Layer | Dir | Severity |"
            )
            lines.append(
                "|---|------|----------|------|-------------|-----------|"
                "-------|-----|----------|"
            )
            for i, a in enumerate(self.assumptions, 1):
                lines.append(
                    f"| {i} | {a.type} | {a.function} | {a.line} | "
                    f"{a.description} | {a.violation} | "
                    f"{a.suggested_layer} | {a.suggested_direction} | "
                    f"{a.severity} |"
                )
            lines.append("")

        if self.invariants:
            lines.append("## Invariants")
            lines.append("")
            lines.append(
                "| # | Description | Function | Line | Layer | Direction |"
            )
            lines.append(
                "|---|-------------|----------|------|-------|-----------|"
            )
            for i, inv in enumerate(self.invariants, 1):
                lines.append(
                    f"| {i} | {inv.description} | {inv.function} | "
                    f"{inv.line} | {inv.suggested_layer} | "
                    f"{inv.suggested_direction} |"
                )
            lines.append("")

        if not self.assumptions and not self.invariants:
            lines.append("_No assumptions or invariants found._")
            lines.append("")

        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable dict."""
        return {
            "source_file": self.source_file,
            "assumptions": [asdict(a) for a in self.assumptions],
            "invariants": [asdict(i) for i in self.invariants],
            "summary": {
                "total_assumptions": len(self.assumptions),
                "high": self.high_severity_count,
                "medium": self.medium_severity_count,
                "low": self.low_severity_count,
                "total_invariants": len(self.invariants),
            },
        }


# ─── LLM Provider Protocol ────────────────────────────────────────────────────


@runtime_checkable
class LLMProvider(Protocol):
    """Any LLM provider that can complete a prompt."""

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Return the LLM's text response for the given prompts."""
        ...


class CallableProvider:
    """Wrap a callable as an LLMProvider — for testing or custom integration.

    The callable receives (system_prompt, user_prompt) and returns a string.
    """

    def __init__(self, fn: Callable[[str, str], str]):
        self._fn = fn

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        return self._fn(system_prompt, user_prompt)


class AgentPromptReady(Exception):
    """Signal raised when no external API key is configured and an IDE/agent
    LLM should fulfill the prompt directly instead of calling OpenAI."""

    def __init__(self, system_prompt: str, user_prompt: str):
        super().__init__("Agent-LLM prompt ready")
        self.system_prompt = system_prompt
        self.user_prompt = user_prompt


class AgentPromptProvider:
    """Provider that surfaces the exact (system_prompt, user_prompt) for an
    IDE/agent LLM to answer without requiring OPENAI_API_KEY."""

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        raise AgentPromptReady(system_prompt, user_prompt)


class FileResponseProvider:
    """Provider that reads an LLM response produced by an IDE/agent from a file or stdin.

    Supports either a plain text/JSON response string, or a multi-step JSON
    envelope ``{"responses": ["...", "..."]}`` for multi-call commands like
    ``run`` or ``heal``.
    """

    def __init__(self, response_path: str | Path):
        self.response_path = str(response_path)
        if self.response_path == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(self.response_path).read_text(encoding="utf-8-sig")

        self._responses: list[str]
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None

        if isinstance(parsed, dict) and isinstance(parsed.get("responses"), list):
            self._responses = [str(item) for item in parsed["responses"]]
        else:
            self._responses = [raw]
        self._idx = 0

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        if not self._responses:
            raise ValueError(f"Empty response source: {self.response_path}")
        if self._idx < len(self._responses):
            val = self._responses[self._idx]
            self._idx += 1
            return val
        return self._responses[-1]


class AgentSessionProvider:
    """Stateful session provider for single- and multi-step Agent-LLM CLI runs.

    Caches completed prompt->response pairs by ``(session_key, sha256(prompts))``
    in the system temp directory so multi-step pipelines (``generate``, ``run``,
    ``heal``, ``batch``) can advance one IDE/agent turn per ``--response`` call
    without re-prompting already completed steps.
    """

    def __init__(
        self,
        *,
        session_key: str = "default",
        response_file: str | None = None,
        emit_prompt: bool = False,
        session_dir: str | Path | None = None,
    ):
        import hashlib
        import tempfile

        self.emit_prompt = emit_prompt
        key_hash = hashlib.sha256(session_key.encode("utf-8")).hexdigest()[:16]
        base_dir = (
            Path(session_dir)
            if session_dir is not None
            else Path(tempfile.gettempdir()) / "lmtrust_agent_session"
        )
        self.session_dir = base_dir / key_hash
        self.session_dir.mkdir(parents=True, exist_ok=True)

        self._queued: list[str] = []
        if response_file:
            fp = FileResponseProvider(response_file)
            self._queued = list(fp._responses)
        self._consumed = 0

    @staticmethod
    def _prompt_hash(system_prompt: str, user_prompt: str) -> str:
        import hashlib

        payload = f"{system_prompt}\n\x00---\x00\n{user_prompt}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        p_hash = self._prompt_hash(system_prompt, user_prompt)
        cache_file = self.session_dir / f"{p_hash}.resp"
        pending_file = self.session_dir / "pending.txt"
        pending_hash = (
            pending_file.read_text(encoding="utf-8").strip()
            if pending_file.is_file()
            else ""
        )

        # Replay earlier completed steps from cache when advancing a pending later step,
        # or when re-running without a new --response (unless --emit-prompt is forced).
        if not self.emit_prompt and cache_file.is_file():
            if not self._queued or (pending_hash and pending_hash != p_hash):
                return cache_file.read_text(encoding="utf-8")

        if not self.emit_prompt and self._consumed < len(self._queued):
            resp = self._queued[self._consumed]
            self._consumed += 1
            cache_file.write_text(resp, encoding="utf-8")
            if pending_hash == p_hash and pending_file.is_file():
                pending_file.unlink(missing_ok=True)
            return resp

        pending_file.write_text(p_hash, encoding="utf-8")
        raise AgentPromptReady(system_prompt, user_prompt)


class OpenAIProvider:
    """Default LLM provider using the OpenAI Python SDK.

    Supports any OpenAI-compatible endpoint (OpenAI, Azure, Ollama, LM Studio)
    via the ``base_url`` parameter.

    Requires ``pip install lmtrust[analyze]`` (installs the ``openai`` package).
    """

    def __init__(
        self,
        model: str = "gpt-4o-mini",
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float = 0.2,
        json_mode: bool = False,
        rate_limit_rps: float = 0.0,
    ):
        self.model = model
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = base_url
        self.temperature = temperature
        self.json_mode = json_mode
        self.rate_limit_rps = rate_limit_rps
        self._last_call_time: float = 0.0

    def _enforce_rate_limit(self) -> None:
        """Sleep if needed to respect the rate limit (requests per second)."""
        if self.rate_limit_rps <= 0:
            return
        import time
        min_interval = 1.0 / self.rate_limit_rps
        elapsed = time.monotonic() - self._last_call_time
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        self._last_call_time = time.monotonic()

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self._enforce_rate_limit()

        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ImportError(
                "The 'openai' package is required for OpenAIProvider. "
                "Install it with: pip install lmtrust[analyze]"
            ) from exc

        client_kwargs: dict[str, Any] = {"api_key": self.api_key}
        if self.base_url:
            client_kwargs["base_url"] = self.base_url

        client = OpenAI(**client_kwargs)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.temperature,
        }
        if self.json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        response = client.chat.completions.create(**kwargs)
        return response.choices[0].message.content or ""


# ─── Prompt Construction ───────────────────────────────────────────────────────

_SYSTEM_PROMPT = """\
You are a blind spot testing analyst. Your job is to analyze source code and \
extract implicit assumptions and invariants that the code makes.

## Assumption Types

| Type | Pattern in code | What's assumed | How to violate |
|------|-----------------|----------------|----------------|
| Range | `x / y` | y ≠ 0 | `y = 0` |
| Non-negative | `math.sqrt(x)` | x ≥ 0 | `x = -1` |
| Finite | `x * y` | x, y finite | `NaN`, `Inf` |
| Non-null | `obj.method()` | obj ≠ None | `obj = None` |
| Non-empty | `list[0]` | list non-empty | `list = []` |
| Within bounds | `arr[i]` | 0 ≤ i < len(arr) | `i = len(arr)` |
| Initialized | `self.x` | self.x set | call before init |
| Ordering | `init(); use()` | init before use | `use()` without `init()` |
| State valid | `self.hp -= dmg` | self.hp ≥ dmg | `dmg > self.hp` |
| Resource available | `file.read()` | file open | file closed |

## Test Layers (for suggested_layer field)

| Layer | Question |
|-------|----------|
| L0 | Smoke — does it run at all? |
| L1 | Contract — does it do what it says? |
| L2 | Boundary — what happens at edges? |
| L3 | Property — what is ALWAYS true? |
| L4 | Adversarial — what if assumptions are false? |
| L4b | Fallback — what when primary path is unavailable? |
| L5 | State — are all states reachable? |
| L6 | Cross-System — does A+B break? |
| L7 | Compositional — do two things break together? |
| L8 | Temporal — does order matter? |
| L9 | Negative Space — what should NOT happen? |

## Test Directions (for suggested_direction field)

| Direction | What it checks |
|-----------|---------------|
| D1 | Math/Numeric — float precision, overflow, NaN/Inf, division |
| D2 | State/Transition — state machines, lifecycle |
| D3 | Data Integrity — corruption, loss, consistency |
| D4 | Error Handling — propagation, recovery, cascading |
| D5 | Resource — leaks, exhaustion, cleanup |
| D6 | Concurrency — race conditions, deadlocks |
| D7 | API Contract — interface violations, protocol |
| D8 | Security — injection, overflow, privilege |
| D9 | Performance — degradation, memory growth |
| D10 | Invariant — conservation, monotonicity, bounds |

## Output Format

Return ONLY valid JSON (no markdown fences, no commentary). The JSON must have \
this exact schema:

{
  "assumptions": [
    {
      "type": "range",
      "function": "calculate_damage",
      "line": 15,
      "description": "divisor ≠ 0 (division by crit_multiplier)",
      "violation": "crit_multiplier = 0",
      "suggested_layer": "L4",
      "suggested_direction": "D1",
      "severity": "HIGH"
    }
  ],
  "invariants": [
    {
      "description": "damage ≥ 0",
      "function": "calculate_damage",
      "line": 20,
      "suggested_layer": "L3",
      "suggested_direction": "D10"
    }
  ]
}

Rules:
- `severity` must be one of: "HIGH", "MEDIUM", "LOW"
- `suggested_layer` must be one of: L0, L1, L2, L3, L4, L4b, L5, L6, L7, L8, L9
- `suggested_direction` must be one of: D1-D10
- `line` is a best-effort line number (integer, 0 if unknown)
- If no assumptions or invariants are found, return empty arrays
- Do NOT include markdown code fences in your response
"""


def _build_user_prompt(
    source: str,
    filename: str,
    functions: list[str] | None = None,
) -> str:
    """Build the user prompt containing the code to analyze.

    Args:
        source: Full Python source code (always sent in full for context).
        filename: Name of the source file.
        functions: If provided, instruct the LLM to analyze ONLY these
            functions and ignore the rest. The full source is still sent
            so the LLM has context (imports, constants, helpers).
    """
    prompt = (
        f"Analyze the following Python code for implicit assumptions and "
        f"invariants.\n\nFile: {filename}\n\n"
        f"```python\n{source}\n```\n\n"
    )
    if functions:
        fn_list = ", ".join(functions)
        prompt += (
            f"**IMPORTANT**: Analyze ONLY these functions: [{fn_list}]. "
            f"Ignore all other functions in the file. "
            f"Only return assumptions and invariants for the listed functions.\n\n"
        )
    prompt += "Return JSON with 'assumptions' and 'invariants' arrays as specified."
    return prompt


# ─── JSON Response Parsing ─────────────────────────────────────────────────────


def _strip_fences(text: str) -> str:
    """Remove markdown code fences if present.

    Matches any language tag (json, python, etc.) or plain fences.
    """
    match = re.search(r"```(?:\w+)?\s*\n?(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.strip()


def _parse_assumption(data: dict) -> Assumption | None:
    """Parse a single assumption dict. Returns None if invalid."""
    try:
        return Assumption(
            type=str(data.get("type", "unknown")),
            function=str(data.get("function", "<unknown>")),
            line=int(data.get("line", 0)),
            description=str(data.get("description", "")),
            violation=str(data.get("violation", "")),
            suggested_layer=str(data.get("suggested_layer", "L4")),
            suggested_direction=str(data.get("suggested_direction", "D1")),
            severity=str(data.get("severity", "MEDIUM")).upper(),
        )
    except (TypeError, ValueError) as exc:
        warnings.warn(f"Skipping invalid assumption entry: {exc}", stacklevel=2)
        return None


def _parse_invariant(data: dict) -> Invariant | None:
    """Parse a single invariant dict. Returns None if invalid."""
    try:
        return Invariant(
            description=str(data.get("description", "")),
            function=str(data.get("function", "<unknown>")),
            line=int(data.get("line", 0)),
            suggested_layer=str(data.get("suggested_layer", "L3")),
            suggested_direction=str(data.get("suggested_direction", "D10")),
        )
    except (TypeError, ValueError) as exc:
        warnings.warn(f"Skipping invalid invariant entry: {exc}", stacklevel=2)
        return None


def _parse_response(text: str) -> tuple[list[Assumption], list[Invariant]]:
    """Parse the LLM's text response into assumptions and invariants.

    Tolerates:
    - Markdown code fences around JSON
    - Missing optional fields (line defaults to 0, type to "unknown")
    - Individual malformed entries (skipped with warning)

    Raises:
        AnalyzeError: If the response is not valid JSON at all.
    """
    if text is None:
        raise AnalyzeError("LLM response is None — provider returned no content.")

    cleaned = _strip_fences(text)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AnalyzeError(
            f"LLM response is not valid JSON: {exc.msg} (line {exc.lineno})"
        ) from exc

    if not isinstance(data, dict):
        raise AnalyzeError(
            f"Expected JSON object, got {type(data).__name__}"
        )

    assumptions: list[Assumption] = []
    assumptions_raw = data.get("assumptions", [])
    if isinstance(assumptions_raw, list):
        for entry in assumptions_raw:
            if isinstance(entry, dict):
                parsed_assumption = _parse_assumption(entry)
                if parsed_assumption is not None:
                    assumptions.append(parsed_assumption)

    invariants: list[Invariant] = []
    invariants_raw = data.get("invariants", [])
    if isinstance(invariants_raw, list):
        for entry in invariants_raw:
            if isinstance(entry, dict):
                parsed_invariant = _parse_invariant(entry)
                if parsed_invariant is not None:
                    invariants.append(parsed_invariant)

    return assumptions, invariants


# ─── Public API: Analysis ──────────────────────────────────────────────────────


def analyze_source(
    source: str,
    filename: str = "<unknown>",
    provider: LLMProvider | None = None,
    functions: list[str] | None = None,
) -> AnalysisResult:
    """Analyze source code for assumptions and invariants using an LLM.

    Args:
        source: Source code string (always sent in full for context).
        filename: Name of the source file (for reporting).
        provider: LLM provider to use. If None, creates OpenAIProvider
            from environment variables (requires OPENAI_API_KEY).
        functions: If provided, instruct the LLM to analyze ONLY these
            functions and ignore the rest. The full source is still sent
            so the LLM has context (imports, constants, helpers).
            Use for incremental/diff analysis to save LLM cost.

    Returns:
        AnalysisResult with assumptions and invariants.

    Raises:
        AnalyzeError: If the LLM response cannot be parsed.
        ImportError: If using default OpenAIProvider and 'openai' not installed.
    """
    if provider is None:
        provider = OpenAIProvider()

    system_prompt = _SYSTEM_PROMPT
    user_prompt = _build_user_prompt(source, filename, functions)

    raw_response = provider.complete(system_prompt, user_prompt)
    assumptions, invariants = _parse_response(raw_response)

    return AnalysisResult(
        source_file=filename,
        assumptions=assumptions,
        invariants=invariants,
    )


def analyze_file(
    path: str | Path,
    provider: LLMProvider | None = None,
    functions: list[str] | None = None,
) -> AnalysisResult:
    """Analyze a source file for assumptions and invariants.

    Args:
        path: Path to the source file.
        provider: LLM provider to use. If None, creates OpenAIProvider
            from environment variables.
        functions: If provided, instruct the LLM to analyze ONLY these
            functions and ignore the rest.

    Returns:
        AnalysisResult with assumptions and invariants.
    """
    path = Path(path)
    source = path.read_text(encoding="utf-8-sig")
    return analyze_source(source, filename=str(path), provider=provider, functions=functions)


# ─── Audit System Prompt & Parsing ─────────────────────────────────────────────

_AUDIT_SYSTEM_PROMPT = """\
You are a Principal Software Auditor and Logic Vulnerability Hunter.
Your task is to analyze source code and find REAL bugs, logical inconsistencies, \
broken invariants, concurrency/temporal flaws, and negative-space oversights.

Focus on high signal-to-noise ratio:
- Identify genuine defects, unhandled edge cases, and contract mismatches.
- For EVERY finding, provide a concrete `poc_scenario` (Proof of Concept minimal reproduction call or input snippet).

## Finding Kinds:
- `LOGIC_BUG`: Zero division, unhandled null/None, broken condition, off-by-one, integer overflow, state corruption.
- `INCONSISTENCY`: Contradictory assumptions between caller and callee, mismatched error conventions (None vs exception vs sentinel).
- `VULNERABILITY`: Unvalidated input injection, unconstrained memory/resource exhaustion, race conditions, path traversal.
- `ASSUMPTION`: Fragile hidden assumption requiring explicit boundary defense.
- `CODE_SMELL`: Anti-patterns, extreme cyclomatic complexity, tight coupling.
- `PERFORMANCE`: O(N^2) hot loop, redundant allocations/clones, blocking operations in async.
- `CONTRACT_GAP`: Missing invariant defense ("Parse, don't validate" opportunity).

## Output Format
Return ONLY valid JSON (no markdown fences, no commentary):
{
  "findings": [
    {
      "kind": "LOGIC_BUG",
      "title": "Uncaught NoneType dereference in user checkout",
      "function": "process_checkout",
      "line": 42,
      "description": "If user.payment_method is None, calling .charge() raises AttributeError/NullReference",
      "poc_scenario": "process_checkout(User(payment_method=None))",
      "suggested_layer": "L4",
      "suggested_direction": "D4",
      "severity": "HIGH",
      "suggested_action": "patch"
    }
  ]
}

Rules:
- `kind` must be one of: LOGIC_BUG, INCONSISTENCY, VULNERABILITY, ASSUMPTION, CODE_SMELL, PERFORMANCE, CONTRACT_GAP
- `severity` must be one of: "HIGH", "MEDIUM", "LOW"
- `suggested_action` must be one of: "patch", "test", "refactor"
- `suggested_layer`: L0-L9 or L4b
- `suggested_direction`: D1-D12
- If no findings exist, return `{"findings": []}`.
"""


def _build_audit_user_prompt(
    source: str,
    filename: str,
    functions: list[str] | None = None,
    language: str = "python",
) -> str:
    prompt = (
        f"Perform a deep logic defect, inconsistency, and bug audit on this {language} code.\n\n"
        f"File: {filename}\n\n"
        f"```{language}\n{source}\n```\n\n"
    )
    if functions:
        fn_list = ", ".join(functions)
        prompt += (
            f"**IMPORTANT**: Audit ONLY these functions: [{fn_list}]. "
            f"Context from the rest of the file may be used, but report findings only for the specified functions.\n\n"
        )
    prompt += "Return JSON with a 'findings' array as specified."
    return prompt


def _parse_audit_finding(data: dict) -> DiagnosticFinding | None:
    try:
        kind = str(data.get("kind", DiagnosticKind.LOGIC_BUG)).upper()
        if kind not in DiagnosticKind.ALL:
            kind = DiagnosticKind.LOGIC_BUG
        return DiagnosticFinding(
            kind=kind,
            title=str(data.get("title", "Unnamed finding")),
            function=str(data.get("function", "<unknown>")),
            line=int(data.get("line", 0)),
            description=str(data.get("description", "")),
            poc_scenario=str(data.get("poc_scenario", "N/A")),
            suggested_layer=str(data.get("suggested_layer", "L4")),
            suggested_direction=str(data.get("suggested_direction", "D1")),
            severity=str(data.get("severity", "MEDIUM")).upper(),
            suggested_action=str(data.get("suggested_action", "patch")),
        )
    except (TypeError, ValueError) as exc:
        warnings.warn(f"Skipping invalid audit finding entry: {exc}", stacklevel=2)
        return None


def _parse_audit_response(text: str) -> list[DiagnosticFinding]:
    if text is None:
        raise AnalyzeError("LLM response is None — provider returned no content.")

    cleaned = _strip_fences(text)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AnalyzeError(f"LLM audit response is not valid JSON: {exc.msg}") from exc

    if not isinstance(data, dict):
        raise AnalyzeError(f"Expected JSON object, got {type(data).__name__}")

    findings: list[DiagnosticFinding] = []
    raw_findings = data.get("findings", [])
    if isinstance(raw_findings, list):
        for entry in raw_findings:
            if isinstance(entry, dict):
                f = _parse_audit_finding(entry)
                if f is not None:
                    findings.append(f)
    return findings


# ─── Public API: Audit ─────────────────────────────────────────────────────────


def audit_source(
    source: str,
    filename: str = "<unknown>",
    provider: LLMProvider | None = None,
    functions: list[str] | None = None,
    language: str = "python",
    offline: bool = False,
) -> AuditResult:
    """Audit source code for bugs, inconsistencies, and risks.

    With ``provider=None`` (or ``offline=True``) the audit runs fully offline
    against the static heuristics in :mod:`lmtrust.heuristics` instead of
    raising because no LLM credentials are configured.
    """
    if offline or provider is None:
        # Imported lazily: lmtrust.heuristics imports DiagnosticFinding from this
        # module, so a top-level import here would be circular.
        from lmtrust.heuristics import heuristic_audit

        findings = heuristic_audit(
            source,
            filename=filename,
            language=language,
            functions=functions,
        )
        return AuditResult(source_file=filename, findings=findings)

    system_prompt = _AUDIT_SYSTEM_PROMPT
    user_prompt = _build_audit_user_prompt(source, filename, functions, language=language)

    raw_response = provider.complete(system_prompt, user_prompt)
    findings = _parse_audit_response(raw_response)

    return AuditResult(source_file=filename, findings=findings)


def audit_file(
    path: str | Path,
    provider: LLMProvider | None = None,
    functions: list[str] | None = None,
    language: str = "python",
    offline: bool = False,
) -> AuditResult:
    """Audit a source file for bugs, inconsistencies, and risks."""
    path = Path(path)
    source = path.read_text(encoding="utf-8-sig")
    return audit_source(
        source,
        filename=str(path),
        provider=provider,
        functions=functions,
        language=language,
        offline=offline,
    )


# ─── Polish System Prompt & Parsing ────────────────────────────────────────────

_POLISH_SYSTEM_PROMPT = """\
You are a Principal Code Architect and Software Craftsman.
Your task is to analyze source code and propose high-leverage code polish, \
idiomatic refactorings, contract hardening, and performance improvements.

## Polish Categories:
- `contract_hardening`: Replace loose types / manual null checks with type-safe contracts ("Parse, don't validate", Pydantic, newtypes, NonZero, records, Option/Result).
- `idiomatic`: Make code idiomatic for the target language (guard clauses, pattern matching, clean comprehensions, RAII).
- `performance`: Eliminate accidental quadratic behavior, redundant allocations/copies.
- `anti_pattern`: Eliminate hidden global state, temporal coupling, deeply nested conditions.

## Output Format
Return ONLY valid JSON (no markdown fences, no commentary):
{
  "suggestions": [
    {
      "title": "Harden user input with Pydantic/Record contract",
      "function": "create_order",
      "line": 25,
      "category": "contract_hardening",
      "description": "Convert raw dict payload to strongly-typed OrderRequest to guarantee non-empty items at parse time",
      "before_snippet": "def create_order(payload: dict):\n    if 'items' not in payload or not payload['items']:\n        raise ValueError('no items')",
      "after_snippet": "def create_order(request: OrderRequest):\n    # Validation is guaranteed by OrderRequest constructor\n    ...",
      "rationale": "Makes invalid states unrepresentable and simplifies downstream logic",
      "severity": "MEDIUM"
    }
  ]
}

Rules:
- `category` must be one of: "contract_hardening", "idiomatic", "performance", "anti_pattern"
- `before_snippet` and `after_snippet` must contain clean, relevant snippets
- If no polish is needed, return `{"suggestions": []}`.
"""


def _build_polish_user_prompt(
    source: str,
    filename: str,
    functions: list[str] | None = None,
    focus: str = "all",
    language: str = "python",
) -> str:
    prompt = (
        f"Propose code polish, contract hardening, and refactoring for this {language} code.\n\n"
        f"Focus area: {focus}\n"
        f"File: {filename}\n\n"
        f"```{language}\n{source}\n```\n\n"
    )
    if functions:
        fn_list = ", ".join(functions)
        prompt += f"**IMPORTANT**: Focus recommendations on: [{fn_list}].\n\n"
    prompt += "Return JSON with a 'suggestions' array as specified."
    return prompt


def _parse_polish_suggestion(data: dict) -> PolishSuggestion | None:
    try:
        return PolishSuggestion(
            title=str(data.get("title", "Code Polish")),
            function=str(data.get("function", "<unknown>")),
            line=int(data.get("line", 0)),
            category=str(data.get("category", "idiomatic")),
            description=str(data.get("description", "")),
            before_snippet=str(data.get("before_snippet", "")),
            after_snippet=str(data.get("after_snippet", "")),
            rationale=str(data.get("rationale", "")),
            severity=str(data.get("severity", "MEDIUM")).upper(),
        )
    except (TypeError, ValueError) as exc:
        warnings.warn(f"Skipping invalid polish suggestion: {exc}", stacklevel=2)
        return None


def _parse_polish_response(text: str) -> list[PolishSuggestion]:
    if text is None:
        raise AnalyzeError("LLM response is None — provider returned no content.")

    cleaned = _strip_fences(text)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AnalyzeError(f"LLM polish response is not valid JSON: {exc.msg}") from exc

    if not isinstance(data, dict):
        raise AnalyzeError(f"Expected JSON object, got {type(data).__name__}")

    suggestions: list[PolishSuggestion] = []
    raw_suggestions = data.get("suggestions", [])
    if isinstance(raw_suggestions, list):
        for entry in raw_suggestions:
            if isinstance(entry, dict):
                s = _parse_polish_suggestion(entry)
                if s is not None:
                    suggestions.append(s)
    return suggestions


# ─── Public API: Polish ────────────────────────────────────────────────────────


def polish_source(
    source: str,
    filename: str = "<unknown>",
    provider: LLMProvider | None = None,
    functions: list[str] | None = None,
    focus: str = "all",
    language: str = "python",
) -> PolishResult:
    """Analyze source code for polish and hardening opportunities."""
    if provider is None:
        provider = OpenAIProvider()

    system_prompt = _POLISH_SYSTEM_PROMPT
    user_prompt = _build_polish_user_prompt(
        source,
        filename,
        functions=functions,
        focus=focus,
        language=language,
    )

    raw_response = provider.complete(system_prompt, user_prompt)
    suggestions = _parse_polish_response(raw_response)

    return PolishResult(source_file=filename, suggestions=suggestions)


def polish_file(
    path: str | Path,
    provider: LLMProvider | None = None,
    functions: list[str] | None = None,
    focus: str = "all",
    language: str = "python",
) -> PolishResult:
    """Analyze a source file for polish and hardening opportunities."""
    path = Path(path)
    source = path.read_text(encoding="utf-8-sig")
    return polish_source(
        source,
        filename=str(path),
        provider=provider,
        functions=functions,
        focus=focus,
        language=language,
    )

