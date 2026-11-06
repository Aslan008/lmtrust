# Plan: Map + Generate modules

## Goal
Complete the LMTrust pipeline: `Analyze → Map → Generate → Verify → Report`
Steps 2 (Map) and 3 (Generate) are the missing links.

## Step 2: map.py — Assumption → Blind Spot mapping

**Pure Python, no LLM.** Maps assumptions from `analyze.py` to Layer×Direction cells.

### Data structures
```python
@dataclass
class BlindSpot:
    assumption: Assumption          # from analyze.py
    layer: str                      # suggested layer (L2, L4, L5, L8...)
    direction: str                  # suggested direction (D1, D2, D5, D7, D8...)
    severity: str                   # "HIGH" | "MEDIUM" | "LOW"
    covered: bool                   # True if coverage matrix has this cell
    suggested_test: str             # human-readable test description

@dataclass
class BlindSpotReport:
    blind_spots: list[BlindSpot]
    uncovered: list[BlindSpot]      # subset where covered=False
    by_severity: dict[str, list[BlindSpot]]
    by_cell: dict[tuple[str, str], list[BlindSpot]]
    summary: str                    # "6 blind spots: 2 HIGH, 3 MEDIUM, 1 LOW"
```

### Mapping logic (assumption type → cells)
| Type | Layer(s) | Direction | Severity |
|------|----------|-----------|----------|
| Range | L4, L2 | D1 | HIGH |
| Non-negative | L4, L2 | D1 | MEDIUM |
| Finite | L4 | D1 | MEDIUM |
| Non-null | L4 | D7 | HIGH |
| Non-empty | L4, L2 | D1 | MEDIUM |
| Within bounds | L4, L2 | D1 | MEDIUM |
| Initialized | L4 | D7 | MEDIUM |
| Ordering | L4, L8 | D8 | MEDIUM |
| State valid | L4, L5 | D2 | HIGH |
| Resource available | L4, L4b | D5 | MEDIUM |

### Functions
- `map_assumptions(analysis_result, coverage_matrix=None) -> BlindSpotReport`
- `_map_to_cells(assumption) -> list[tuple[str, str]]`
- `_assess_severity(assumption_type) -> str`
- `BlindSpotReport.to_markdown() -> str`
- `BlindSpotReport.to_dict() -> dict`

## Step 3: generate.py — LLM-based test generation

**LLM-based.** Takes blind spots + source code, generates real test functions.

### Data structures
```python
@dataclass
class GeneratedTests:
    code: str                       # full Python test file content
    test_count: int                 # number of test functions
    blind_spots_covered: int        # how many blind spots have tests
    markers: list[tuple[str, str]]  # (layer, direction) pairs used

@dataclass
class GenerateError(Exception):
    message: str
```

### Functions
- `generate_tests(blind_spots, source_code, provider) -> GeneratedTests`
- `generate_file(source_path, analysis_result, coverage_matrix, provider) -> GeneratedTests`
- `_build_generation_prompt(blind_spots, source_code) -> str`
- `_parse_generated_code(response_text) -> str`  (strip markdown fences)

### LLM prompt strategy
- System: "You are a blind spot test generator. Generate pytest tests that VIOLATE each assumption. Tests should use @pytest.mark.lmtrust markers. Tests are EXPECTED to fail."
- User: source code + list of blind spots with suggested layer/direction
- Response: complete Python test file with imports, test classes, markers

## CLI changes
- `lmtrust map <file.py> --test-file <test_file>` — analyze + map, show blind spots
- `lmtrust generate <file.py> --test-file <test_file> --output <dir>` — analyze + map + generate tests

## Tests
- `tests/test_map.py` — unit tests for mapping logic (no LLM)
- `tests/test_generate.py` — unit tests with CallableProvider mock
- `tests/dogfood/test_map.py` — blind-spot tests for map.py
- `tests/dogfood/test_generate.py` — blind-spot tests for generate.py

## __init__.py exports
Add: `BlindSpot`, `BlindSpotReport`, `map_assumptions`, `GeneratedTests`, `generate_tests`, `generate_file`