# LMTrust Report for `map`

## Summary

- Source file: `src/lmtrust/map.py`
- Functions found: 0
- Layers selected: 
- Output: ``

- Coverage: 5/110 (4.5%) — 50 marker, 0 inferred

## Coverage Matrix

|     | D1 | D2 | D3 | D4 | D5 | D6 | D7 | D8 | D9 | D10 |
|-----|---|---|---|---|---|---|---|---|---|---|
| L0  | — | — | — | — | — | — | 4 | — | — | — |
| L1  | — | — | — | — | — | — | 12 | — | — | — |
| L2  | 8 | — | — | — | — | — | — | — | — | — |
| L3  | — | — | — | — | — | — | — | — | — | — |
| L4  | 12 | — | — | — | — | — | — | — | — | — |
| L4b | — | — | — | — | — | — | — | — | — | — |
| L5  | — | — | — | — | — | — | — | — | — | — |
| L6  | — | — | — | — | — | — | — | — | — | — |
| L7  | — | — | — | — | — | — | — | — | — | — |
| L8  | — | — | — | — | — | — | — | — | — | — |
| L9  | — | — | 14 | — | — | — | — | — | — | — |

**Coverage:** 5/110 (4.5%) — 50 marker, 0 inferred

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
- L4 x D3: no test
- L4 x D4: no test
- L4 x D5: no test
- L4 x D6: no test
- L4 x D7: no test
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
- L9 x D10: no test
- L9 x D2: no test
- L9 x D4: no test
- L9 x D5: no test
- L9 x D6: no test
- L9 x D7: no test
- L9 x D8: no test
- L9 x D9: no test

## Test items

| Test | Layer | Direction | Source | Line |
|------|-------|-----------|--------|------|
| TestSmoke::test_map_assumptions_callable | L0 | D7 | marker | 103 |
| TestSmoke::test_map_assumptions_with_coverage | L0 | D7 | marker | 110 |
| TestSmoke::test_blind_spot_dataclass_fields | L0 | D7 | marker | 118 |
| TestSmoke::test_blind_spot_report_defaults | L0 | D7 | marker | 129 |
| TestContract::test_blind_spot_layer_property | L1 | D7 | marker | 145 |
| TestContract::test_blind_spot_direction_property | L1 | D7 | marker | 155 |
| TestContract::test_blind_spot_severity_property | L1 | D7 | marker | 165 |
| TestContract::test_blind_spot_cell_property | L1 | D7 | marker | 175 |
| TestContract::test_uncovered_excludes_covered | L1 | D7 | marker | 186 |
| TestContract::test_covered_excludes_uncovered | L1 | D7 | marker | 200 |
| TestContract::test_by_severity_groups_uncovered | L1 | D7 | marker | 214 |
| TestContract::test_by_cell_groups_uncovered | L1 | D7 | marker | 231 |
| TestContract::test_summary_format | L1 | D7 | marker | 249 |
| TestContract::test_suggested_test_equals_violation | L1 | D7 | marker | 261 |
| TestContract::test_invariants_copied_from_analysis | L1 | D7 | marker | 270 |
| TestContract::test_none_coverage_means_all_uncovered | L1 | D7 | marker | 279 |
| TestEdgeCases::test_empty_analysis | L2 | D1 | marker | 300 |
| TestEdgeCases::test_empty_analysis_with_coverage | L2 | D1 | marker | 309 |
| TestEdgeCases::test_single_assumption_uncovered | L2 | D1 | marker | 318 |
| TestEdgeCases::test_single_assumption_covered | L2 | D1 | marker | 329 |
| TestEdgeCases::test_all_covered | L2 | D1 | marker | 340 |
| TestEdgeCases::test_all_uncovered | L2 | D1 | marker | 359 |
| TestEdgeCases::test_empty_coverage_matrix | L2 | D1 | marker | 373 |
| TestEdgeCases::test_high_severity_uncovered_only_high | L2 | D1 | marker | 384 |
| TestAdversarial::test_invalid_layer_value_in_assumption | L4 | D1 | marker | 408 |
| TestAdversarial::test_invalid_direction_value_in_assumption | L4 | D1 | marker | 422 |
| TestAdversarial::test_assumption_empty_description | L4 | D1 | marker | 436 |
| TestAdversarial::test_assumption_empty_violation | L4 | D1 | marker | 450 |
| TestAdversarial::test_assumption_empty_function | L4 | D1 | marker | 461 |
| TestAdversarial::test_unknown_severity_not_in_high_medium_low | L4 | D1 | marker | 475 |
| TestAdversarial::test_assumption_line_zero | L4 | D1 | marker | 494 |
| TestAdversarial::test_assumption_line_negative | L4 | D1 | marker | 506 |
| TestAdversarial::test_duplicate_cells_same_layer_direction | L4 | D1 | marker | 520 |
| TestAdversarial::test_mixed_valid_and_invalid_layer | L4 | D1 | marker | 540 |
| TestAdversarial::test_mixed_valid_and_invalid_severity | L4 | D1 | marker | 557 |
| TestAdversarial::test_coverage_with_invalid_layer_does_not_match | L4 | D1 | marker | 572 |
| TestNegativeSpace::test_to_markdown_no_crash_on_empty | L9 | D3 | marker | 598 |
| TestNegativeSpace::test_to_dict_no_crash_on_empty | L9 | D3 | marker | 606 |
| TestNegativeSpace::test_to_dict_no_none_strings | L9 | D3 | marker | 615 |
| TestNegativeSpace::test_map_assumptions_does_not_mutate_input | L9 | D3 | marker | 635 |
| TestNegativeSpace::test_map_assumptions_does_not_mutate_invariants | L9 | D3 | marker | 648 |
| TestNegativeSpace::test_report_invariants_are_copy_not_same_object | L9 | D3 | marker | 657 |
| TestNegativeSpace::test_to_dict_is_json_serializable | L9 | D3 | marker | 666 |
| TestNegativeSpace::test_to_markdown_includes_invariants_section | L9 | D3 | marker | 679 |
| TestNegativeSpace::test_to_markdown_includes_covered_section | L9 | D3 | marker | 691 |
| TestNegativeSpace::test_uncovered_count_never_negative | L9 | D3 | marker | 704 |
| TestNegativeSpace::test_covered_count_never_negative | L9 | D3 | marker | 710 |
| TestNegativeSpace::test_uncovered_and_covered_disjoint | L9 | D3 | marker | 716 |
| TestNegativeSpace::test_by_severity_does_not_include_covered | L9 | D3 | marker | 731 |
| TestNegativeSpace::test_by_cell_does_not_include_covered | L9 | D3 | marker | 747 |
