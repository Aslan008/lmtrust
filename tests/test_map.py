"""tests/test_map.py — unit tests for lmtrust.map module.

Pure data tests — NO LLM calls.  Builds real ``Assumption`` / ``Invariant``
/ ``AnalysisResult`` objects from ``lmtrust.analyze`` and real
``CoverageMatrix`` / ``TestItem`` objects from ``lmtrust.coverage``, then
exercises the ``BlindSpot``, ``BlindSpotReport`` and ``map_assumptions``
machinery in ``lmtrust.map``.

Each test is tagged with a ``@pytest.mark.lmtrust(layer=…, direction=…)``
marker so this file is itself a dogfood example of the LMTrust coverage
matrix.
"""

import pytest

from lmtrust.analyze import AnalysisResult, Assumption, Invariant
from lmtrust.coverage import CoverageMatrix, TestItem
from lmtrust.map import BlindSpot, BlindSpotReport, map_assumptions


# ── Helper builders ───────────────────────────────────────────────────────────
#
# Small factory functions so every test builds real dataclass instances
# instead of relying on mocks.


def make_assumption(
    *,
    type: str = "range",
    function: str = "calculate_damage",
    line: int = 10,
    description: str = "divisor ≠ 0",
    violation: str = "crit_multiplier = 0",
    suggested_layer: str = "L4",
    suggested_direction: str = "D1",
    severity: str = "HIGH",
) -> Assumption:
    """Build a single ``Assumption`` with sensible defaults."""
    return Assumption(
        type=type,
        function=function,
        line=line,
        description=description,
        violation=violation,
        suggested_layer=suggested_layer,
        suggested_direction=suggested_direction,
        severity=severity,
    )


def make_invariant(
    *,
    description: str = "damage ≥ 0",
    function: str = "calculate_damage",
    line: int = 12,
    suggested_layer: str = "L3",
    suggested_direction: str = "D10",
) -> Invariant:
    """Build a single ``Invariant`` with sensible defaults."""
    return Invariant(
        description=description,
        function=function,
        line=line,
        suggested_layer=suggested_layer,
        suggested_direction=suggested_direction,
    )


def make_analysis(
    assumptions: list[Assumption] | None = None,
    invariants: list[Invariant] | None = None,
    source_file: str = "src/damage.py",
) -> AnalysisResult:
    """Build an ``AnalysisResult`` from lists of assumptions / invariants."""
    return AnalysisResult(
        source_file=source_file,
        assumptions=assumptions or [],
        invariants=invariants or [],
    )


def make_test_item(
    *,
    name: str = "TestSmoke::test_call",
    layer: str = "L0",
    direction: str = "D7",
    source: str = "marker",
    class_name: str = "TestSmoke",
    lineno: int = 10,
) -> TestItem:
    """Build a single ``TestItem`` with sensible defaults."""
    return TestItem(
        name=name,
        layer=layer,
        direction=direction,
        source=source,
        class_name=class_name,
        lineno=lineno,
    )


def make_coverage(items: list[TestItem] | None = None) -> CoverageMatrix:
    """Build a ``CoverageMatrix`` from a list of ``TestItem``."""
    return CoverageMatrix(items=items or [])


# ── BlindSpot dataclass ───────────────────────────────────────────────────────


class TestBlindSpot:
    """Property tests for the ``BlindSpot`` dataclass."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_layer_property_delegates_to_assumption(self):
        """``layer`` returns ``assumption.suggested_layer``."""
        a = make_assumption(suggested_layer="L4")
        bs = BlindSpot(assumption=a, covered=False, suggested_test="x")
        assert bs.layer == "L4"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_direction_property_delegates_to_assumption(self):
        """``direction`` returns ``assumption.suggested_direction``."""
        a = make_assumption(suggested_direction="D1")
        bs = BlindSpot(assumption=a, covered=False, suggested_test="x")
        assert bs.direction == "D1"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_severity_property_delegates_to_assumption(self):
        """``severity`` returns ``assumption.severity``."""
        a = make_assumption(severity="HIGH")
        bs = BlindSpot(assumption=a, covered=False, suggested_test="x")
        assert bs.severity == "HIGH"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_cell_property_is_layer_direction_tuple(self):
        """``cell`` returns the ``(layer, direction)`` tuple."""
        a = make_assumption(suggested_layer="L9", suggested_direction="D3")
        bs = BlindSpot(assumption=a, covered=True, suggested_test="x")
        assert bs.cell == ("L9", "D3")

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_cell_contract_is_two_element_tuple_of_strings(self):
        """``cell`` must be a 2-tuple of strings — contract test."""
        a = make_assumption()
        bs = BlindSpot(assumption=a, covered=False, suggested_test="x")
        cell = bs.cell
        assert isinstance(cell, tuple)
        assert len(cell) == 2
        assert all(isinstance(c, str) for c in cell)

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_covered_flag_boundary(self):
        """``covered`` stores the boolean boundary value verbatim."""
        a = make_assumption()
        bs_true = BlindSpot(assumption=a, covered=True, suggested_test="x")
        bs_false = BlindSpot(assumption=a, covered=False, suggested_test="x")
        assert bs_true.covered is True
        assert bs_false.covered is False

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_adversarial_severity_values_preserved(self):
        """Adversarial: all three severity strings survive the round-trip."""
        for sev in ("HIGH", "MEDIUM", "LOW"):
            a = make_assumption(severity=sev)
            bs = BlindSpot(assumption=a, covered=False, suggested_test="x")
            assert bs.severity == sev

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_negative_space_cell_for_unmapped_layer(self):
        """Negative space: an assumption in an exotic cell maps correctly."""
        a = make_assumption(suggested_layer="L9", suggested_direction="D3")
        bs = BlindSpot(assumption=a, covered=False, suggested_test="x")
        assert bs.cell == ("L9", "D3")
        assert bs.layer == "L9"
        assert bs.direction == "D3"


# ── BlindSpotReport — derived views ───────────────────────────────────────────


class TestBlindSpotReportViews:
    """Tests for ``uncovered``, ``covered``, counts and severity filters."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_uncovered_returns_only_uncovered(self):
        """``uncovered`` filters to ``covered == False``."""
        a1 = make_assumption(description="uncovered one")
        a2 = make_assumption(description="covered one")
        report = BlindSpotReport(blind_spots=[
            BlindSpot(assumption=a1, covered=False, suggested_test="t1"),
            BlindSpot(assumption=a2, covered=True, suggested_test="t2"),
        ])
        uncovered = report.uncovered
        assert len(uncovered) == 1
        assert uncovered[0].assumption.description == "uncovered one"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_covered_returns_only_covered(self):
        """``covered`` filters to ``covered == True``."""
        a1 = make_assumption(description="uncovered one")
        a2 = make_assumption(description="covered one")
        report = BlindSpotReport(blind_spots=[
            BlindSpot(assumption=a1, covered=False, suggested_test="t1"),
            BlindSpot(assumption=a2, covered=True, suggested_test="t2"),
        ])
        covered = report.covered
        assert len(covered) == 1
        assert covered[0].assumption.description == "covered one"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_empty_report_has_zero_counts(self):
        """A report with no blind spots has zero counts everywhere."""
        report = BlindSpotReport()
        assert report.uncovered_count == 0
        assert report.covered_count == 0
        assert report.uncovered == []
        assert report.covered == []

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_counts_boundary_all_uncovered(self):
        """Boundary: every blind spot uncovered → counts match."""
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="MEDIUM"), covered=False, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        assert report.uncovered_count == 2
        assert report.covered_count == 0

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_counts_boundary_all_covered(self):
        """Boundary: every blind spot covered → counts match."""
        spots = [
            BlindSpot(assumption=make_assumption(), covered=True, suggested_test="t"),
            BlindSpot(assumption=make_assumption(), covered=True, suggested_test="t"),
            BlindSpot(assumption=make_assumption(), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        assert report.uncovered_count == 0
        assert report.covered_count == 3

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_high_severity_uncovered_filter(self):
        """``high_severity_uncovered`` returns only HIGH uncovered spots."""
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="MEDIUM"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        high = report.high_severity_uncovered
        assert len(high) == 1
        assert high[0].severity == "HIGH"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_medium_severity_uncovered_filter(self):
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="MEDIUM"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="LOW"), covered=False, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        assert len(report.medium_severity_uncovered) == 1

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_low_severity_uncovered_filter(self):
        spots = [
            BlindSpot(assumption=make_assumption(severity="LOW"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=False, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        assert len(report.low_severity_uncovered) == 1

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_severity_filters_exclude_covered(self):
        """Negative space: covered HIGH spots do not appear in severity lists."""
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=True, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="MEDIUM"), covered=True, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="LOW"), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        assert report.high_severity_uncovered == []
        assert report.medium_severity_uncovered == []
        assert report.low_severity_uncovered == []


# ── BlindSpotReport — by_severity / by_cell ───────────────────────────────────


class TestBlindSpotReportGrouping:
    """Tests for ``by_severity()`` and ``by_cell()`` grouping methods."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_by_severity_groups_uncovered_only(self):
        """``by_severity`` groups only uncovered blind spots."""
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH", description="h1"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="HIGH", description="h2"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="LOW", description="l1"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="HIGH", description="h_covered"), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        grouped = report.by_severity()
        assert set(grouped.keys()) == {"HIGH", "LOW"}
        assert len(grouped["HIGH"]) == 2
        assert len(grouped["LOW"]) == 1

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_by_severity_empty_report(self):
        """Empty report → empty dict."""
        report = BlindSpotReport()
        assert report.by_severity() == {}

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_by_severity_all_covered(self):
        """All covered → empty dict (no uncovered to group)."""
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        assert report.by_severity() == {}

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_by_cell_groups_by_layer_direction(self):
        """``by_cell`` groups uncovered spots by ``(layer, direction)``."""
        spots = [
            BlindSpot(assumption=make_assumption(suggested_layer="L4", suggested_direction="D1", description="a"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(suggested_layer="L4", suggested_direction="D1", description="b"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(suggested_layer="L0", suggested_direction="D7", description="c"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(suggested_layer="L4", suggested_direction="D1", description="covered"), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        grouped = report.by_cell()
        assert ("L4", "D1") in grouped
        assert ("L0", "D7") in grouped
        assert len(grouped[("L4", "D1")]) == 2
        assert len(grouped[("L0", "D7")]) == 1

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_by_cell_empty_report(self):
        report = BlindSpotReport()
        assert report.by_cell() == {}

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_by_cell_negative_space_single_exotic_cell(self):
        """Negative space: a single spot in an exotic cell forms its own group."""
        spots = [
            BlindSpot(assumption=make_assumption(suggested_layer="L9", suggested_direction="D3"), covered=False, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        grouped = report.by_cell()
        assert list(grouped.keys()) == [("L9", "D3")]


# ── BlindSpotReport — summary ─────────────────────────────────────────────────


class TestBlindSpotReportSummary:
    """Tests for the ``summary()`` one-line string."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_summary_empty_report(self):
        report = BlindSpotReport()
        s = report.summary()
        assert "0 uncovered" in s
        assert "0 already covered" in s

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_summary_mixed_report(self):
        """Mixed report: counts appear in the summary string."""
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="MEDIUM"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="LOW"), covered=False, suggested_test="t"),
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        s = report.summary()
        assert "3 uncovered" in s
        assert "1 HIGH" in s
        assert "1 MEDIUM" in s
        assert "1 LOW" in s
        assert "1 already covered" in s

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_summary_all_uncovered_boundary(self):
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH"), covered=False, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        s = report.summary()
        assert "1 uncovered" in s
        assert "0 already covered" in s

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_summary_all_covered_boundary(self):
        spots = [
            BlindSpot(assumption=make_assumption(), covered=True, suggested_test="t"),
            BlindSpot(assumption=make_assumption(), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        s = report.summary()
        assert "0 uncovered" in s
        assert "2 already covered" in s


# ── BlindSpotReport — to_markdown ─────────────────────────────────────────────


class TestBlindSpotReportMarkdown:
    """Tests for ``to_markdown()`` rendering."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_markdown_has_header_and_summary(self):
        report = BlindSpotReport()
        md = report.to_markdown()
        assert "# Blind Spot Report" in md
        assert "Blind spots:" in md

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_markdown_empty_has_table_header(self):
        """Even an empty report renders the table header."""
        md = BlindSpotReport().to_markdown()
        assert "## Uncovered Blind Spots" in md
        assert "| Severity | Layer | Dir | Function | Assumption | Violation |" in md

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_markdown_lists_uncovered_spots(self):
        spots = [
            BlindSpot(assumption=make_assumption(
                severity="HIGH", suggested_layer="L4", suggested_direction="D1",
                description="divisor ≠ 0", violation="crit_multiplier = 0",
            ), covered=False, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        md = report.to_markdown()
        assert "HIGH" in md
        assert "L4" in md
        assert "D1" in md
        assert "divisor ≠ 0" in md
        assert "crit_multiplier = 0" in md

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_markdown_includes_invariants_section(self):
        """When invariants are present, a dedicated section appears."""
        inv = make_invariant(description="damage ≥ 0", function="calculate_damage")
        report = BlindSpotReport(invariants=[inv])
        md = report.to_markdown()
        assert "## Invariants (untested properties)" in md
        assert "damage ≥ 0" in md

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_markdown_no_invariants_section_when_empty(self):
        """No invariants → no invariants section."""
        md = BlindSpotReport().to_markdown()
        assert "## Invariants" not in md

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_markdown_includes_covered_section(self):
        """Covered spots appear in an 'Already Covered' section."""
        spots = [
            BlindSpot(assumption=make_assumption(description="already tested"), covered=True, suggested_test="t"),
        ]
        report = BlindSpotReport(blind_spots=spots)
        md = report.to_markdown()
        assert "## Already Covered" in md
        assert "already tested" in md

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_markdown_no_covered_section_when_empty(self):
        md = BlindSpotReport().to_markdown()
        assert "## Already Covered" not in md

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_markdown_adversarial_full_render(self):
        """Adversarial: a full mixed report renders all three sections."""
        spots = [
            BlindSpot(assumption=make_assumption(
                severity="HIGH", suggested_layer="L4", suggested_direction="D1",
                description="nan input", violation="base = NaN",
            ), covered=False, suggested_test="test_nan"),
            BlindSpot(assumption=make_assumption(
                severity="LOW", suggested_layer="L0", suggested_direction="D7",
                description="callable", violation="not callable",
            ), covered=True, suggested_test="test_call"),
        ]
        report = BlindSpotReport(
            blind_spots=spots,
            invariants=[make_invariant()],
        )
        md = report.to_markdown()
        assert "# Blind Spot Report" in md
        assert "## Uncovered Blind Spots" in md
        assert "## Invariants (untested properties)" in md
        assert "## Already Covered" in md
        assert "nan input" in md
        assert "callable" in md


# ── BlindSpotReport — to_dict ─────────────────────────────────────────────────


class TestBlindSpotReportDict:
    """Tests for ``to_dict()`` serialization."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_dict_has_required_keys(self):
        report = BlindSpotReport()
        d = report.to_dict()
        for key in ("summary", "uncovered_count", "covered_count",
                    "by_severity", "by_cell", "blind_spots", "invariants"):
            assert key in d

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_dict_empty_report(self):
        d = BlindSpotReport().to_dict()
        assert d["uncovered_count"] == 0
        assert d["covered_count"] == 0
        assert d["blind_spots"] == []
        assert d["invariants"] == []
        assert d["by_severity"] == {}
        assert d["by_cell"] == {}

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_dict_blind_spot_fields(self):
        """Each blind spot dict has all expected fields."""
        spots = [
            BlindSpot(assumption=make_assumption(
                type="range", function="calc", line=5,
                description="desc", violation="viol",
                suggested_layer="L4", suggested_direction="D1", severity="HIGH",
            ), covered=False, suggested_test="test_thing"),
        ]
        d = BlindSpotReport(blind_spots=spots).to_dict()
        bs_dict = d["blind_spots"][0]
        assert bs_dict["type"] == "range"
        assert bs_dict["function"] == "calc"
        assert bs_dict["line"] == 5
        assert bs_dict["description"] == "desc"
        assert bs_dict["violation"] == "viol"
        assert bs_dict["layer"] == "L4"
        assert bs_dict["direction"] == "D1"
        assert bs_dict["severity"] == "HIGH"
        assert bs_dict["covered"] is False
        assert bs_dict["suggested_test"] == "test_thing"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_dict_invariant_fields(self):
        inv = make_invariant(
            description="damage ≥ 0", function="calculate_damage",
            line=12, suggested_layer="L3", suggested_direction="D10",
        )
        d = BlindSpotReport(invariants=[inv]).to_dict()
        inv_dict = d["invariants"][0]
        assert inv_dict["description"] == "damage ≥ 0"
        assert inv_dict["function"] == "calculate_damage"
        assert inv_dict["line"] == 12
        assert inv_dict["layer"] == "L3"
        assert inv_dict["direction"] == "D10"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_dict_by_severity_uses_descriptions(self):
        """``by_severity`` in the dict maps severity → list of descriptions."""
        spots = [
            BlindSpot(assumption=make_assumption(severity="HIGH", description="h_desc"), covered=False, suggested_test="t"),
        ]
        d = BlindSpotReport(blind_spots=spots).to_dict()
        assert d["by_severity"] == {"HIGH": ["h_desc"]}

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_dict_by_cell_uses_layer_direction_key(self):
        """``by_cell`` in the dict uses ``layer_direction`` string keys."""
        spots = [
            BlindSpot(assumption=make_assumption(suggested_layer="L4", suggested_direction="D1", description="cell_desc"), covered=False, suggested_test="t"),
        ]
        d = BlindSpotReport(blind_spots=spots).to_dict()
        assert d["by_cell"] == {"L4_D1": ["cell_desc"]}

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_dict_contract_serializable_types(self):
        """Contract: all values in the dict are JSON-serializable primitives."""
        import json

        spots = [
            BlindSpot(assumption=make_assumption(), covered=False, suggested_test="t"),
        ]
        d = BlindSpotReport(blind_spots=spots, invariants=[make_invariant()]).to_dict()
        # Must not raise
        json.dumps(d)


# ── map_assumptions — without coverage matrix ────────────────────────────────


class TestMapAssumptionsNoCoverage:
    """``map_assumptions`` with ``coverage_matrix=None`` → all uncovered."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_no_coverage_all_uncovered(self):
        """Without a coverage matrix every assumption is a blind spot."""
        analysis = make_analysis(assumptions=[
            make_assumption(description="a1"),
            make_assumption(description="a2"),
        ])
        report = map_assumptions(analysis)
        assert report.uncovered_count == 2
        assert report.covered_count == 0

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_no_coverage_preserves_invariants(self):
        """Invariants from the analysis are copied into the report."""
        inv = make_invariant(description="inv1")
        analysis = make_analysis(invariants=[inv])
        report = map_assumptions(analysis)
        assert len(report.invariants) == 1
        assert report.invariants[0].description == "inv1"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_no_coverage_empty_analysis(self):
        """Empty analysis → empty report."""
        report = map_assumptions(make_analysis())
        assert report.uncovered_count == 0
        assert report.covered_count == 0
        assert report.blind_spots == []
        assert report.invariants == []

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_no_coverage_suggested_test_equals_violation(self):
        """Contract: ``suggested_test`` is set to ``assumption.violation``."""
        a = make_assumption(violation="crit_multiplier = 0")
        report = map_assumptions(make_analysis(assumptions=[a]))
        assert report.blind_spots[0].suggested_test == "crit_multiplier = 0"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_no_coverage_invariants_are_copied_not_shared(self):
        """Contract: the invariants list is a copy, not the same object."""
        inv = make_invariant()
        analysis = make_analysis(invariants=[inv])
        report = map_assumptions(analysis)
        assert report.invariants is not analysis.invariants
        assert report.invariants == analysis.invariants


# ── map_assumptions — with coverage matrix ────────────────────────────────────


class TestMapAssumptionsWithCoverage:
    """``map_assumptions`` cross-references a ``CoverageMatrix``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_covered_cell_marks_assumption_covered(self):
        """An assumption whose cell is in the matrix is marked covered."""
        analysis = make_analysis(assumptions=[
            make_assumption(suggested_layer="L0", suggested_direction="D7", description="callable"),
        ])
        coverage = make_coverage(items=[
            make_test_item(layer="L0", direction="D7"),
        ])
        report = map_assumptions(analysis, coverage)
        assert report.covered_count == 1
        assert report.uncovered_count == 0
        assert report.blind_spots[0].covered is True

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_uncovered_cell_marks_assumption_uncovered(self):
        """An assumption whose cell is NOT in the matrix stays uncovered."""
        analysis = make_analysis(assumptions=[
            make_assumption(suggested_layer="L4", suggested_direction="D1", description="nan"),
        ])
        coverage = make_coverage(items=[
            make_test_item(layer="L0", direction="D7"),
        ])
        report = map_assumptions(analysis, coverage)
        assert report.uncovered_count == 1
        assert report.covered_count == 0
        assert report.blind_spots[0].covered is False

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_mixed_covered_and_uncovered(self):
        """Mixed: some assumptions covered, some not."""
        analysis = make_analysis(assumptions=[
            make_assumption(suggested_layer="L0", suggested_direction="D7", description="covered_one"),
            make_assumption(suggested_layer="L4", suggested_direction="D1", description="uncovered_one"),
            make_assumption(suggested_layer="L5", suggested_direction="D2", description="also_covered"),
        ])
        coverage = make_coverage(items=[
            make_test_item(layer="L0", direction="D7"),
            make_test_item(layer="L5", direction="D2"),
        ])
        report = map_assumptions(analysis, coverage)
        assert report.covered_count == 2
        assert report.uncovered_count == 1
        uncovered_descs = {bs.assumption.description for bs in report.uncovered}
        assert uncovered_descs == {"uncovered_one"}

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_empty_coverage_matrix_all_uncovered(self):
        """An empty coverage matrix behaves like no matrix at all."""
        analysis = make_analysis(assumptions=[
            make_assumption(description="a1"),
            make_assumption(description="a2"),
        ])
        report = map_assumptions(analysis, make_coverage())
        assert report.uncovered_count == 2
        assert report.covered_count == 0

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_all_assumptions_covered_boundary(self):
        """Boundary: every assumption cell is covered."""
        analysis = make_analysis(assumptions=[
            make_assumption(suggested_layer="L0", suggested_direction="D7"),
            make_assumption(suggested_layer="L4", suggested_direction="D1"),
        ])
        coverage = make_coverage(items=[
            make_test_item(layer="L0", direction="D7"),
            make_test_item(layer="L4", direction="D1"),
        ])
        report = map_assumptions(analysis, coverage)
        assert report.covered_count == 2
        assert report.uncovered_count == 0

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_all_assumptions_uncovered_boundary(self):
        """Boundary: no assumption cell is covered."""
        analysis = make_analysis(assumptions=[
            make_assumption(suggested_layer="L1", suggested_direction="D7"),
            make_assumption(suggested_layer="L9", suggested_direction="D3"),
        ])
        coverage = make_coverage(items=[
            make_test_item(layer="L0", direction="D7"),
        ])
        report = map_assumptions(analysis, coverage)
        assert report.uncovered_count == 2
        assert report.covered_count == 0

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_adversarial_nan_assumption_uncovered(self):
        """Adversarial: a NaN-related assumption in L4/D1 is correctly flagged."""
        analysis = make_analysis(assumptions=[
            make_assumption(
                type="range", function="calculate_damage", line=3,
                description="base is finite", violation="base = NaN",
                suggested_layer="L4", suggested_direction="D1", severity="HIGH",
            ),
        ])
        coverage = make_coverage(items=[
            make_test_item(layer="L0", direction="D7", name="TestSmoke::test_call"),
        ])
        report = map_assumptions(analysis, coverage)
        assert report.uncovered_count == 1
        bs = report.uncovered[0]
        assert bs.severity == "HIGH"
        assert bs.cell == ("L4", "D1")
        assert bs.suggested_test == "base = NaN"

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_negative_space_exotic_cell_never_covered(self):
        """Negative space: L9/D3 is almost never covered → stays uncovered."""
        analysis = make_analysis(assumptions=[
            make_assumption(suggested_layer="L9", suggested_direction="D3", description="exotic"),
        ])
        # Coverage matrix covers many common cells but NOT L9/D3
        coverage = make_coverage(items=[
            make_test_item(layer="L0", direction="D7"),
            make_test_item(layer="L1", direction="D7"),
            make_test_item(layer="L4", direction="D1"),
            make_test_item(layer="L2", direction="D1"),
        ])
        report = map_assumptions(analysis, coverage)
        assert report.uncovered_count == 1
        assert report.covered_count == 0

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_coverage_does_not_mutate_input_analysis(self):
        """Contract: ``map_assumptions`` must not mutate the input analysis."""
        analysis = make_analysis(assumptions=[make_assumption()])
        original_len = len(analysis.assumptions)
        map_assumptions(analysis, make_coverage())
        assert len(analysis.assumptions) == original_len

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_report_blind_spots_count_matches_assumptions(self):
        """Contract: one BlindSpot is created per assumption."""
        analysis = make_analysis(assumptions=[
            make_assumption(description=f"a{i}") for i in range(5)
        ])
        report = map_assumptions(analysis, make_coverage())
        assert len(report.blind_spots) == 5
        assert report.uncovered_count + report.covered_count == 5


# ── map_assumptions — integration with report rendering ──────────────────────


class TestMapAssumptionsIntegration:
    """End-to-end: ``map_assumptions`` output feeds ``to_markdown`` / ``to_dict``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_markdown_from_mapped_report(self):
        analysis = make_analysis(
            assumptions=[
                make_assumption(severity="HIGH", suggested_layer="L4",
                                suggested_direction="D1", description="nan"),
            ],
            invariants=[make_invariant(description="damage ≥ 0")],
        )
        report = map_assumptions(analysis)
        md = report.to_markdown()
        assert "# Blind Spot Report" in md
        assert "nan" in md
        assert "## Invariants (untested properties)" in md

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_dict_from_mapped_report(self):
        analysis = make_analysis(
            assumptions=[
                make_assumption(severity="HIGH", suggested_layer="L4",
                                suggested_direction="D1", description="nan"),
            ],
        )
        report = map_assumptions(analysis)
        d = report.to_dict()
        assert d["uncovered_count"] == 1
        assert d["covered_count"] == 0
        assert d["by_severity"] == {"HIGH": ["nan"]}
        assert d["by_cell"] == {"L4_D1": ["nan"]}

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_summary_from_mapped_report(self):
        analysis = make_analysis(assumptions=[
            make_assumption(severity="HIGH"),
            make_assumption(severity="LOW"),
        ])
        report = map_assumptions(analysis)
        s = report.summary()
        assert "2 uncovered" in s
        assert "1 HIGH" in s
        assert "1 LOW" in s