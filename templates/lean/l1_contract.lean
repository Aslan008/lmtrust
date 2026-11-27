-- templates/lean/l1_contract.lean — Layer 1: Contract & Pre/Postcondition Test
-- @lmtrust(L1, D7)

-- L1: Verifies that functions satisfy their explicit contracts and return constraints.
def clamp_val (x lower upper : Nat) : Nat :=
  if x < lower then lower
  else if x > upper then upper
  else x

theorem test_l1_contract_within_bounds (x : Nat) :
  clamp_val x 10 20 >= 10 ∧ clamp_val x 10 20 <= 20 := by
  unfold clamp_val
  split <;> split <;> omega
