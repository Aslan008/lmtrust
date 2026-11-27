-- templates/lean/l2_boundary.lean — Layer 2: Boundary & Extreme Values Test
-- @lmtrust(L2, D1)

-- L2: Verifies behavior at exact boundaries (0, min, max, off-by-one).
def safe_sub (a b : Nat) : Nat :=
  if b >= a then 0 else a - b

theorem test_l2_boundary_zero_sub (a : Nat) :
  safe_sub a 0 = a := by
  unfold safe_sub
  split <;> omega

theorem test_l2_boundary_underflow_clamped (a b : Nat) (h : b >= a) :
  safe_sub a b = 0 := by
  unfold safe_sub
  split <;> omega
