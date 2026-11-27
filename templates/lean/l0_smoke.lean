-- templates/lean/l0_smoke.lean — Layer 0: Smoke & Basic Elaboration Test
-- @lmtrust(L0, D1)

-- L0: Verifies that definitions elaborate cleanly and evaluate to expected values.
theorem test_l0_smoke_basic_eval : 1 + 1 = 2 := by
  rfl

-- Smoke test via evaluation:
#eval 1 + 1
