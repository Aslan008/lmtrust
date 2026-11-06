# LMTrust Report for `lmtrust framework (dogfood)`

## Summary

- Coverage: 44/110 (40.0%) — 366 marker, 0 inferred

## Coverage Matrix

|     | D1 | D2 | D3 | D4 | D5 | D6 | D7 | D8 | D9 | D10 |
|-----|---|---|---|---|---|---|---|---|---|---|
| L0  | 8 | 5 | 4 | 4 | — | — | 15 | — | — | 3 |
| L1  | 2 | — | 4 | — | — | — | 38 | — | — | 3 |
| L2  | 39 | — | 2 | — | — | — | 5 | — | — | 4 |
| L3  | 6 | — | 10 | — | — | — | 3 | — | — | 11 |
| L4  | 38 | 2 | 5 | 10 | 4 | — | 10 | 1 | — | 4 |
| L4b | 3 | — | 4 | 14 | — | — | 4 | — | — | — |
| L5  | 3 | 1 | 5 | — | — | — | 1 | — | — | 3 |
| L6  | — | — | 5 | — | — | — | 9 | — | — | — |
| L7  | — | — | — | 5 | — | — | — | — | — | — |
| L8  | — | — | — | — | — | 7 | — | — | — | — |
| L9  | 4 | — | 41 | 6 | — | — | 3 | — | — | 8 |

**Coverage:** 44/110 (40.0%) — 366 marker, 0 inferred

## Uncovered blind spots

- L0 x D5: no test
- L0 x D6: no test
- L0 x D8: no test
- L0 x D9: no test
- L1 x D2: no test
- L1 x D4: no test
- L1 x D5: no test
- L1 x D6: no test
- L1 x D8: no test
- L1 x D9: no test
- L2 x D2: no test
- L2 x D4: no test
- L2 x D5: no test
- L2 x D6: no test
- L2 x D8: no test
- L2 x D9: no test
- L3 x D2: no test
- L3 x D4: no test
- L3 x D5: no test
- L3 x D6: no test
- L3 x D8: no test
- L3 x D9: no test
- L4 x D6: no test
- L4 x D9: no test
- L4b x D10: no test
- L4b x D2: no test
- L4b x D5: no test
- L4b x D6: no test
- L4b x D8: no test
- L4b x D9: no test
- L5 x D4: no test
- L5 x D5: no test
- L5 x D6: no test
- L5 x D8: no test
- L5 x D9: no test
- L6 x D1: no test
- L6 x D10: no test
- L6 x D2: no test
- L6 x D4: no test
- L6 x D5: no test
- L6 x D6: no test
- L6 x D8: no test
- L6 x D9: no test
- L7 x D1: no test
- L7 x D10: no test
- L7 x D2: no test
- L7 x D3: no test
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
- L8 x D7: no test
- L8 x D8: no test
- L8 x D9: no test
- L9 x D2: no test
- L9 x D5: no test
- L9 x D6: no test
- L9 x D8: no test
- L9 x D9: no test

## Test items

| Test | Layer | Direction | Source | Line |
|------|-------|-----------|--------|------|
| TestSmoke::test_analyze_source_callable | L0 | D1 | marker | 34 |
| TestSmoke::test_parse_response_callable | L0 | D1 | marker | 40 |
| test_extract_functions_is_callable | L0 | D1 | marker | 40 |
| TestSmoke::test_strip_fences_callable | L0 | D1 | marker | 46 |
| test_scaffold_tests_is_callable | L0 | D1 | marker | 47 |
| TestSmoke::test_generate_report_callable_with_just_module_name | L0 | D1 | marker | 69 |
| TestSmoke::test_write_report_writes_file_to_disk | L0 | D1 | marker | 77 |
| TestSmoke::test_generate_report_json_format_returns_string | L0 | D1 | marker | 88 |
| TestSmokeInvariant::test_total_cells_always_110 | L0 | D10 | marker | 276 |
| TestSmokeInvariant::test_layers_has_exactly_11_entries | L0 | D10 | marker | 282 |
| TestSmokeInvariant::test_directions_has_exactly_10_entries | L0 | D10 | marker | 287 |
| TestSmokeState::test_coverage_matrix_empty_items_zero_pct | L0 | D2 | marker | 155 |
| TestSmokeState::test_coverage_matrix_one_item_correct_pct | L0 | D2 | marker | 161 |
| TestSmokeState::test_coverage_matrix_all_cells_covered_100 | L0 | D2 | marker | 169 |
| TestSmokeState::test_blind_spot_report_no_blind_spots | L0 | D2 | marker | 175 |
| TestSmokeState::test_blind_spot_report_all_uncovered | L0 | D2 | marker | 181 |
| TestSmokeDataIntegrity::test_coverage_matrix_to_dict_keys | L0 | D3 | marker | 196 |
| TestSmokeDataIntegrity::test_blind_spot_report_to_dict_keys | L0 | D3 | marker | 204 |
| TestSmokeDataIntegrity::test_generated_tests_to_dict_keys | L0 | D3 | marker | 215 |
| TestSmokeDataIntegrity::test_analysis_result_to_dict_keys | L0 | D3 | marker | 223 |
| TestSmokeErrorHandling::test_analyze_error_is_exception_subclass | L0 | D4 | marker | 240 |
| TestSmokeErrorHandling::test_generate_error_is_exception_subclass | L0 | D4 | marker | 247 |
| TestSmokeErrorHandling::test_analyze_error_has_message | L0 | D4 | marker | 254 |
| TestSmokeErrorHandling::test_generate_error_has_message | L0 | D4 | marker | 260 |
| TestSmoke::test_parse_mutmut_results_is_callable | L0 | D7 | marker | 28 |
| TestSmoke::test_verify_result_constructible_with_defaults | L0 | D7 | marker | 34 |
| TestSmoke::test_analyze_coverage_callable | L0 | D7 | marker | 38 |
| TestSmoke::test_verify_result_constructible_with_all_fields | L0 | D7 | marker | 43 |
| TestSmoke::test_analyze_coverage_string_callable | L0 | D7 | marker | 44 |
| TestSmoke::test_extract_marker_callable | L0 | D7 | marker | 50 |
| TestSmoke::test_format_result_is_callable | L0 | D7 | marker | 61 |
| TestSmoke::test_map_assumptions_callable | L0 | D7 | marker | 103 |
| TestSmoke::test_generated_tests_creation | L0 | D7 | marker | 105 |
| TestSmoke::test_map_assumptions_with_coverage | L0 | D7 | marker | 110 |
| TestSmoke::test_generated_tests_valid_code | L0 | D7 | marker | 114 |
| TestSmoke::test_blind_spot_dataclass_fields | L0 | D7 | marker | 118 |
| TestSmoke::test_generated_tests_invalid_code | L0 | D7 | marker | 120 |
| TestSmoke::test_generate_tests_callable | L0 | D7 | marker | 127 |
| TestSmoke::test_blind_spot_report_defaults | L0 | D7 | marker | 129 |
| TestContract::test_kill_score_equals_killed_div_total | L1 | D1 | marker | 75 |
| TestContract::test_kill_score_with_timeout_and_skipped_in_total | L1 | D1 | marker | 81 |
| TestContractInvariant::test_coverage_matrix_to_dict_round_trip_preserves_counts | L1 | D10 | marker | 344 |
| TestContractInvariant::test_blind_spot_report_to_dict_round_trip_preserves_uncovered_count | L1 | D10 | marker | 354 |
| TestContractInvariant::test_items_for_returns_item_at_valid_cell | L1 | D10 | marker | 363 |
| TestContractDataIntegrity::test_map_assumptions_every_assumption_in_covered_or_uncovered | L1 | D3 | marker | 301 |
| TestContractDataIntegrity::test_map_assumptions_no_duplicate_in_uncovered | L1 | D3 | marker | 313 |
| TestContractDataIntegrity::test_generate_report_contains_module_name | L1 | D3 | marker | 321 |
| TestContractDataIntegrity::test_coverage_matrix_items_length_matches_constructor | L1 | D3 | marker | 327 |
| TestContract::test_assumption_has_all_required_fields | L1 | D7 | marker | 58 |
| test_extract_functions_returns_functioninfo_with_required_fields | L1 | D7 | marker | 58 |
| TestContract::test_covered_cells_returns_set | L1 | D7 | marker | 66 |
| TestContract::test_invariant_has_all_required_fields | L1 | D7 | marker | 70 |
| test_extract_functions_method_has_is_method_true_and_class_name | L1 | D7 | marker | 71 |
| TestContract::test_total_cells_is_110 | L1 | D7 | marker | 76 |
| TestContract::test_analysis_result_summary_format | L1 | D7 | marker | 79 |
| TestContract::test_marker_count_excludes_inferred | L1 | D7 | marker | 82 |
| TestContract::test_to_dict_returns_dict | L1 | D7 | marker | 86 |
| TestContract::test_rating_threshold_excellent_at_0_8 | L1 | D7 | marker | 88 |
| TestContract::test_to_markdown_returns_str | L1 | D7 | marker | 90 |
| test_scaffold_tests_result_has_layers_and_output_file | L1 | D7 | marker | 92 |
| TestContract::test_rating_threshold_acceptable_at_0_5 | L1 | D7 | marker | 95 |
| TestContract::test_rating_threshold_weak_below_0_5 | L1 | D7 | marker | 102 |
| TestContract::test_markdown_contains_lmtrust_header | L1 | D7 | marker | 103 |
| TestContract::test_json_has_module_key | L1 | D7 | marker | 109 |
| TestContract::test_to_dict_has_all_required_keys | L1 | D7 | marker | 109 |
| TestContract::test_markdown_contains_summary_section | L1 | D7 | marker | 117 |
| TestContract::test_markdown_header_contains_module_name_in_backticks | L1 | D7 | marker | 123 |
| TestContract::test_rating_label_matches_rating | L1 | D7 | marker | 131 |
| TestContract::test_generated_tests_fields | L1 | D7 | marker | 144 |
| TestContract::test_blind_spot_layer_property | L1 | D7 | marker | 145 |
| TestContract::test_blind_spot_direction_property | L1 | D7 | marker | 155 |
| TestContract::test_summary_format | L1 | D7 | marker | 158 |
| TestContract::test_to_dict_keys | L1 | D7 | marker | 165 |
| TestContract::test_blind_spot_severity_property | L1 | D7 | marker | 165 |
| TestContract::test_blind_spot_cell_property | L1 | D7 | marker | 175 |
| TestContract::test_build_generation_prompt_contains_source | L1 | D7 | marker | 185 |
| TestContract::test_uncovered_excludes_covered | L1 | D7 | marker | 186 |
| TestContract::test_build_generation_prompt_counts_spots | L1 | D7 | marker | 195 |
| TestContract::test_covered_excludes_uncovered | L1 | D7 | marker | 200 |
| TestContract::test_generate_tests_returns_correct_counts | L1 | D7 | marker | 202 |
| TestContract::test_by_severity_groups_uncovered | L1 | D7 | marker | 214 |
| TestContract::test_by_cell_groups_uncovered | L1 | D7 | marker | 231 |
| TestContract::test_summary_format | L1 | D7 | marker | 249 |
| TestContract::test_suggested_test_equals_violation | L1 | D7 | marker | 261 |
| TestContract::test_invariants_copied_from_analysis | L1 | D7 | marker | 270 |
| TestContract::test_none_coverage_means_all_uncovered | L1 | D7 | marker | 279 |
| TestBoundary::test_empty_source | L2 | D1 | marker | 102 |
| TestEdgeCases::test_empty_matrix | L2 | D1 | marker | 104 |
| test_extract_functions_empty_source_returns_empty_list | L2 | D1 | marker | 105 |
| TestBoundary::test_single_line_source | L2 | D1 | marker | 108 |
| test_extract_functions_single_function | L2 | D1 | marker | 111 |
| TestEdgeCases::test_single_item | L2 | D1 | marker | 112 |
| TestBoundary::test_large_source | L2 | D1 | marker | 113 |
| test_extract_functions_function_with_no_params | L2 | D1 | marker | 119 |
| TestBoundary::test_unicode_in_source | L2 | D1 | marker | 120 |
| TestEdgeCases::test_all_cells_covered | L2 | D1 | marker | 121 |
| test_extract_functions_function_with_many_params | L2 | D1 | marker | 126 |
| TestBoundary::test_empty_json_response | L2 | D1 | marker | 127 |
| TestBoundary::test_response_with_only_whitespace | L2 | D1 | marker | 133 |
| test_extract_functions_class_with_many_methods | L2 | D1 | marker | 134 |
| TestEdgeCases::test_duplicate_items_same_cell | L2 | D1 | marker | 136 |
| TestEdgeCases::test_empty_report_no_data | L2 | D1 | marker | 136 |
| TestEdgeCases::test_zero_mutations_kill_score_is_zero | L2 | D1 | marker | 145 |
| TestEdgeCases::test_report_with_only_coverage | L2 | D1 | marker | 148 |
| TestEdgeCases::test_empty_source_string | L2 | D1 | marker | 149 |
| TestEdgeCases::test_all_killed_kill_score_is_one | L2 | D1 | marker | 152 |
| TestEdgeCases::test_only_imports_no_tests | L2 | D1 | marker | 155 |
| TestEdgeCases::test_all_survived_kill_score_is_zero | L2 | D1 | marker | 159 |
| TestEdgeCases::test_report_with_only_verify | L2 | D1 | marker | 160 |
| TestEdgeCases::test_report_with_only_scaffold_info | L2 | D1 | marker | 170 |
| TestEdgeCases::test_json_empty_report_has_only_module | L2 | D1 | marker | 181 |
| TestEdgeCases::test_empty_blind_spots_list | L2 | D1 | marker | 222 |
| TestEdgeCases::test_all_covered_blind_spots | L2 | D1 | marker | 230 |
| TestEdgeCases::test_single_blind_spot | L2 | D1 | marker | 239 |
| TestEdgeCases::test_zero_test_count_when_no_tests_in_code | L2 | D1 | marker | 247 |
| TestEdgeCases::test_mixed_covered_and_uncovered | L2 | D1 | marker | 256 |
| TestEdgeCases::test_empty_source_code | L2 | D1 | marker | 267 |
| TestEdgeCases::test_empty_analysis | L2 | D1 | marker | 300 |
| TestEdgeCases::test_empty_analysis_with_coverage | L2 | D1 | marker | 309 |
| TestEdgeCases::test_single_assumption_uncovered | L2 | D1 | marker | 318 |
| TestEdgeCases::test_single_assumption_covered | L2 | D1 | marker | 329 |
| TestEdgeCases::test_all_covered | L2 | D1 | marker | 340 |
| TestEdgeCases::test_all_uncovered | L2 | D1 | marker | 359 |
| TestEdgeCases::test_empty_coverage_matrix | L2 | D1 | marker | 373 |
| TestEdgeCases::test_high_severity_uncovered_only_high | L2 | D1 | marker | 384 |
| TestBoundaryInvariant::test_coverage_pct_minimum_zero | L2 | D10 | marker | 439 |
| TestBoundaryInvariant::test_coverage_pct_maximum_100 | L2 | D10 | marker | 445 |
| TestBoundaryInvariant::test_kill_score_minimum_zero | L2 | D10 | marker | 451 |
| TestBoundaryInvariant::test_kill_score_maximum_one | L2 | D10 | marker | 457 |
| TestEdgeCases::test_parse_empty_output_string | L2 | D3 | marker | 166 |
| TestEdgeCases::test_parse_whitespace_only_output | L2 | D3 | marker | 178 |
| TestBoundaryAPI::test_analyze_coverage_empty_file_path_raises | L2 | D7 | marker | 387 |
| TestBoundaryAPI::test_coverage_matrix_empty_list_zero_pct | L2 | D7 | marker | 393 |
| TestBoundaryAPI::test_coverage_matrix_none_layer_unaffected | L2 | D7 | marker | 399 |
| TestBoundaryAPI::test_map_assumptions_zero_assumptions_zero_uncovered | L2 | D7 | marker | 416 |
| TestBoundaryAPI::test_generate_report_empty_module_name | L2 | D7 | marker | 423 |
| TestPropertyNumeric::test_coverage_pct_never_negative | L3 | D1 | marker | 257 |
| TestPropertyNumeric::test_coverage_pct_never_above_100 | L3 | D1 | marker | 264 |
| TestPropertyNumeric::test_kill_score_never_negative | L3 | D1 | marker | 270 |
| TestPropertyNumeric::test_kill_score_never_above_one | L3 | D1 | marker | 276 |
| TestPropertyNumeric::test_blind_spot_counts_never_negative | L3 | D1 | marker | 282 |
| TestPropertyNumeric::test_blind_spot_counts_never_negative_with_coverage | L3 | D1 | marker | 290 |
| TestProperty::test_coverage_pct_always_in_range | L3 | D10 | marker | 128 |
| TestProperty::test_total_cells_always_110 | L3 | D10 | marker | 136 |
| TestProperty::test_covered_cells_subset_of_all_pairs | L3 | D10 | marker | 143 |
| TestProperty::test_kill_score_always_in_unit_interval | L3 | D10 | marker | 151 |
| TestProperty::test_rating_always_valid_label | L3 | D10 | marker | 165 |
| TestProperty::test_blind_spot_conservation_uncovered_plus_covered | L3 | D10 | marker | 178 |
| TestProperty::test_blind_spot_conservation_counts | L3 | D10 | marker | 185 |
| TestProperty::test_blind_spot_conservation_with_coverage | L3 | D10 | marker | 192 |
| TestProperty::test_generated_tests_test_count_non_negative | L3 | D10 | marker | 218 |
| TestProperty::test_generated_tests_blind_spots_covered_non_negative | L3 | D10 | marker | 228 |
| TestProperty::test_generated_tests_markers_always_list | L3 | D10 | marker | 237 |
| TestPropertyDataIntegrity::test_coverage_matrix_to_dict_json_serializable | L3 | D3 | marker | 312 |
| TestPropertyDataIntegrity::test_blind_spot_report_to_dict_json_serializable | L3 | D3 | marker | 320 |
| TestPropertyDataIntegrity::test_generated_tests_to_dict_json_serializable | L3 | D3 | marker | 327 |
| TestPropertyDataIntegrity::test_analysis_result_to_dict_json_serializable | L3 | D3 | marker | 338 |
| TestPropertyDataIntegrity::test_verify_result_to_dict_json_serializable | L3 | D3 | marker | 347 |
| TestPropertyDataIntegrity::test_coverage_matrix_to_dict_round_trip_keys | L3 | D3 | marker | 354 |
| TestPropertyDataIntegrity::test_blind_spot_report_to_dict_round_trip_keys | L3 | D3 | marker | 363 |
| TestPropertyDataIntegrity::test_generated_tests_to_dict_round_trip_keys | L3 | D3 | marker | 372 |
| TestPropertyDataIntegrity::test_analysis_result_to_dict_round_trip_keys | L3 | D3 | marker | 381 |
| TestPropertyDataIntegrity::test_verify_result_to_dict_round_trip_keys | L3 | D3 | marker | 390 |
| TestPropertyAPI::test_valid_cell_pair_reports_covered | L3 | D7 | marker | 472 |
| TestPropertyAPI::test_items_for_returns_only_matching_cell | L3 | D7 | marker | 488 |
| TestPropertyAPI::test_covered_cells_returns_set | L3 | D7 | marker | 504 |
| TestAdversarial::test_extra_whitespace_around_numbers_still_parsed | L4 | D1 | marker | 193 |
| TestAdversarial::test_coverage_with_invalid_layer_l99 | L4 | D1 | marker | 195 |
| test_extract_functions_lambda_not_collected | L4 | D1 | marker | 201 |
| TestAdversarial::test_negative_numbers_in_output_silently_dropped | L4 | D1 | marker | 201 |
| TestAdversarial::test_verify_result_kill_score_above_one | L4 | D1 | marker | 204 |
| TestAdversarial::test_verify_result_negative_survived | L4 | D1 | marker | 215 |
| TestAdversarial::test_json_with_invalid_layer_produces_valid_json | L4 | D1 | marker | 223 |
| TestAdversarial::test_infer_direction_multiple_keywords | L4 | D1 | marker | 224 |
| TestAdversarial::test_infer_direction_empty_string | L4 | D1 | marker | 234 |
| TestAdversarial::test_multiple_killed_lines_last_wins | L4 | D1 | marker | 250 |
| TestAdversarial::test_parse_invalid_python_raises_generate_error | L4 | D1 | marker | 286 |
| TestAdversarial::test_parse_empty_string_raises_generate_error | L4 | D1 | marker | 294 |
| TestAdversarial::test_parse_only_markdown_fences_no_code_raises_generate_error | L4 | D1 | marker | 303 |
| TestAdversarial::test_parse_code_with_no_test_functions | L4 | D1 | marker | 313 |
| TestAdversarial::test_parse_code_with_no_markers | L4 | D1 | marker | 324 |
| TestAdversarial::test_generate_tests_invalid_python_raises | L4 | D1 | marker | 333 |
| TestAdversarial::test_generate_tests_empty_string_raises | L4 | D1 | marker | 341 |
| TestAdversarial::test_extract_markers_malformed_missing_direction | L4 | D1 | marker | 353 |
| TestAdversarial::test_extract_markers_malformed_missing_layer | L4 | D1 | marker | 362 |
| TestAdversarial::test_extract_markers_single_quotes | L4 | D1 | marker | 371 |
| TestAdversarial::test_extract_markers_no_whitespace | L4 | D1 | marker | 380 |
| TestAdversarial::test_extract_markers_multiple | L4 | D1 | marker | 389 |
| TestAdversarial::test_count_test_functions_syntax_errors | L4 | D1 | marker | 405 |
| TestAdversarial::test_invalid_layer_value_in_assumption | L4 | D1 | marker | 408 |
| TestAdversarial::test_count_test_functions_empty_code | L4 | D1 | marker | 412 |
| TestAdversarial::test_count_test_functions_nested | L4 | D1 | marker | 417 |
| TestAdversarial::test_invalid_direction_value_in_assumption | L4 | D1 | marker | 422 |
| TestAdversarial::test_count_test_functions_excludes_non_test | L4 | D1 | marker | 429 |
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
| TestAdversarialInvariant::test_testitem_none_layer_coverage_matrix_works | L4 | D10 | marker | 566 |
| TestAdversarialInvariant::test_testitem_none_direction_coverage_matrix_works | L4 | D10 | marker | 579 |
| TestAdversarialInvariant::test_verify_result_zero_total_no_crash | L4 | D10 | marker | 592 |
| TestAdversarialInvariant::test_blind_spot_covered_no_coverage_matrix_no_crash | L4 | D10 | marker | 598 |
| test_extract_functions_nested_classes_methods_extracted | L4 | D2 | marker | 169 |
| test_detect_stateful_classes_init_without_state_returns_false | L4 | D2 | marker | 187 |
| TestAdversarial::test_survived_ids_with_non_numeric_prefix_not_extracted | L4 | D3 | marker | 231 |
| TestAdversarial::test_survived_ids_extracts_numeric_prefix_lines | L4 | D3 | marker | 242 |
| TestAdversarial::test_parse_invalid_python | L4 | D3 | marker | 261 |
| TestAdversarial::test_parse_standalone_test_function_no_marker | L4 | D3 | marker | 269 |
| TestAdversarial::test_parse_standalone_test_function_with_marker | L4 | D3 | marker | 280 |
| TestAdversarial::test_malformed_json_raises_analyze_error | L4 | D4 | marker | 147 |
| TestAdversarial::test_json_array_not_object_raises | L4 | D4 | marker | 152 |
| test_extract_functions_syntax_error_raises_syntaxerror | L4 | D4 | marker | 155 |
| TestAdversarial::test_missing_both_keys | L4 | D4 | marker | 157 |
| TestAdversarial::test_extra_fields_ignored | L4 | D4 | marker | 164 |
| TestAdversarial::test_assumption_with_wrong_types | L4 | D4 | marker | 176 |
| TestAdversarial::test_fenced_json_with_surrounding_text | L4 | D4 | marker | 191 |
| TestAdversarial::test_deeply_nested_invalid_entry | L4 | D4 | marker | 202 |
| TestAdversarial::test_malformed_output_does_not_crash | L4 | D4 | marker | 214 |
| TestAdversarial::test_null_entries_skipped | L4 | D4 | marker | 221 |
| TestAdversarialResource::test_analyze_file_nonexistent_raises_file_not_found | L4 | D5 | marker | 519 |
| TestAdversarialResource::test_analyze_file_directory_raises | L4 | D5 | marker | 525 |
| TestAdversarialResource::test_generate_file_nonexistent_source_raises | L4 | D5 | marker | 531 |
| TestAdversarialResource::test_write_report_readonly_path_raises | L4 | D5 | marker | 547 |
| test_extract_functions_function_named_test_prefix | L4 | D7 | marker | 162 |
| TestAdversarial::test_marker_with_variable_layer | L4 | D7 | marker | 172 |
| TestAdversarial::test_marker_with_non_string_layer | L4 | D7 | marker | 189 |
| TestAdversarial::test_multiple_lmtrust_markers | L4 | D7 | marker | 205 |
| TestAdversarial::test_infer_layer_partial_match | L4 | D7 | marker | 244 |
| TestAdversarial::test_infer_layer_lowercase | L4 | D7 | marker | 252 |
| TestAdversarial::test_parse_setup_teardown_not_collected | L4 | D7 | marker | 298 |
| TestAdversarial::test_parse_nested_class | L4 | D7 | marker | 316 |
| TestAdversarial::test_invalid_layer_value_rejected_by_marker | L4 | D7 | marker | 333 |
| TestAdversarial::test_invalid_direction_value_rejected_by_marker | L4 | D7 | marker | 347 |
| TestAdversarial::test_unicode_in_output_does_not_crash | L4 | D8 | marker | 223 |
| TestFallbackNumeric::test_verify_result_zero_total_kill_score_zero | L4b | D1 | marker | 615 |
| TestFallbackNumeric::test_verify_result_zero_killed_zero_total_rating_weak | L4b | D1 | marker | 622 |
| TestFallbackNumeric::test_coverage_matrix_zero_items_pct_zero_not_nan | L4b | D1 | marker | 628 |
| TestFallbackChain::test_null_assumption_entries_skipped_valid_kept | L4b | D3 | marker | 353 |
| TestFallbackChain::test_extra_unknown_fields_ignored | L4b | D3 | marker | 381 |
| TestFallbackChain::test_syntax_error_raises_no_silent_fallback | L4b | D3 | marker | 416 |
| TestFallbackChain::test_strip_fences_no_fences_returns_as_is | L4b | D3 | marker | 424 |
| TestFallback::test_no_markers_fallback_to_inferred | L4b | D4 | marker | 145 |
| TestFallback::test_no_marker_no_inferrable_name_layer_is_none | L4b | D4 | marker | 163 |
| TestFallback::test_standalone_function_no_marker_not_collected | L4b | D4 | marker | 179 |
| TestFallback::test_mutmut_not_installed_raises_filenotfounderror | L4b | D4 | marker | 193 |
| TestFallback::test_malformed_json_raises_analyze_error | L4b | D4 | marker | 204 |
| TestFallback::test_missing_assumptions_key_defaults_to_empty_list | L4b | D4 | marker | 213 |
| TestFallback::test_missing_invariants_key_defaults_to_empty_list | L4b | D4 | marker | 223 |
| TestFallback::test_assumption_missing_severity_defaults_to_medium | L4b | D4 | marker | 233 |
| TestFallback::test_assumption_missing_suggested_layer_defaults_to_l4 | L4b | D4 | marker | 258 |
| TestFallback::test_empty_blind_spots_returns_early_no_provider_call | L4b | D4 | marker | 285 |
| TestFallback::test_all_blind_spots_covered_returns_early_no_provider_call | L4b | D4 | marker | 297 |
| TestFallback::test_no_coverage_matrix_report_still_generated | L4b | D4 | marker | 312 |
| TestFallback::test_no_verify_result_report_still_generated | L4b | D4 | marker | 324 |
| TestFallback::test_no_scaffold_info_report_still_generated | L4b | D4 | marker | 334 |
| TestFallbackAPI::test_parse_response_missing_assumptions_key_defaults_empty | L4b | D7 | marker | 645 |
| TestFallbackAPI::test_parse_response_missing_invariants_key_defaults_empty | L4b | D7 | marker | 651 |
| TestFallbackAPI::test_parse_assumption_missing_type_defaults_unknown | L4b | D7 | marker | 657 |
| TestFallbackAPI::test_parse_assumption_missing_severity_defaults_medium | L4b | D7 | marker | 664 |
| TestStateNumeric::test_coverage_pct_increases_from_zero_to_nonzero | L5 | D1 | marker | 680 |
| TestStateNumeric::test_coverage_pct_unchanged_same_cell | L5 | D1 | marker | 692 |
| TestStateNumeric::test_kill_score_changes_with_killed_increasing | L5 | D1 | marker | 705 |
| TestStateInvariant::test_coverage_pct_consistent_with_counts | L5 | D10 | marker | 793 |
| TestStateInvariant::test_covered_plus_uncovered_equals_total | L5 | D10 | marker | 807 |
| TestStateInvariant::test_marker_plus_inferred_equals_total_items | L5 | D10 | marker | 821 |
| test_detect_stateful_classes_with_self_assignment_returns_true | L5 | D2 | marker | 248 |
| test_scaffold_tests_creates_output_dir_if_not_exists | L5 | D3 | marker | 212 |
| test_scaffold_tests_overwrites_existing_file | L5 | D3 | marker | 223 |
| TestStateDataIntegrity::test_to_dict_reflects_correct_count_after_adding | L5 | D3 | marker | 728 |
| TestStateDataIntegrity::test_covered_cells_grows_with_new_cells | L5 | D3 | marker | 744 |
| TestStateDataIntegrity::test_blind_spot_uncovered_shrinks_as_covered | L5 | D3 | marker | 760 |
| test_scaffold_tests_layers_source_explicit_vs_auto | L5 | D7 | marker | 238 |
| TestCrossSystem::test_analyze_to_map_assumptions_flow | L6 | D3 | marker | 153 |
| TestCrossSystem::test_map_to_generate_blind_spots_flow | L6 | D3 | marker | 170 |
| TestCrossSystem::test_coverage_to_map_covered_cells | L6 | D3 | marker | 184 |
| TestCrossSystem::test_analyze_coverage_to_map_full_pipeline | L6 | D3 | marker | 195 |
| TestCrossSystem::test_all_modules_importable | L6 | D3 | marker | 213 |
| TestCrossSystemAPI::test_map_assumptions_accepts_analysis_result | L6 | D7 | marker | 244 |
| TestCrossSystemAPI::test_map_assumptions_rejects_dict | L6 | D7 | marker | 251 |
| TestCrossSystemAPI::test_map_assumptions_rejects_list | L6 | D7 | marker | 257 |
| TestCrossSystemAPI::test_generate_tests_accepts_list_of_blind_spots | L6 | D7 | marker | 263 |
| TestCrossSystemAPI::test_generate_tests_rejects_blind_spot_report | L6 | D7 | marker | 270 |
| TestCrossSystemAPI::test_generate_tests_rejects_list_of_assumptions | L6 | D7 | marker | 277 |
| TestCrossSystemAPI::test_generate_file_accepts_analysis_result_and_coverage | L6 | D7 | marker | 284 |
| TestCrossSystemAPI::test_coverage_matrix_accepts_list_of_test_items | L6 | D7 | marker | 302 |
| TestCrossSystemAPI::test_coverage_matrix_rejects_non_test_items | L6 | D7 | marker | 312 |
| TestCompositional::test_empty_analysis_and_empty_coverage | L7 | D4 | marker | 328 |
| TestCompositional::test_invalid_layer_with_valid_coverage | L7 | D4 | marker | 338 |
| TestCompositional::test_no_markers_and_no_inferrable_class_name | L7 | D4 | marker | 353 |
| TestCompositional::test_syntax_error_and_no_coverage | L7 | D4 | marker | 365 |
| TestCompositional::test_empty_blind_spots_and_empty_source | L7 | D4 | marker | 371 |
| TestTemporal::test_coverage_matrix_covered_cells_order_independent | L8 | D6 | marker | 396 |
| TestTemporal::test_coverage_matrix_coverage_pct_order_independent | L8 | D6 | marker | 409 |
| TestTemporal::test_coverage_matrix_to_markdown_order_independent | L8 | D6 | marker | 421 |
| TestTemporal::test_map_assumptions_uncovered_covered_order_independent | L8 | D6 | marker | 433 |
| TestTemporal::test_map_assumptions_by_severity_order_independent | L8 | D6 | marker | 453 |
| TestTemporal::test_generate_tests_test_count_order_independent | L8 | D6 | marker | 475 |
| TestTemporal::test_blind_spot_report_uncovered_count_order_independent | L8 | D6 | marker | 488 |
| TestNegativeSpaceNumeric::test_coverage_pct_never_negative | L9 | D1 | marker | 845 |
| TestNegativeSpaceNumeric::test_coverage_pct_never_above_100 | L9 | D1 | marker | 852 |
| TestNegativeSpaceNumeric::test_kill_score_never_negative | L9 | D1 | marker | 859 |
| TestNegativeSpaceNumeric::test_kill_score_never_above_one_when_total_positive | L9 | D1 | marker | 866 |
| TestNegativeSpace::test_kill_score_never_exceeds_one_when_killed_equals_total | L9 | D10 | marker | 267 |
| TestNegativeSpace::test_kill_score_never_negative | L9 | D10 | marker | 273 |
| TestNegativeSpace::test_total_never_negative_with_default_construction | L9 | D10 | marker | 281 |
| test_auto_detect_layers_no_duplicate_layers | L9 | D10 | marker | 296 |
| TestNegativeSpace::test_to_dict_kill_score_rounded_to_4_decimals | L9 | D10 | marker | 303 |
| TestNegativeSpace::test_to_dict_kill_pct_consistent_with_kill_score | L9 | D10 | marker | 312 |
| TestNegativeSpace::test_coverage_pct_never_exceeds_100 | L9 | D10 | marker | 422 |
| TestNegativeSpace::test_uncovered_never_contains_covered | L9 | D10 | marker | 432 |
| TestNegativeSpace::test_markdown_does_not_contain_none_text | L9 | D3 | marker | 239 |
| TestNegativeSpace::test_no_false_data_on_garbage | L9 | D3 | marker | 240 |
| TestNegativeSpace::test_no_crash_on_very_long_response | L9 | D3 | marker | 246 |
| TestNegativeSpace::test_json_no_null_required_fields | L9 | D3 | marker | 250 |
| TestNegativeSpace::test_empty_result_markdown_says_no_assumptions | L9 | D3 | marker | 253 |
| TestNegativeSpace::test_summary_does_not_contain_none | L9 | D3 | marker | 259 |
| TestNegativeSpace::test_to_dict_does_not_contain_none_values | L9 | D3 | marker | 264 |
| test_extract_functions_does_not_collect_assignments | L9 | D3 | marker | 265 |
| TestNegativeSpace::test_markdown_empty_coverage_matrix_no_crash | L9 | D3 | marker | 273 |
| TestNegativeSpace::test_write_report_nested_path_with_existing_dirs | L9 | D3 | marker | 283 |
| test_generate_skeleton_contains_placeholders_not_real_assertions | L9 | D3 | marker | 283 |
| TestNegativeSpace::test_write_report_creates_missing_parent_dirs | L9 | D3 | marker | 293 |
| TestNegativeSpace::test_json_empty_coverage_no_null_values | L9 | D3 | marker | 302 |
| test_detect_file_io_returns_false_for_no_io | L9 | D3 | marker | 317 |
| test_detect_file_io_returns_true_for_open_call | L9 | D3 | marker | 324 |
| TestNegativeSpace::test_no_duplicate_cells_in_covered | L9 | D3 | marker | 370 |
| TestNegativeSpace::test_no_non_test_methods_collected | L9 | D3 | marker | 385 |
| TestNegativeSpace::test_to_markdown_no_crash_on_empty | L9 | D3 | marker | 404 |
| TestNegativeSpace::test_to_dict_no_crash_on_empty | L9 | D3 | marker | 412 |
| TestNegativeSpace::test_empty_list_does_not_call_provider | L9 | D3 | marker | 451 |
| TestNegativeSpace::test_all_covered_does_not_call_provider | L9 | D3 | marker | 464 |
| TestNegativeSpace::test_is_valid_python_no_raise_on_empty_code | L9 | D3 | marker | 478 |
| TestNegativeSpace::test_parse_generated_code_rejects_non_python_text | L9 | D3 | marker | 485 |
| TestNegativeSpace::test_extract_markers_no_false_positives_on_plain_text | L9 | D3 | marker | 494 |
| TestNegativeSpace::test_count_test_functions_no_false_positives_on_strings | L9 | D3 | marker | 500 |
| TestNegativeSpace::test_generate_tests_does_not_return_none | L9 | D3 | marker | 507 |
| TestNegativeSpace::test_to_dict_markers_is_list_not_other_type | L9 | D3 | marker | 522 |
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
| TestNegativeSpace::test_format_result_never_crashes_on_empty_result | L9 | D4 | marker | 287 |
| TestNegativeSpace::test_format_result_never_crashes_on_full_result | L9 | D4 | marker | 295 |
| TestNegativeSpaceErrorHandling::test_parse_response_invalid_json_raises_analyze_error | L9 | D4 | marker | 883 |
| TestNegativeSpaceErrorHandling::test_parse_generated_code_empty_string_raises_generate_error | L9 | D4 | marker | 889 |
| TestNegativeSpaceErrorHandling::test_parse_generated_code_syntax_error_raises_generate_error | L9 | D4 | marker | 895 |
| TestNegativeSpaceErrorHandling::test_analyze_file_nonexistent_raises_not_empty_result | L9 | D4 | marker | 901 |
| TestNegativeSpace::test_class_level_marker_inherited_by_methods | L9 | D7 | marker | 442 |
| TestNegativeSpace::test_method_level_marker_overrides_class_level | L9 | D7 | marker | 463 |
| TestNegativeSpace::test_no_class_marker_no_method_marker_uses_inference | L9 | D7 | marker | 490 |
