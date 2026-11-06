"""tests/dogfood/test_verify.py — LMTrust blind-spot tests for verify.py.

Tests the blind spots NOT covered by tests/test_verify.py:
  - L0 Smoke: callability and constructibility
  - L1 Contract: kill_score formula, rating thresholds, to_dict structure
  - L2 Boundary: zero mutations, all killed, all survived, empty output
  - L4 Adversarial: whitespace, negative numbers, malformed, Unicode,
    non-numeric prefixes in survived_ids
  - L9 Negative space: kill_score never > 1.0, total never negative,
    format_result never crashes on empty

run_mutmut is intentionally NOT tested here (covered in tests/test_verify.py
with mocks). We focus on parse_mutmut_results, VerifyResult, and format_result.
"""

import pytest

from lmtrust.verify import VerifyResult, parse_mutmut_results, format_result


# ── L0: Smoke — "is it even alive?" ──────────────────────────────────────────


class TestSmoke:
    """L0: the code imports and can be called without exploding."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_parse_mutmut_results_is_callable(self):
        """parse_mutmut_results must be callable and return a VerifyResult."""
        result = parse_mutmut_results("Killed 1 mutations")
        assert isinstance(result, VerifyResult)

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_verify_result_constructible_with_defaults(self):
        """VerifyResult() with no args must produce a valid object."""
        result = VerifyResult()
        assert isinstance(result, VerifyResult)
        assert result.killed == 0
        assert result.survived == 0
        assert result.survived_ids == []

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_verify_result_constructible_with_all_fields(self):
        """VerifyResult must accept all documented fields."""
        result = VerifyResult(
            killed=5,
            survived=2,
            timeout=1,
            skipped=1,
            survived_ids=["10", "11"],
            raw_output="blob",
        )
        assert result.killed == 5
        assert result.survived == 2
        assert result.timeout == 1
        assert result.skipped == 1
        assert result.survived_ids == ["10", "11"]
        assert result.raw_output == "blob"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_format_result_is_callable(self):
        """format_result must be callable and return a string."""
        text = format_result(VerifyResult(killed=1, survived=0))
        assert isinstance(text, str)
        assert len(text) > 0


# ── L1: Contract — "does it do what it promises?" ────────────────────────────


class TestContract:
    """L1: documented contracts for kill_score, rating, to_dict."""

    @pytest.mark.lmtrust(layer="L1", direction="D1")
    def test_kill_score_equals_killed_div_total(self):
        """kill_score must equal killed / total (the documented formula)."""
        result = VerifyResult(killed=7, survived=3)
        assert result.kill_score == pytest.approx(7 / 10)

    @pytest.mark.lmtrust(layer="L1", direction="D1")
    def test_kill_score_with_timeout_and_skipped_in_total(self):
        """total must include timeout and skipped, not just killed+survived."""
        result = VerifyResult(killed=4, survived=2, timeout=2, skipped=2)
        assert result.total == 10
        assert result.kill_score == pytest.approx(4 / 10)

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_rating_threshold_excellent_at_0_8(self):
        """rating must be 'excellent' when kill_score >= 0.8."""
        result = VerifyResult(killed=8, survived=2)
        assert result.kill_score == 0.8
        assert result.rating == "excellent"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_rating_threshold_acceptable_at_0_5(self):
        """rating must be 'acceptable' when 0.5 <= kill_score < 0.8."""
        result = VerifyResult(killed=5, survived=5)
        assert result.kill_score == 0.5
        assert result.rating == "acceptable"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_rating_threshold_weak_below_0_5(self):
        """rating must be 'weak' when kill_score < 0.5."""
        result = VerifyResult(killed=4, survived=6)
        assert result.kill_score == 0.4
        assert result.rating == "weak"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_to_dict_has_all_required_keys(self):
        """to_dict must contain the documented keys with correct types."""
        result = VerifyResult(killed=8, survived=2, survived_ids=["42"])
        d = result.to_dict()
        expected_keys = {
            "killed",
            "survived",
            "timeout",
            "skipped",
            "total",
            "kill_score",
            "kill_pct",
            "rating",
            "survived_ids",
        }
        assert set(d.keys()) == expected_keys
        assert d["kill_score"] == 0.8
        assert d["kill_pct"] == 80.0
        assert d["rating"] == "excellent"
        assert d["survived_ids"] == ["42"]

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_rating_label_matches_rating(self):
        """rating_label must be consistent with rating for each threshold."""
        assert VerifyResult(killed=9, survived=1).rating_label.startswith("Отлично")
        assert VerifyResult(killed=6, survived=4).rating_label.startswith("Приемлемо")
        assert VerifyResult(killed=2, survived=8).rating_label.startswith("Слабые")


# ── L2: Boundary — "what happens at the edges?" ──────────────────────────────


class TestEdgeCases:
    """L2: boundary conditions — zero, all-killed, all-survived, empty."""

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_zero_mutations_kill_score_is_zero(self):
        """With zero mutations, kill_score must be 0.0 (not NaN)."""
        result = VerifyResult()
        assert result.total == 0
        assert result.kill_score == 0.0

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_all_killed_kill_score_is_one(self):
        """When every mutation is killed, kill_score must be exactly 1.0."""
        result = VerifyResult(killed=10, survived=0)
        assert result.kill_score == 1.0
        assert result.rating == "excellent"

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_all_survived_kill_score_is_zero(self):
        """When no mutation is killed, kill_score must be exactly 0.0."""
        result = VerifyResult(killed=0, survived=10)
        assert result.kill_score == 0.0
        assert result.rating == "weak"

    @pytest.mark.lmtrust(layer="L2", direction="D3")
    def test_parse_empty_output_string(self):
        """parse_mutmut_results('') must return a zeroed VerifyResult."""
        result = parse_mutmut_results("")
        assert result.killed == 0
        assert result.survived == 0
        assert result.timeout == 0
        assert result.skipped == 0
        assert result.total == 0
        assert result.kill_score == 0.0
        assert result.survived_ids == []

    @pytest.mark.lmtrust(layer="L2", direction="D3")
    def test_parse_whitespace_only_output(self):
        """A string with only whitespace must not crash or produce phantom counts."""
        result = parse_mutmut_results("   \n\t\n  ")
        assert result.killed == 0
        assert result.survived == 0
        assert result.kill_score == 0.0


# ── L4: Adversarial — "what if assumptions are lies?" ────────────────────────


class TestAdversarial:
    """L4: violate the implicit assumptions of the parser and dataclass."""

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_extra_whitespace_around_numbers_still_parsed(self):
        """Numbers padded with extra spaces must still be extracted."""
        output = "Killed    13   mutations\nSurvived   2   mutations"
        result = parse_mutmut_results(output)
        assert result.killed == 13
        assert result.survived == 2

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_negative_numbers_in_output_silently_dropped(self):
        """mutmut should never emit negatives, but the parser must not crash.

        The regex \\d+ does not match a leading '-', so 'Killed -5' yields 0.
        This documents that assumption: negative counts are silently ignored
        rather than raising or producing a negative integer.
        """
        result = parse_mutmut_results("Killed -5 mutations\nSurvived -2 mutations")
        # The parser cannot see negatives — they become 0, not -5.
        assert result.killed == 0
        assert result.survived == 0

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_malformed_output_does_not_crash(self):
        """Garbage input must not raise — it returns a zeroed result."""
        garbage = "!!!@@@###\nnot a number here\n{broken json}"
        result = parse_mutmut_results(garbage)
        assert isinstance(result, VerifyResult)
        assert result.killed == 0
        assert result.survived == 0

    @pytest.mark.lmtrust(layer="L4", direction="D8")
    def test_unicode_in_output_does_not_crash(self):
        """Unicode characters in mutmut output must not break parsing."""
        output = "Killed 5 mutations\nSurvived 1 mutations\n🎉 Отлично!\n"
        result = parse_mutmut_results(output)
        assert result.killed == 5
        assert result.survived == 1

    @pytest.mark.lmtrust(layer="L4", direction="D3")
    def test_survived_ids_with_non_numeric_prefix_not_extracted(self):
        """Lines that don't start with a digit must not become survived_ids.

        _RE_MUTATION_ID matches ^[.\\s]*(\\d+)\\s*[:-]  — a line like
        'abc: foo' has no leading digit, so it must be skipped.
        """
        output = "Killed 1 mutations\nSurvived 1 mutations\nabc: src/mod.py:10\n"
        result = parse_mutmut_results(output)
        assert result.survived_ids == []

    @pytest.mark.lmtrust(layer="L4", direction="D3")
    def test_survived_ids_extracts_numeric_prefix_lines(self):
        """Lines starting with '<digits>:' are captured. Dash separator no longer matched (B14 fix)."""
        output = "Killed 1 mutations\nSurvived 2 mutations\n42: src/mod.py\n7- src/mod2.py\n"
        result = parse_mutmut_results(output)
        assert "42" in result.survived_ids
        assert "7" not in result.survived_ids  # dash no longer matched

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_multiple_killed_lines_last_wins(self):
        """If 'Killed' appears multiple times, the last match wins (continue loop).

        This documents the parser's behaviour: it overwrites rather than sums.
        """
        output = "Killed 3 mutations\nKilled 7 mutations"
        result = parse_mutmut_results(output)
        assert result.killed == 7  # last match wins, not 3+7=10


# ── L9: Negative Space — "what must NOT happen?" ─────────────────────────────


class TestNegativeSpace:
    """L9: invariants that must ALWAYS hold — things that must NOT happen."""

    @pytest.mark.lmtrust(layer="L9", direction="D10")
    def test_kill_score_never_exceeds_one_when_killed_equals_total(self):
        """kill_score must never be > 1.0 even at the maximum."""
        result = VerifyResult(killed=100, survived=0)
        assert result.kill_score <= 1.0

    @pytest.mark.lmtrust(layer="L9", direction="D10")
    def test_kill_score_never_negative(self):
        """kill_score must never be negative."""
        result = VerifyResult(killed=0, survived=0)
        assert result.kill_score >= 0.0
        result2 = VerifyResult(killed=5, survived=5)
        assert result2.kill_score >= 0.0

    @pytest.mark.lmtrust(layer="L9", direction="D10")
    def test_total_never_negative_with_default_construction(self):
        """total must never be negative when constructed normally."""
        result = VerifyResult(killed=0, survived=0, timeout=0, skipped=0)
        assert result.total >= 0

    @pytest.mark.lmtrust(layer="L9", direction="D4")
    def test_format_result_never_crashes_on_empty_result(self):
        """format_result must not raise on a default (all-zero) VerifyResult."""
        result = VerifyResult()
        text = format_result(result)
        assert isinstance(text, str)
        assert "0.0%" in text

    @pytest.mark.lmtrust(layer="L9", direction="D4")
    def test_format_result_never_crashes_on_full_result(self):
        """format_result must not raise when survived_ids is populated."""
        result = VerifyResult(killed=5, survived=3, survived_ids=["1", "2", "3"])
        text = format_result(result)
        assert "1" in text  # survived ids appear
        assert isinstance(text, str)

    @pytest.mark.lmtrust(layer="L9", direction="D10")
    def test_to_dict_kill_score_rounded_to_4_decimals(self):
        """to_dict must round kill_score to 4 decimal places (no float noise)."""
        result = VerifyResult(killed=1, survived=2)  # 1/3 = 0.3333...
        d = result.to_dict()
        assert d["kill_score"] == round(1 / 3, 4)
        # Must not be a raw repeating float
        assert d["kill_score"] == 0.3333

    @pytest.mark.lmtrust(layer="L9", direction="D10")
    def test_to_dict_kill_pct_consistent_with_kill_score(self):
        """kill_pct must equal kill_score * 100, rounded to 1 decimal."""
        result = VerifyResult(killed=1, survived=2)
        d = result.to_dict()
        assert d["kill_pct"] == round(d["kill_score"] * 100, 1)