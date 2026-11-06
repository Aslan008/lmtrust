# Implementation Plan: analyze.py — LLM-Based Assumption Extraction (Revised)

## Why revised

The original plan used AST heuristics for semantic analysis. This violates the LMTrust architecture boundary: **Framework = mechanics, LLM = semantics**. AST heuristics produce false positives (`x / (len(items) + 1)` flagged as division-by-zero risk) and miss real blind spots. The correct approach: `analyze.py` is an LLM client that sends code + SKILL.md context to a model, receives structured JSON, and formats the output.

## Architecture

```
Source code ──→ _build_prompt() ──→ LLM provider ──→ _parse_response() ──→ AnalysisResult
                 (mechanics)         (semantics)        (mechanics)          (mechanics)
```

The framework owns: prompt construction, API call, JSON parsing, formatting, report generation.
The LLM owns: semantic analysis (identifying assumptions, invariants, blind spots).

## Data Structures

### `Assumption` dataclass
```python
@dataclass
class Assumption:
    type: str               # "range", "non_negative", "non_empty", etc.
    function: str           # containing function/method name
    line: int               # line number (best-effort from LLM)
    description: str        # "divisor ≠ 0 (division by crit_multiplier)"
    violation: str          # "crit_multiplier = 0"
    suggested_layer: str    # "L4"
    suggested_direction: str # "D1"
    severity: str           # "HIGH", "MEDIUM", "LOW"
```

### `Invariant` dataclass
```python
@dataclass
class Invariant:
    description: str        # "damage ≥ 0"
    function: str
    line: int
    suggested_layer: str    # "L3"
    suggested_direction: str # "D10"
```

### `AnalysisResult` dataclass
```python
@dataclass
class AnalysisResult:
    source_file: str
    assumptions: list[Assumption]
    invariants: list[Invariant]

    def to_markdown(self) -> str
    def to_dict(self) -> dict
    def summary(self) -> str  # one-line summary
```

## LLM Provider Abstraction

### `LLMProvider` protocol
```python
@runtime_checkable
class LLMProvider(Protocol):
    def complete(self, system_prompt: str, user_prompt: str) -> str: ...
```

### `OpenAIProvider` (default implementation)
- Uses `openai` Python package (pip install openai)
- Configurable: `model`, `api_key`, `base_url`, `temperature`
- `api_key` from `OPENAI_API_KEY` env var or constructor arg
- `base_url` supports OpenAI, Azure, Ollama, LM Studio, any OpenAI-compatible API
- Lazy import: `openai` is an optional dependency (`pip install lmtrust[analyze]`)

### `CallableProvider` (for testing/custom)
- Wraps a `Callable[[str, str], str]` — any function that takes (system, user) and returns text
- Used in tests as a mock, and by users who want custom LLM integration

## Prompt Construction

### System prompt (built once, cached)
Includes:
1. Role: "You are a blind spot testing analyst."
2. The SKILL.md Step 1 table (10 assumption types with patterns, violations)
3. The layer taxonomy (L0-L9 + L4b, one line each)
4. The direction taxonomy (D1-D10, one line each)
5. Output schema: JSON with `assumptions` and `invariants` arrays
6. Instruction: "Return ONLY valid JSON, no markdown fences."

### User prompt
```
Analyze the following Python code for implicit assumptions and invariants.

File: {filename}

```python
{source_code}
```

Return JSON with this schema:
{
  "assumptions": [
    {"type": "...", "function": "...", "line": 0, "description": "...",
     "violation": "...", "suggested_layer": "L4", "suggested_direction": "D1",
     "severity": "HIGH"}
  ],
  "invariants": [
    {"description": "...", "function": "...", "line": 0,
     "suggested_layer": "L3", "suggested_direction": "D10"}
  ]
}
```

## JSON Parsing

`_parse_response(text: str) -> tuple[list[Assumption], list[Invariant]]`
- Strip markdown fences if present (` ```json ... ``` `)
- `json.loads()` the result
- Validate required fields, skip invalid entries with warning
- Tolerate missing `line` (default 0), missing `type` (default "unknown")
- Raise `AnalyzeError` on completely unparseable response

## API

```python
def analyze_source(source: str, filename: str = "<unknown>",
                   provider: LLMProvider | None = None) -> AnalysisResult
def analyze_file(path: str | Path,
                 provider: LLMProvider | None = None) -> AnalysisResult
```

- `provider=None` → default `OpenAIProvider` from env vars
- `provider=CallableProvider(lambda s, u: "...")` → for testing/custom

## CLI Integration

```bash
lmtrust analyze <file.py> [--model gpt-4o] [--format markdown|json] [--output report.md]
```

- Reads `OPENAI_API_KEY` from env
- `--model` defaults to `gpt-4o-mini`
- `--base-url` for custom endpoints (Ollama, etc.)
- Prints assumptions table + invariants list to stdout
- `--output` writes to file

## Dependencies

- `openai` — optional dependency: `pip install lmtrust[analyze]`
- Added to `pyproject.toml` under `[project.optional-dependencies]`

## Testing Strategy

### Unit tests (`tests/test_analyze.py`) — LLM mocked
- `test_build_system_prompt` — contains SKILL.md table, layer/direction taxonomy
- `test_build_user_prompt` — contains filename and source code
- `test_parse_response_valid` — valid JSON → correct Assumption/Invariant objects
- `test_parse_response_with_fences` — strips markdown fences
- `test_parse_response_empty` — empty assumptions/invariants
- `test_parse_response_missing_fields` — defaults for missing `line`, `type`
- `test_parse_response_malformed` — raises `AnalyzeError`
- `test_parse_response_partial` — some entries valid, some invalid
- `test_analyze_source_with_mock_provider` — end-to-end with CallableProvider
- `test_analyze_file_with_mock_provider` — reads file, calls provider
- `test_analysis_result_to_markdown` — formatted output
- `test_analysis_result_to_dict` — JSON-serializable
- `test_analysis_result_summary` — one-line summary
- `test_callable_provider` — wraps callable correctly

### Dogfood tests (`tests/dogfood/test_analyze.py`) — blind spots
- L0: smoke — `analyze_source` callable, returns `AnalysisResult`
- L1: contract — `Assumption` has all required fields, types correct
- L2: boundary — empty source, single function, large source
- L4: adversarial — malformed JSON, missing arrays, extra fields, Unicode
- L9: negative space — no crash on empty response, no false data on garbage

### Integration test (skipped without API key)
- `@pytest.mark.slow`
- Skips if `OPENAI_API_KEY` not set
- Runs `analyze_file` on a real template (e.g., `templates/l4_adversarial.py`)
- Asserts at least 1 assumption found

## Files to Create/Modify

| File | Action | Lines |
|------|--------|-------|
| `src/lmtrust/analyze.py` | CREATE | ~300 |
| `src/lmtrust/__init__.py` | MODIFY — add exports | +5 |
| `src/lmtrust/cli.py` | MODIFY — add `analyze` command | +30 |
| `tests/test_analyze.py` | CREATE | ~200 |
| `tests/dogfood/test_analyze.py` | CREATE | ~150 |
| `pyproject.toml` | MODIFY — add `openai` optional dep | +3 |
| `README.md` | MODIFY — document `analyze` command | +10 |