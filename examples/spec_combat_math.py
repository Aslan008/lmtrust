# examples/spec_combat_math.py — Formal verification spec for combat math invariants
"""Demonstrates Mode E (Formal Prove) with Physics-CDCL SMT Solver."""

NAME = "calculate_damage"
DOC = "Damage calculation: max(0, base - armor * 0.5) with crit multiplier"


def REFERENCE(base, armor, crit_multiplier):
    """Reference implementation for contract testing."""
    damage = base - armor * 0.5
    if damage < 0:
        damage = 0
    if crit_multiplier > 1:
        damage *= crit_multiplier
    return float(damage)


EXAMPLES = [
    ((100, 20, 1.0), 90.0),
    ((100, 20, 2.0), 180.0),
    ((10, 50, 1.0), 0.0),
]

PROPERTIES = [
    ("damage_always_non_negative", lambda a, r: r >= 0),
    ("finite_result", lambda a, r: r == r and r != float("inf")),
]


def prove_bitshift_multiplication(engine, bits=32):
    """Prove that x * 8 is mathematically identical to (x << 3) for all states."""
    return engine.prove_equivalence(
        "x",
        bits,
        orig_fn=lambda x: x * 8,
        opt_fn=lambda x: x << 3,
    )


def verify_damage_non_overflow(engine, bits=32):
    """Prove that health reduction within normal bounds cannot underflow below 0 unexpectedly."""
    return engine.verify_integer_bounds(
        "damage",
        bits,
        lower_bound=0,
        upper_bound=1000,
        crash_condition_fn=lambda dmg: dmg < 0,
    )
