-- templates/lean/l3_property.lean — Layer 3: Property & Inductive Invariant Test
-- @lmtrust(L3, D10)

-- L3: Universal property-based testing and invariants (monotonicity, idempotency).
def scale_score (x : Nat) : Nat :=
  x * 2

-- Monotonicity invariant: x <= y -> f(x) <= f(y)
theorem test_l3_property_monotonic (x y : Nat) (h : x <= y) :
  scale_score x <= scale_score y := by
  unfold scale_score
  omega

-- Idempotency invariant: f(f(x)) = f(x) for normalization functions
def normalize_flag (b : Bool) : Bool :=
  b && true

theorem test_l3_property_idempotent (b : Bool) :
  normalize_flag (normalize_flag b) = normalize_flag b := by
  cases b <;> rfl
