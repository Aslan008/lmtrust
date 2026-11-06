# LMTrust Report for `coverage`

## Summary

- Source file: `src/lmtrust/coverage.py`
- Functions found: 0
- Layers selected: 
- Output: ``

- Coverage: 10/110 (9.1%) — 36 marker, 0 inferred

## Coverage Matrix

|     | D1 | D2 | D3 | D4 | D5 | D6 | D7 | D8 | D9 | D10 |
|-----|---|---|---|---|---|---|---|---|---|---|
| L0  | — | — | — | — | — | — | 3 | — | — | — |
| L1  | — | — | — | — | — | — | 3 | — | — | — |
| L2  | 6 | — | — | — | — | — | — | — | — | — |
| L3  | — | — | — | — | — | — | — | — | — | — |
| L4  | 2 | — | 3 | — | 1 | — | 9 | — | — | — |
| L4b | — | — | — | — | — | — | — | — | — | — |
| L5  | — | — | — | — | — | — | — | — | — | — |
| L6  | — | — | — | — | — | — | — | — | — | — |
| L7  | — | — | — | — | — | — | — | — | — | — |
| L8  | — | — | — | — | — | — | — | — | — | — |
| L9  | — | — | 4 | — | — | — | 3 | — | — | 2 |

**Coverage:** 10/110 (9.1%) — 36 marker, 0 inferred

## Uncovered blind spots

- L0 x D1: no test
- L0 x D10: no test
- L0 x D2: no test
- L0 x D3: no test
- L0 x D4: no test
- L0 x D5: no test
- L0 x D6: no test
- L0 x D8: no test
- L0 x D9: no test
- L1 x D1: no test
- L1 x D10: no test
- L1 x D2: no test
- L1 x D3: no test
- L1 x D4: no test
- L1 x D5: no test
- L1 x D6: no test
- L1 x D8: no test
- L1 x D9: no test
- L2 x D10: no test
- L2 x D2: no test
- L2 x D3: no test
- L2 x D4: no test
- L2 x D5: no test
- L2 x D6: no test
- L2 x D7: no test
- L2 x D8: no test
- L2 x D9: no test
- L3 x D1: no test
- L3 x D10: no test
- L3 x D2: no test
- L3 x D3: no test
- L3 x D4: no test
- L3 x D5: no test
- L3 x D6: no test
- L3 x D7: no test
- L3 x D8: no test
- L3 x D9: no test
- L4 x D10: no test
- L4 x D2: no test
- L4 x D4: no test
- L4 x D6: no test
- L4 x D8: no test
- L4 x D9: no test
- L4b x D1: no test
- L4b x D10: no test
- L4b x D2: no test
- L4b x D3: no test
- L4b x D4: no test
- L4b x D5: no test
- L4b x D6: no test
- L4b x D7: no test
- L4b x D8: no test
- L4b x D9: no test
- L5 x D1: no test
- L5 x D10: no test
- L5 x D2: no test
- L5 x D3: no test
- L5 x D4: no test
- L5 x D5: no test
- L5 x D6: no test
- L5 x D7: no test
- L5 x D8: no test
- L5 x D9: no test
- L6 x D1: no test
- L6 x D10: no test
- L6 x D2: no test
- L6 x D3: no test
- L6 x D4: no test
- L6 x D5: no test
- L6 x D6: no test
- L6 x D7: no test
- L6 x D8: no test
- L6 x D9: no test
- L7 x D1: no test
- L7 x D10: no test
- L7 x D2: no test
- L7 x D3: no test
- L7 x D4: no test
- L7 x D5: no test
- L7 x D6: no test
- L7 x D7: no test
- L7 x D8: no test
- L7 x D9: no test
- L8 x D1: no test
- L8 x D10: no test
- L8 x D2: no test
- L8 x D3: no test
- L8 x D4: no test
- L8 x D5: no test
- L8 x D6: no test
- L8 x D7: no test
- L8 x D8: no test
- L8 x D9: no test
- L9 x D1: no test
- L9 x D2: no test
- L9 x D4: no test
- L9 x D5: no test
- L9 x D6: no test
- L9 x D8: no test
- L9 x D9: no test

## Test items

| Test | Layer | Direction | Source | Line |
|------|-------|-----------|--------|------|
| TestSmoke::test_analyze_coverage_callable | L0 | D7 | marker | 38 |
| TestSmoke::test_analyze_coverage_string_callable | L0 | D7 | marker | 44 |
| TestSmoke::test_extract_marker_callable | L0 | D7 | marker | 50 |
| TestContract::test_covered_cells_returns_set | L1 | D7 | marker | 66 |
| TestContract::test_total_cells_is_110 | L1 | D7 | marker | 76 |
| TestContract::test_marker_count_excludes_inferred | L1 | D7 | marker | 82 |
| TestEdgeCases::test_empty_matrix | L2 | D1 | marker | 104 |
| TestEdgeCases::test_single_item | L2 | D1 | marker | 112 |
| TestEdgeCases::test_all_cells_covered | L2 | D1 | marker | 121 |
| TestEdgeCases::test_duplicate_items_same_cell | L2 | D1 | marker | 136 |
| TestEdgeCases::test_empty_source_string | L2 | D1 | marker | 149 |
| TestEdgeCases::test_only_imports_no_tests | L2 | D1 | marker | 155 |
| TestAdversarial::test_infer_direction_multiple_keywords | L4 | D1 | marker | 224 |
| TestAdversarial::test_infer_direction_empty_string | L4 | D1 | marker | 234 |
| TestAdversarial::test_parse_invalid_python | L4 | D3 | marker | 261 |
| TestAdversarial::test_parse_standalone_test_function_no_marker | L4 | D3 | marker | 269 |
| TestAdversarial::test_parse_standalone_test_function_with_marker | L4 | D3 | marker | 280 |
| TestNegativeSpace::test_analyze_coverage_non_utf8_file_raises_valueerror | L4 | D5 | marker | 506 |
| TestAdversarial::test_marker_with_variable_layer | L4 | D7 | marker | 172 |
| TestAdversarial::test_marker_with_non_string_layer | L4 | D7 | marker | 189 |
| TestAdversarial::test_multiple_lmtrust_markers | L4 | D7 | marker | 205 |
| TestAdversarial::test_infer_layer_partial_match | L4 | D7 | marker | 244 |
| TestAdversarial::test_infer_layer_lowercase | L4 | D7 | marker | 252 |
| TestAdversarial::test_parse_setup_teardown_not_collected | L4 | D7 | marker | 298 |
| TestAdversarial::test_parse_nested_class | L4 | D7 | marker | 316 |
| TestAdversarial::test_invalid_layer_value_rejected_by_marker | L4 | D7 | marker | 333 |
| TestAdversarial::test_invalid_direction_value_rejected_by_marker | L4 | D7 | marker | 347 |
| TestNegativeSpace::test_coverage_pct_never_exceeds_100 | L9 | D10 | marker | 422 |
| TestNegativeSpace::test_uncovered_never_contains_covered | L9 | D10 | marker | 432 |
| TestNegativeSpace::test_no_duplicate_cells_in_covered | L9 | D3 | marker | 370 |
| TestNegativeSpace::test_no_non_test_methods_collected | L9 | D3 | marker | 385 |
| TestNegativeSpace::test_to_markdown_no_crash_on_empty | L9 | D3 | marker | 404 |
| TestNegativeSpace::test_to_dict_no_crash_on_empty | L9 | D3 | marker | 412 |
| TestNegativeSpace::test_class_level_marker_inherited_by_methods | L9 | D7 | marker | 442 |
| TestNegativeSpace::test_method_level_marker_overrides_class_level | L9 | D7 | marker | 463 |
| TestNegativeSpace::test_no_class_marker_no_method_marker_uses_inference | L9 | D7 | marker | 490 |
