"""feedback.py — mutation-guided test generation.

The mutation score used to be a verdict printed *after* generation: you learned
how strong the tests were, then the process stopped. MuTAP (Dakhel et al., 2023)
showed the stronger loop: surviving mutants describe precisely which behaviours
the tests failed to pin down, so feeding them back into the next prompt targets
the gap instead of regenerating blind.

``generate_with_feedback`` runs that loop and reports the kill score before and
after, so the improvement is a measurement rather than a claim. It stops early
when the target is reached, when nothing survived, or when the mutation tool is
unavailable — and says which.

The generated test file is written to ``test_output`` because mutmut needs it on
disk to be able to run it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from lmtrust.generate import _merge_imports, generate_tests
from lmtrust.map import BlindSpot
from lmtrust.measure import MutationResult, measure_mutations
from lmtrust.profile import LanguageProfile

# Above this share of killed mutants the loop has done its job.
DEFAULT_TARGET_KILL_SCORE = 0.8


# ─── Data structures ──────────────────────────────────────────────────────────


@dataclass
class FeedbackRound:
    """One generation round and the mutation score it produced."""

    round_index: int
    added_tests: int
    total_tests: int
    kill_score: float | None
    survivors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "round": self.round_index,
            "added_tests": self.added_tests,
            "total_tests": self.total_tests,
            "kill_score": round(self.kill_score, 4) if self.kill_score is not None else None,
            "survivors": self.survivors,
        }


@dataclass
class FeedbackResult:
    """Outcome of the whole generate → measure → re-prompt loop."""

    code: str
    test_output: str
    rounds: list[FeedbackRound] = field(default_factory=list)
    kill_score_before: float | None = None
    kill_score_after: float | None = None
    survivors_before: list[str] = field(default_factory=list)
    survivors_after: list[str] = field(default_factory=list)
    stopped_reason: str = ""

    @property
    def test_count(self) -> int:
        return self.rounds[-1].total_tests if self.rounds else 0

    @property
    def improvement(self) -> float | None:
        """Kill-score gain across the loop, in percentage points."""
        if self.kill_score_before is None or self.kill_score_after is None:
            return None
        return (self.kill_score_after - self.kill_score_before) * 100

    def summary(self) -> str:
        before = self.kill_score_before
        after = self.kill_score_after
        if before is None or after is None:
            return (
                f"{self.test_count} test(s) generated; mutation score not measured "
                f"({self.stopped_reason})"
            )
        gain = (after - before) * 100
        sign = "+" if gain >= 0 else ""
        return (
            f"{self.test_count} test(s) over {len(self.rounds)} round(s); "
            f"mutation score {before * 100:.1f}% -> {after * 100:.1f}% "
            f"({sign}{gain:.1f} pp); stopped: {self.stopped_reason}"
        )

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "test_output": self.test_output,
            "test_count": self.test_count,
            "rounds": [r.to_dict() for r in self.rounds],
            "kill_score_before": (
                round(self.kill_score_before, 4)
                if self.kill_score_before is not None
                else None
            ),
            "kill_score_after": (
                round(self.kill_score_after, 4)
                if self.kill_score_after is not None
                else None
            ),
            "improvement_points": (
                round(self.improvement, 2) if self.improvement is not None else None
            ),
            "survivors_before": self.survivors_before,
            "survivors_after": self.survivors_after,
            "stopped_reason": self.stopped_reason,
        }


# ─── Prompt construction ──────────────────────────────────────────────────────


def build_survivor_context(
    survivors: list[str],
    existing_code: str,
    max_survivors: int = 25,
) -> str:
    """Describe surviving mutants so the next round can target them.

    The existing test code is included so the model extends the suite instead of
    regenerating what it already wrote.
    """
    listed = survivors[:max_survivors]
    more = (
        f"\n(... and {len(survivors) - max_survivors} more)"
        if len(survivors) > max_survivors
        else ""
    )
    survivor_block = "\n".join(f"  - {name}" for name in listed)

    return (
        "## Mutation feedback from the previous round\n\n"
        "Your tests were run under mutation testing. The following mutants\n"
        "SURVIVED, which means the suite never observed the behaviour they changed:\n\n"
        f"{survivor_block}{more}\n\n"
        "Write ADDITIONAL tests that kill these mutants. Requirements:\n"
        "1. Target only the behaviours listed above; do not repeat existing tests.\n"
        "2. Each test must assert on the specific value the mutant would change.\n"
        "3. Keep the same marker conventions as before.\n\n"
        "Existing tests (do not duplicate these):\n"
        f"```python\n{existing_code}\n```"
    )


# ─── The loop ─────────────────────────────────────────────────────────────────


def _default_runner(source_path: str, tests_dir: str) -> MutationResult:
    return measure_mutations(source_path, tests_dir)


def generate_with_feedback(
    blind_spots: list[BlindSpot],
    source_code: str,
    provider,
    source_path: str | Path,
    test_output: str | Path,
    rounds: int = 2,
    target_kill_score: float = DEFAULT_TARGET_KILL_SCORE,
    source_filename: str = "source.py",
    module_import: str = "",
    profile: LanguageProfile | None = None,
    mutation_runner: Callable[[str, str], MutationResult] | None = None,
) -> FeedbackResult:
    """Generate tests, measure mutation score, and re-prompt with the survivors.

    Args:
        blind_spots: Uncovered blind spots to generate for.
        source_code: The module under test.
        provider: An :class:`lmtrust.analyze.LLMProvider`.
        source_path: Module passed to the mutation runner.
        test_output: Where the merged test file is written. mutmut runs the
            tests from this file's directory, so it becomes the artefact.
        rounds: Maximum generation rounds, including the first.
        target_kill_score: Stop early once the kill score reaches this.
        source_filename: Filename for prompt context.
        module_import: Exact import line the tests should use.
        profile: Optional language profile.
        mutation_runner: Injectable replacement for :func:`measure_mutations`,
            called as ``runner(source_path, tests_dir)``. Tests use this; a real
            run reports an unavailable tool instead of raising.

    Returns:
        A :class:`FeedbackResult` carrying every round and the score gain.
    """
    if rounds < 1:
        raise ValueError(f"rounds must be at least 1, got {rounds}")
    if provider is None:
        raise ValueError("provider is required for generate_with_feedback()")

    runner = mutation_runner or _default_runner
    output_path = Path(test_output)
    blocks: list[str] = []
    history: list[FeedbackRound] = []
    kill_before: float | None = None
    survivors_before: list[str] = []
    survivors_after: list[str] = []
    stopped_reason = "round limit"
    merged = ""
    total_tests = 0

    for round_index in range(rounds):
        extra_context = ""
        if round_index > 0:
            extra_context = build_survivor_context(survivors_after, merged)

        generated = generate_tests(
            blind_spots,
            source_code,
            provider,
            source_filename=source_filename,
            module_import=module_import,
            profile=profile,
            extra_context=extra_context,
        )
        blocks.append(generated.code)
        merged = _merge_imports(blocks)
        added = max(0, generated.test_count)
        total_tests += added

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(merged, encoding="utf-8")

        try:
            mutation = runner(str(source_path), str(output_path.parent))
        except (RuntimeError, OSError) as exc:
            mutation = MutationResult(ok=False, error=str(exc)[:400])

        if not mutation.ok:
            history.append(
                FeedbackRound(round_index, added, total_tests, None, [])
            )
            stopped_reason = f"mutation score unavailable: {mutation.error}"
            break

        score = mutation.kill_score
        survivors_after = list(mutation.survivors)
        history.append(
            FeedbackRound(round_index, added, total_tests, score, list(survivors_after))
        )

        if round_index == 0:
            kill_before = score
            survivors_before = list(survivors_after)

        if score >= target_kill_score:
            stopped_reason = f"target reached ({score * 100:.1f}% >= {target_kill_score * 100:.1f}%)"
            break
        if not survivors_after:
            stopped_reason = "no surviving mutants reported"
            break
        if round_index == rounds - 1:
            stopped_reason = f"round limit ({rounds})"
            break

    return FeedbackResult(
        code=merged,
        test_output=str(output_path),
        rounds=history,
        kill_score_before=kill_before,
        kill_score_after=history[-1].kill_score if history else None,
        survivors_before=survivors_before,
        survivors_after=survivors_after,
        stopped_reason=stopped_reason,
    )
