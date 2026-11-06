# LMTrust Report for `templates (all 11 layers)`

## Summary

- Coverage: 19/110 (17.3%) — 47 marker, 0 inferred

## Coverage Matrix

|     | D1 | D2 | D3 | D4 | D5 | D6 | D7 | D8 | D9 | D10 |
|-----|---|---|---|---|---|---|---|---|---|---|
| L0  | 1 | — | — | — | — | — | 2 | — | — | — |
| L1  | — | — | — | — | — | — | 3 | — | — | 1 |
| L2  | 8 | — | — | — | — | — | — | — | — | — |
| L3  | — | — | — | — | — | — | — | — | — | 3 |
| L4  | 4 | — | — | — | — | — | — | — | — | — |
| L4b | — | 1 | — | 3 | — | — | — | — | — | — |
| L5  | — | 5 | — | — | — | — | — | — | — | — |
| L6  | — | — | 2 | — | — | — | 1 | — | — | 1 |
| L7  | — | — | — | 3 | — | — | — | — | — | — |
| L8  | — | — | — | — | — | 2 | — | — | — | 2 |
| L9  | 2 | — | 2 | — | — | — | — | — | — | 1 |

**Coverage:** 19/110 (17.3%) — 47 marker, 0 inferred

## Uncovered blind spots

- L0 x D10: no test
- L0 x D2: no test
- L0 x D3: no test
- L0 x D4: no test
- L0 x D5: no test
- L0 x D6: no test
- L0 x D8: no test
- L0 x D9: no test
- L1 x D1: no test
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
- L4b x D3: no test
- L4b x D5: no test
- L4b x D6: no test
- L4b x D7: no test
- L4b x D8: no test
- L4b x D9: no test
- L5 x D1: no test
- L5 x D10: no test
- L5 x D3: no test
- L5 x D4: no test
- L5 x D5: no test
- L5 x D6: no test
- L5 x D7: no test
- L5 x D8: no test
- L5 x D9: no test
- L6 x D1: no test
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
- L8 x D2: no test
- L8 x D3: no test
- L8 x D4: no test
- L8 x D5: no test
- L8 x D7: no test
- L8 x D8: no test
- L8 x D9: no test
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
| TestSmoke::test_no_crash_on_minimal_input | L0 | D1 | marker | 36 |
| TestSmoke::test_function_callable | L0 | D7 | marker | 24 |
| TestSmoke::test_returns_number | L0 | D7 | marker | 30 |
| TestContract::test_no_side_effects | L1 | D10 | marker | 38 |
| TestContract::test_documented_examples | L1 | D7 | marker | 25 |
| TestContract::test_return_type | L1 | D7 | marker | 32 |
| TestCoordinates::test_damage_applies_to_correct_enemy | L1 | D7 | marker | 50 |
| TestEdgeCases::test_1_empty_zero | L2 | D1 | marker | 26 |
| TestEdgeCases::test_2_single_unit | L2 | D1 | marker | 31 |
| TestEdgeCases::test_3_min_value | L2 | D1 | marker | 37 |
| TestEdgeCases::test_4_max_value | L2 | D1 | marker | 42 |
| TestEdgeCases::test_5_out_of_bounds | L2 | D1 | marker | 48 |
| TestEdgeCases::test_6_inclusion_exclusion | L2 | D1 | marker | 55 |
| TestEdgeCases::test_7_special_values | L2 | D1 | marker | 64 |
| TestEdgeCases::test_8_mixed_types | L2 | D1 | marker | 75 |
| TestProperties::test_damage_nonnegative | L3 | D10 | marker | 30 |
| TestProperties::test_monotonic_armor | L3 | D10 | marker | 39 |
| TestProperties::test_crit_never_reduces_damage | L3 | D10 | marker | 49 |
| TestAdversarial::test_negative_armor_increases_damage | L4 | D1 | marker | 31 |
| TestAdversarial::test_nan_crit_produces_nan | L4 | D1 | marker | 42 |
| TestAdversarial::test_inf_base_produces_inf | L4 | D1 | marker | 53 |
| TestAdversarial::test_negative_crit_produces_negative | L4 | D1 | marker | 64 |
| TestFallback::test_transition_primary_to_fallback | L4b | D2 | marker | 51 |
| TestFallback::test_fallback_activates_when_shield_down | L4b | D4 | marker | 36 |
| TestFallback::test_primary_used_when_shield_available | L4b | D4 | marker | 43 |
| TestFallback::test_fallback_after_shield_depleted | L4b | D4 | marker | 59 |
| TestState::test_alive_after_creation | L5 | D2 | marker | 37 |
| TestState::test_dead_after_kill | L5 | D2 | marker | 43 |
| TestState::test_dead_not_healable | L5 | D2 | marker | 51 |
| TestState::test_double_death | L5 | D2 | marker | 61 |
| TestState::test_partial_damage_keeps_alive | L5 | D2 | marker | 70 |
| TestLayerConsistency::test_round_trip_conversion | L6 | D10 | marker | 70 |
| TestIntegration::test_damage_calc_plus_enemy_hp | L6 | D3 | marker | 43 |
| TestIntegration::test_crit_kill_chain | L6 | D3 | marker | 51 |
| TestLayerConsistency::test_indexing_conversion | L6 | D7 | marker | 63 |
| TestCompositional::test_damage_after_failed_heal | L7 | D4 | marker | 40 |
| TestCompositional::test_shield_depleted_and_heal | L7 | D4 | marker | 53 |
| TestCompositional::test_damage_exceeding_shield_and_hp | L7 | D4 | marker | 63 |
| TestTemporal::test_idempotent_zero_damage | L8 | D10 | marker | 44 |
| TestTemporal::test_repeated_heal_caps_at_max | L8 | D10 | marker | 52 |
| TestTemporal::test_heal_then_damage_vs_damage_then_heal | L8 | D6 | marker | 29 |
| TestTemporal::test_damage_then_heal_to_full | L8 | D6 | marker | 61 |
| TestNegativeSpace::test_no_silent_overflow | L9 | D1 | marker | 55 |
| TestNegativeSpace::test_no_silent_nan_propagation | L9 | D1 | marker | 62 |
| TestNegativeSpace::test_result_always_finite | L9 | D10 | marker | 77 |
| TestNegativeSpace::test_no_negative_hp | L9 | D3 | marker | 41 |
| TestNegativeSpace::test_no_overheal | L9 | D3 | marker | 48 |
