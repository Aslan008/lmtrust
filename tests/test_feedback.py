"""test_feedback.py — mutation-guided iteration (the MuTAP-style loop).

The point of this module is that the kill score stops being a verdict and
becomes an input. These tests pin the loop's mechanics with a fake LLM and a
fake mutation runner, so they never need mutmut or an API key.
"""

from __future__ import annotations

import pytest

from lmtrust.analyze import Assumption
from lmtrust.feedback import (
    build_survivor_context,
    generate_with_feedback,
)
from lmtrust.map import BlindSpot
from lmtrust.measure import MutationResult

SOURCE = "def divide(a, b):\n    return a / b\n"


def _spot() -> BlindSpot:
    return BlindSpot(
        assumption=Assumption(
            type="range",
            function="divide",
            line=2,
            description="divisor is non-zero",
            violation="b = 0",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        ),
        covered=False,
        suggested_test="divide(1, 0) raises ZeroDivisionError",
    )


class RecordingProvider:
    """Records the prompts it receives and replays canned responses."""

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.prompts: list[str] = []

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.prompts.append(user_prompt)
        if self.responses:
            return self.responses.pop(0)
        return "```python\ndef test_default():\n    assert True\n```"


def _fenced(name: str) -> str:
    return f"```python\ndef {name}():\n    assert True\n```"


class SequenceRunner:
    """Returns prepared MutationResults in order, recording the calls."""

    def __init__(self, results: list[MutationResult]) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, str]] = []

    def __call__(self, source_path: str, tests_dir: str) -> MutationResult:
        self.calls.append((source_path, tests_dir))
        return self.results.pop(0)


# ── the loop ────────────────────────────────────────────────────────────────


def test_loop_feeds_survivors_back_and_improves_the_score(tmp_path):
    provider = RecordingProvider([_fenced("test_initial"), _fenced("test_targeted")])
    runner = SequenceRunner(
        [
            MutationResult(killed=2, survived=6, survivors=["mut_x", "mut_y"]),
            MutationResult(killed=7, survived=1, survivors=["mut_z"]),
        ]
    )
    out = tmp_path / "tests" / "test_generated.py"

    result = generate_with_feedback(
        [_spot()],
        SOURCE,
        provider,
        source_path="src/mod.py",
        test_output=out,
        rounds=2,
        mutation_runner=runner,
    )

    assert result.kill_score_before == pytest.approx(0.25)
    assert result.kill_score_after == pytest.approx(0.875)
    assert result.improvement == pytest.approx(62.5)

    # The second prompt must carry the survivors from the first round.
    assert len(provider.prompts) == 2
    assert "mut_x" in provider.prompts[1]
    assert "Mutation feedback" in provider.prompts[1]
    # ...and the first prompt must not.
    assert "Mutation feedback" not in provider.prompts[0]

    # Both rounds' tests survive into the artefact.
    written = out.read_text(encoding="utf-8")
    assert "test_initial" in written
    assert "test_targeted" in written


def test_the_test_file_is_written_before_measuring(tmp_path):
    """mutmut can only score tests it can run, so the file must exist on disk."""
    out = tmp_path / "tests" / "test_generated.py"

    def runner(source_path, tests_dir):
        assert out.exists(), "the merged test file must be written before scoring"
        assert tests_dir.endswith("tests")
        return MutationResult(killed=9, survived=1, survivors=[])

    provider = RecordingProvider([_fenced("test_only")])
    generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py", test_output=out, rounds=2, mutation_runner=runner,
    )
    assert out.exists()


def test_stops_when_target_score_reached(tmp_path):
    provider = RecordingProvider([_fenced("test_initial"), _fenced("test_never")])
    runner = SequenceRunner(
        [MutationResult(killed=9, survived=1, survivors=["mut_a"])]
    )

    result = generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py",
        test_output=tmp_path / "tests" / "t.py",
        rounds=3,
        target_kill_score=0.8,
        mutation_runner=runner,
    )

    assert "target reached" in result.stopped_reason
    assert len(result.rounds) == 1
    assert len(provider.prompts) == 1, "no second round should be requested"


def test_stops_when_nothing_survived(tmp_path):
    """Mutants survived but mutmut reported no ids — re-prompting would be blind.

    A perfect score also stops the loop, but through the target check; this case
    is the one where there is headroom yet nothing to aim at.
    """
    provider = RecordingProvider([_fenced("test_initial")])
    runner = SequenceRunner([MutationResult(killed=2, survived=2, survivors=[])])

    result = generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py",
        test_output=tmp_path / "tests" / "t.py",
        rounds=3,
        mutation_runner=runner,
    )

    assert "no surviving mutants" in result.stopped_reason
    assert len(result.rounds) == 1
    assert result.kill_score_after == pytest.approx(0.5)


def test_perfect_score_stops_via_the_target_check(tmp_path):
    provider = RecordingProvider([_fenced("test_initial")])
    runner = SequenceRunner([MutationResult(killed=5, survived=0, survivors=[])])

    result = generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py",
        test_output=tmp_path / "tests" / "t.py",
        rounds=3,
        mutation_runner=runner,
    )

    assert "target reached" in result.stopped_reason
    assert result.kill_score_after == pytest.approx(1.0)


def test_stops_at_the_round_limit(tmp_path):
    provider = RecordingProvider([_fenced("test_a"), _fenced("test_b")])
    runner = SequenceRunner(
        [
            MutationResult(killed=1, survived=9, survivors=["m1"]),
            MutationResult(killed=2, survived=8, survivors=["m2"]),
        ]
    )

    result = generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py",
        test_output=tmp_path / "tests" / "t.py",
        rounds=2,
        mutation_runner=runner,
    )

    assert "round limit" in result.stopped_reason
    assert len(result.rounds) == 2


def test_mutation_tool_absent_does_not_crash_the_loop(tmp_path):
    provider = RecordingProvider([_fenced("test_initial")])
    runner = SequenceRunner(
        [MutationResult(ok=False, error="mutmut is not installed")]
    )

    result = generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py",
        test_output=tmp_path / "tests" / "t.py",
        rounds=3,
        mutation_runner=runner,
    )

    assert result.kill_score_before is None
    assert result.kill_score_after is None
    assert result.improvement is None
    assert "unavailable" in result.stopped_reason
    assert "mutmut is not installed" in result.stopped_reason
    # The generated tests are still returned even without a score.
    assert result.test_count >= 1


def test_runner_exception_is_reported_not_raised(tmp_path):
    def exploding_runner(source_path, tests_dir):
        raise RuntimeError("mutmut crashed")

    provider = RecordingProvider([_fenced("test_initial")])
    result = generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py",
        test_output=tmp_path / "tests" / "t.py",
        mutation_runner=exploding_runner,
    )
    assert "mutmut crashed" in result.stopped_reason


# ── contracts ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("rounds", [0, -1])
def test_round_count_must_be_positive(tmp_path, rounds):
    with pytest.raises(ValueError):
        generate_with_feedback(
            [_spot()], SOURCE, RecordingProvider([]),
            source_path="src/mod.py",
            test_output=tmp_path / "t.py",
            rounds=rounds,
        )


def test_provider_is_required(tmp_path):
    with pytest.raises(ValueError):
        generate_with_feedback(
            [_spot()], SOURCE, None,
            source_path="src/mod.py",
            test_output=tmp_path / "t.py",
        )


def test_summary_reports_the_gain(tmp_path):
    provider = RecordingProvider([_fenced("test_a"), _fenced("test_b")])
    runner = SequenceRunner(
        [
            MutationResult(killed=1, survived=3, survivors=["m1"]),
            MutationResult(killed=3, survived=1, survivors=["m2"]),
        ]
    )
    result = generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py",
        test_output=tmp_path / "tests" / "t.py",
        rounds=2,
        mutation_runner=runner,
    )
    text = result.summary()
    assert "25.0% -> 75.0%" in text
    assert "+50.0 pp" in text


def test_to_dict_is_json_ready(tmp_path):
    import json

    provider = RecordingProvider([_fenced("test_a")])
    runner = SequenceRunner([MutationResult(killed=4, survived=1, survivors=["m"])])
    result = generate_with_feedback(
        [_spot()], SOURCE, provider,
        source_path="src/mod.py",
        test_output=tmp_path / "tests" / "t.py",
        mutation_runner=runner,
    )
    payload = json.loads(json.dumps(result.to_dict()))
    assert payload["rounds"][0]["kill_score"] == 0.8


# ── prompt construction ─────────────────────────────────────────────────────


def test_survivor_context_lists_the_mutants():
    context = build_survivor_context(["mut_a", "mut_b"], "def test_x(): pass")
    assert "mut_a" in context
    assert "mut_b" in context
    assert "SURVIVED" in context
    # The existing suite is included so the model extends instead of repeating.
    assert "def test_x(): pass" in context


def test_survivor_context_truncates_a_huge_list():
    survivors = [f"mut_{i}" for i in range(50)]
    context = build_survivor_context(survivors, "", max_survivors=5)
    assert "mut_4" in context
    assert "mut_49" not in context
    assert "and 45 more" in context
