-- templates/lean/spec_math.lean — LMTrust Formal Specification in Lean 4
-- Mode E: Verified via `lmtrust prove --backend lean spec_math.lean`

-- System specification: Combat Math / Damage Mitigation
def calculate_damage (atk def_val : Nat) : Nat :=
  if def_val >= atk then 1 else atk - def_val

-- Invariant 1: Damage is always strictly positive (at least 1)
theorem damage_always_positive (atk def_val : Nat) :
  calculate_damage atk def_val >= 1 := by
  unfold calculate_damage
  split
  · omega
  · omega

-- Invariant 2: Higher defense never increases damage taken (monotonic protection)
theorem def_monotonic_protection (atk d1 d2 : Nat) (h : d1 <= d2) :
  calculate_damage atk d2 <= calculate_damage atk d1 := by
  unfold calculate_damage
  split <;> split <;> omega
