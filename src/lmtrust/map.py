"""map.py — Step 2: Map assumptions to blind spots.

Takes the LLM-provided ``AnalysisResult`` (which already contains
``suggested_layer``, ``suggested_direction`` and ``severity`` for each
assumption) and cross-references it with a ``CoverageMatrix``.

If a cell (layer, direction) is already covered by an existing test,
the assumption is *not* a blind spot.  If the cell is uncovered — it is.

This module is **pure mechanics** — no heuristics, no hardcoded tables.
All semantic routing was done by the LLM in ``analyze.py``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from lmtrust.analyze import AnalysisResult, Assumption, Invariant
from lmtrust.coverage import CoverageMatrix


# ─── Data Structures ───────────────────────────────────────────────────────────


@dataclass
class BlindSpot:
    """A single uncovered assumption — a cell in the matrix that has
    no test but *should* have one."""

    assumption: Assumption
    covered: bool               # True if (layer, direction) cell has a test
    suggested_test: str         # human-readable description of the test

    @property
    def layer(self) -> str:
        return self.assumption.suggested_layer

    @property
    def direction(self) -> str:
        return self.assumption.suggested_direction

    @property
    def severity(self) -> str:
        return self.assumption.severity

    @property
    def cell(self) -> tuple[str, str]:
        return (self.layer, self.direction)


@dataclass
class BlindSpotReport:
    """Aggregated blind-spot report — the output of Step 2."""

    blind_spots: list[BlindSpot] = field(default_factory=list)
    invariants: list[Invariant] = field(default_factory=list)

    # ── Derived views ────────────────────────────────────────────────────────

    @property
    def uncovered(self) -> list[BlindSpot]:
        """Blind spots whose (layer, direction) cell has no test."""
        return [bs for bs in self.blind_spots if not bs.covered]

    @property
    def covered(self) -> list[BlindSpot]:
        """Assumptions whose cell *is* already tested."""
        return [bs for bs in self.blind_spots if bs.covered]

    @property
    def uncovered_count(self) -> int:
        return len(self.uncovered)

    @property
    def covered_count(self) -> int:
        return len(self.covered)

    @property
    def high_severity_uncovered(self) -> list[BlindSpot]:
        return [bs for bs in self.uncovered if bs.severity == "HIGH"]

    @property
    def medium_severity_uncovered(self) -> list[BlindSpot]:
        return [bs for bs in self.uncovered if bs.severity == "MEDIUM"]

    @property
    def low_severity_uncovered(self) -> list[BlindSpot]:
        return [bs for bs in self.uncovered if bs.severity == "LOW"]

    def by_severity(self) -> dict[str, list[BlindSpot]]:
        """Group uncovered blind spots by severity."""
        result: dict[str, list[BlindSpot]] = defaultdict(list)
        for bs in self.uncovered:
            result[bs.severity].append(bs)
        return dict(result)

    def by_cell(self) -> dict[tuple[str, str], list[BlindSpot]]:
        """Group uncovered blind spots by (layer, direction) cell."""
        result: dict[tuple[str, str], list[BlindSpot]] = defaultdict(list)
        for bs in self.uncovered:
            result[bs.cell].append(bs)
        return dict(result)

    def summary(self) -> str:
        """One-line summary.

        Known severities (HIGH, MEDIUM, LOW) are counted explicitly.
        Any other severity value is reported as ``other``.
        """
        by_sev = self.by_severity()
        known = {"HIGH", "MEDIUM", "LOW"}
        other_count = sum(len(v) for k, v in by_sev.items() if k not in known)
        parts = [
            f"{len(self.high_severity_uncovered)} HIGH",
            f"{len(self.medium_severity_uncovered)} MEDIUM",
            f"{len(self.low_severity_uncovered)} LOW",
        ]
        if other_count:
            parts.append(f"{other_count} other")
        return (
            f"Blind spots: {self.uncovered_count} uncovered "
            f"({', '.join(parts)}) | "
            f"{self.covered_count} already covered"
        )

    # ── Rendering ───────────────────────────────────────────────────────────

    def to_markdown(self) -> str:
        """Render as a markdown table."""
        lines = [
            "# Blind Spot Report",
            "",
            self.summary(),
            "",
            "## Uncovered Blind Spots",
            "",
            "| Severity | Layer | Dir | Function | Assumption | Violation |",
            "|----------|-------|-----|----------|------------|-----------|",
        ]

        for bs in self.uncovered:
            lines.append(
                f"| {bs.severity} | {bs.layer} | {bs.direction} "
                f"| {bs.assumption.function} "
                f"| {bs.assumption.description} "
                f"| {bs.assumption.violation} |"
            )

        if self.invariants:
            lines.extend([
                "",
                "## Invariants (untested properties)",
                "",
                "| Layer | Dir | Function | Invariant |",
                "|-------|-----|----------|-----------|",
            ])
            for inv in self.invariants:
                lines.append(
                    f"| {inv.suggested_layer} | {inv.suggested_direction} "
                    f"| {inv.function} | {inv.description} |"
                )

        if self.covered:
            lines.extend([
                "",
                f"## Already Covered ({self.covered_count})",
                "",
            ])
            for bs in self.covered:
                lines.append(
                    f"- {bs.layer}/{bs.direction} — {bs.assumption.description}"
                )

        return "\n".join(lines)

    def to_dict(self) -> dict:
        """Serialize to a plain dict (for JSON output)."""
        return {
            "summary": self.summary(),
            "uncovered_count": self.uncovered_count,
            "covered_count": self.covered_count,
            "by_severity": {
                sev: [bs.assumption.description for bs in spots]
                for sev, spots in self.by_severity().items()
            },
            "by_cell": {
                f"{layer}_{direction}": [
                    bs.assumption.description for bs in spots
                ]
                for (layer, direction), spots in self.by_cell().items()
                if layer is not None and direction is not None
            },
            "blind_spots": [
                {
                    "type": bs.assumption.type,
                    "function": bs.assumption.function,
                    "line": bs.assumption.line,
                    "description": bs.assumption.description,
                    "violation": bs.assumption.violation,
                    "layer": bs.layer,
                    "direction": bs.direction,
                    "severity": bs.severity,
                    "covered": bs.covered,
                    "suggested_test": bs.suggested_test,
                }
                for bs in self.blind_spots
            ],
            "invariants": [
                {
                    "description": inv.description,
                    "function": inv.function,
                    "line": inv.line,
                    "layer": inv.suggested_layer,
                    "direction": inv.suggested_direction,
                }
                for inv in self.invariants
            ],
        }


# ─── Public API ───────────────────────────────────────────────────────────────


def map_assumptions(
    analysis_result: AnalysisResult,
    coverage_matrix: Optional[CoverageMatrix] = None,
) -> BlindSpotReport:
    """Cross-reference LLM-extracted assumptions with a coverage matrix.

    Parameters
    ----------
    analysis_result
        Output of :func:`lmtrust.analyze.analyze_source` /
        :func:`lmtrust.analyze.analyze_file`.  Must not be ``None``.
    coverage_matrix
        Output of :func:`lmtrust.coverage.analyze_coverage`.
        If ``None``, every assumption is treated as uncovered.
        Must have a ``covered_cells()`` method if provided.

    Returns
    -------
    BlindSpotReport

    Raises
    ------
    TypeError
        If *analysis_result* is ``None`` or *coverage_matrix* lacks
        a ``covered_cells`` method.
    """
    if analysis_result is None:
        raise TypeError("analysis_result must not be None")

    covered_cells: set[tuple[str, str]] = set()
    covered_cells_fn: set[tuple[str, str, str]] = set()
    if coverage_matrix is not None:
        if not hasattr(coverage_matrix, "covered_cells"):
            raise TypeError(
                "coverage_matrix must have a covered_cells() method, "
                f"got {type(coverage_matrix).__name__}"
            )
        covered_cells = coverage_matrix.covered_cells()
        # Granular coverage: (layer, direction, function) triples
        if hasattr(coverage_matrix, "covered_cells_with_functions"):
            covered_cells_fn = coverage_matrix.covered_cells_with_functions()

    blind_spots: list[BlindSpot] = []
    for assumption in analysis_result.assumptions:
        layer = getattr(assumption, "suggested_layer", None)
        direction = getattr(assumption, "suggested_direction", None)
        violation = getattr(assumption, "violation", "")
        function = getattr(assumption, "function", None)
        cell = (layer, direction)

        # Cell-level check (backward compatible)
        cell_covered = cell in covered_cells

        # Granular check: cell covered AND function matches
        if cell_covered and covered_cells_fn and function:
            fn_covered = (layer, direction, function) in covered_cells_fn
            fn_wildcard = (layer, direction, "*") in covered_cells_fn
            is_covered = fn_covered or fn_wildcard
        else:
            is_covered = cell_covered

        blind_spots.append(BlindSpot(
            assumption=assumption,
            covered=is_covered,
            suggested_test=violation,
        ))

    invariants = analysis_result.invariants
    if invariants is None:
        invariants = []

    return BlindSpotReport(
        blind_spots=blind_spots,
        invariants=list(invariants),
    )
