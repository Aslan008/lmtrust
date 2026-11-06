# Plan v2: Map + Generate (revised per AI review)

## Change from v1
**Removed:** Hardcoded assumption-type→cell mapping table.
**Reason:** `Assumption` dataclass already has `suggested_layer`, `suggested_direction`, `severity` from LLM (analyze.py). map.py is mechanical, not semantic.

## Step 2: map.py — Cross-reference assumptions with coverage

**Pure Python, no LLM.** Takes LLM-provided assumptions + coverage matrix → blind spots.

### Data structures
```python
@dataclass
class BlindSpot:
    assumption: Assumption          # from analyze.py (has suggested_layer, direction, severity)
    covered: bool                   # True if coverage matrix has this cell
    suggested_test: str             # from assumption.how_to_violate

@dataclass
class BlindSpotReport:
    blind_spots: list[BlindSpot]
    uncovered: list[BlindSpot]      # subset where covered=False
    by_severity: dict[str, list[BlindSpot]]
    by_cell: dict[tuple[str, str], list[BlindSpot]]
    summary: str
```

### Functions
- `map_assumptions(analysis_result, coverage_matrix=None) -> BlindSpotReport`
  - For each assumption: check if (suggested_layer, suggested_direction) is in coverage_matrix.covered_cells()
  - If no coverage_matrix: all assumptions are "uncovered" (blind spots)
- `BlindSpotReport.to_markdown() -> str`
- `BlindSpotReport.to_dict() -> dict`

## Step 3: generate.py — LLM-based test generation (unchanged from v1)

### Functions
- `generate_tests(blind_spots, source_code, provider) -> GeneratedTests`
- `generate_file(source_path, analysis_result, coverage_matrix, provider) -> GeneratedTests`
- `_build_generation_prompt(blind_spots, source_code) -> str`
- `_parse_generated_code(response_text) -> str`

## CLI
- `lmtrust map <file.py> [--test-file <test_file>]` — analyze + map
- `lmtrust generate <file.py> [--test-file <test_file>] [--output <dir>]` — analyze + map + generate

## Tests
- `tests/test_map.py` — unit tests (no LLM)
- `tests/test_generate.py` — unit tests with CallableProvider mock
- `tests/dogfood/test_map.py` — blind-spot tests
- `tests/dogfood/test_generate.py` — blind-spot tests