# Implementation Plan: analyze.py — AST-Based Assumption Extraction

## Goal

Automate Step 1 of the LMTrust pipeline: extract implicit assumptions and invariants from Python source code via AST analysis. This is the only unautomated pipeline step (Analyze → Map → Generate → Verify → Report).

## Data Structures

### `Assumption` dataclass
```python
@dataclass
class Assumption:
    type: str               # "range", "non_negative", "non_empty", etc.
    location: str           # "function_name:line_number"
    function: str           # containing function/method name
    line: int               # line number
    description: str        # "y ≠ 0 (division)"
    violation: str          # "y = 0"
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
```

## AST Patterns to Detect (10 patterns)

| # | AST Pattern | Assumption | Violation | Layer | Dir | Severity |
|---|-------------|-----------|-----------|-------|-----|----------|
| 1 | `ast.BinOp(op=ast.Div)` | divisor ≠ 0 | divisor = 0 | L4 | D1 | HIGH |
| 2 | `ast.Subscript` (e.g. `arr[i]`) | 0 ≤ i < len(arr) | i = len(arr) | L4 | D1 | HIGH |
| 3 | `ast.Call` on `ast.Attribute` (e.g. `obj.method()`) | obj ≠ None | obj = None | L4 | D4 | MEDIUM |
| 4 | `ast.Attribute` on `ast.Name(id="self")` | self.x initialized | call before __init__ | L5 | D2 | MEDIUM |
| 5 | `ast.Call` to `math.sqrt` | x ≥ 0 | x = -1 | L4 | D1 | HIGH |
| 6 | `ast.Subscript` with `ast.Constant(0)` (e.g. `list[0]`) | list non-empty | list = [] | L4 | D3 | MEDIUM |
| 7 | `ast.AugAssign(op=ast.Sub)` on `self.x` (e.g. `self.hp -= dmg`) | self.x ≥ value | value > self.x | L5 | D2 | MEDIUM |
| 8 | `ast.Call` to `file.read`/`file.write` | file is open | file closed | L6 | D5 | MEDIUM |
| 9 | `ast.BinOp(op=ast.Mod)` (modulo) | divisor ≠ 0 | divisor = 0 | L4 | D1 | HIGH |
| 10 | `ast.Compare` with `ast.Lt`/`ast.LtE` (e.g. `x < max`) | bounds check | x = max+1 | L2 | D1 | LOW |

## Invariant Detection (3 patterns)

| # | Pattern | Invariant | Layer | Dir |
|---|---------|-----------|-------|-----|
| 1 | Function returns `ast.Constant` or arithmetic → infer type | Return type consistent | L3 | D10 |
| 2 | `self.x += val` (only increases) | Monotonic increase | L3 | D10 |
| 3 | `assert` statements | Explicit invariant | L3 | D10 |

## API

```python
def analyze_source(source: str, filename: str = "<unknown>") -> AnalysisResult
def analyze_file(path: str | Path) -> AnalysisResult
```

## CLI Integration

Add `lmtrust analyze <file.py>` command to cli.py:
- Prints assumptions table (type, location, severity, suggested test)
- Prints invariants list
- Optionally outputs JSON with `--format json`

## Testing

### Unit tests (`tests/test_analyze.py`)
- Test each of the 10 assumption patterns
- Test each of the 3 invariant patterns
- Test empty source, syntax error, no assumptions
- Test `analyze_source` vs `analyze_file`
- Test `to_markdown` and `to_dict` output

### Dogfood tests (`tests/dogfood/test_analyze.py`)
- L0: smoke — `analyze_source` callable, returns `AnalysisResult`
- L1: contract — `Assumption` has required fields, types correct
- L2: boundary — empty source, single function, nested classes
- L4: adversarial — syntax error raises, non-Python file, deeply nested code
- L9: negative space — no false positives on safe code, no crash on large input

## Files to Create/Modify

| File | Action |
|------|--------|
| `src/lmtrust/analyze.py` | CREATE — ~250 lines |
| `src/lmtrust/__init__.py` | MODIFY — add exports |
| `src/lmtrust/cli.py` | MODIFY — add `analyze` command |
| `tests/test_analyze.py` | CREATE — unit tests |
| `tests/dogfood/test_analyze.py` | CREATE — blind-spot tests |
| `README.md` | MODIFY — document analyze command |