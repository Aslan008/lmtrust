"""tests/conftest.py — shared fixtures for LMTrust dogfood tests."""

import sys
from pathlib import Path

import pytest

# Ensure src/ is on the path when running without pip install
src = Path(__file__).resolve().parent.parent / "src"
if str(src) not in sys.path:
    sys.path.insert(0, str(src))


@pytest.fixture
def sample_test_with_markers():
    """Test source with explicit @pytest.mark.lmtrust markers."""
    return '''\
import pytest


class TestAdversarial:
    """L4: Adversarial tests."""

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_nan_crit_produces_nan(self):
        result = calculate_damage(100, 20, float('nan'))
        assert math.isfinite(result)

    @pytest.mark.lmtrust(layer="L4", direction="D2")
    def test_negative_armor(self):
        result = calculate_damage(100, -20, 1.0)
        assert result <= 100


class TestSmoke:
    """L0: Smoke tests."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_callable(self):
        result = calculate_damage(100, 20, 1.0)
        assert result is not None
'''


@pytest.fixture
def sample_test_without_markers():
    """Test source with NO markers — exercises fallback inference."""
    return '''\
import pytest


class TestSmoke:
    def test_function_callable(self):
        result = calculate_damage(100, 20, 1.0)
        assert result is not None


class TestEdgeCases:
    def test_nan_base(self):
        result = calculate_damage(float('nan'), 20, 1.0)
        assert math.isfinite(result)


class TestState:
    def test_dead_after_kill(self):
        enemy = Enemy(hp=100)
        enemy.take_damage(100)
        assert enemy.state == "dead"
'''


@pytest.fixture
def sample_source_module():
    """A small Python module for scaffold testing."""
    return '''\
def calculate_damage(base, armor, crit_multiplier):
    damage = base - armor * 0.5
    if damage < 0:
        damage = 0
    if crit_multiplier > 1:
        damage *= crit_multiplier
    return damage


class Enemy:
    def __init__(self, hp):
        self.hp = hp
        self.state = "alive"

    def take_damage(self, damage):
        if self.state == "dead":
            return 0
        self.hp -= damage
        if self.hp <= 0:
            self.hp = 0
            self.state = "dead"
        return damage
'''