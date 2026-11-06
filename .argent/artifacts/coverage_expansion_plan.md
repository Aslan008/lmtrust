# Plan: Expand Coverage + Caching + CI

## Part 1: Coverage Expansion (44→57 cells, 40%→52%)

### New file: `tests/dogfood/test_resource_security_perf.py`

**D5 (Resource) — 5 new cells:**
- L0×D5: Smoke — file handles closed after analyze_coverage error
- L1×D5: Contract — CoverageMatrix doesn't hold extra references after to_dict/to_markdown
- L2×D5: Boundary — 10k items doesn't cause memory blowup
- L4b×D5: Fallback — resource cleanup on error path (scaffold_tests fails mid-way)
- L9×D5: Negative space — what resource cleanup is NOT tested

**D8 (Security) — 3 new cells:**
- L0×D8: Smoke — path traversal in scaffold source path rejected
- L1×D8: Contract — generated code doesn't contain os.system/eval/exec
- L2×D8: Boundary — malicious input to parse_mutmut_results doesn't cause issues

**D9 (Performance) — 3 new cells:**
- L0×D9: Smoke — coverage analysis on large file completes < 1s
- L1×D9: Contract — covered_cells() is O(n), not O(n²)
- L2×D9: Boundary — 10k test items, covered_cells() still fast

**Extra cells (buffer):**
- L6×D1: Cross-system — coverage + map integration math
- L7×D1: Compositional — analyze + map pipeline math
- L9×D8: Negative space — security gaps not covered

**Total: 12 new cells → 56/110 (50.9%)**

## Part 2: LLM Call Caching

- `CacheProvider` wrapper class in `analyze.py` (or new `cache.py`)
- Caches by SHA256(system_prompt + user_prompt)
- Cache dir: `.lmtrust_cache/` (gitignored)
- CLI `--cache/--no-cache` flag (default: on)
- Cache invalidation: manual `--clear-cache` flag

## Part 3: CI Workflow

- `.github/workflows/ci.yml`
- Runs on push/PR to main
- Steps: checkout, setup Python 3.12, install deps, run pytest
- Upload coverage report artifact