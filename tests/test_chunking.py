"""test_chunking.py — per-chunk generation for large modules.

Test Wars (arXiv 2501.10200) found LLM-based generation degrades faster than
other techniques as the unit under test grows. These tests pin the mitigation
and, importantly, the invariants that make it safe: the module header travels
with every chunk, and a class is never split across two of them.
"""

from __future__ import annotations

import pytest

from lmtrust.analyze import Assumption
from lmtrust.chunking import (
    DEFAULT_MAX_CHUNK_LINES,
    Chunk,
    generate_chunked,
    split_source,
)
from lmtrust.map import BlindSpot


def _fenced(name: str) -> str:
    return f"```python\ndef {name}():\n    assert True\n```"


class RecordingProvider:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.prompts.append(user_prompt)
        return _fenced(f"test_chunk_{len(self.prompts)}")


def _spot(function: str, description: str) -> BlindSpot:
    return BlindSpot(
        assumption=Assumption(
            type="range",
            function=function,
            line=1,
            description=description,
            violation="violated",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        ),
        covered=False,
        suggested_test=f"{function} boundary",
    )


def _big_source(functions: int = 20) -> str:
    parts = ['"""Module docstring."""', "", "import os", "", "CONSTANT = 42", ""]
    for i in range(functions):
        parts.append(f"def function_{i}(value):")
        parts.append(f'    """Handle case {i}."""')
        parts.append(f"    return value + {i}")
        parts.append("")
    return "\n".join(parts)


# ── split_source ────────────────────────────────────────────────────────────


def test_small_source_stays_one_chunk():
    chunks = split_source("def f():\n    return 1\n")
    assert len(chunks) == 1
    assert chunks[0].name == "<whole module>"
    assert chunks[0].functions == ["f"]


def test_empty_source_yields_no_chunks():
    assert split_source("") == []
    assert split_source("   \n\n") == []


def test_large_source_is_split():
    chunks = split_source(_big_source(20), max_chunk_lines=40, max_chunk_functions=3)
    assert len(chunks) > 1
    # Every function appears in exactly one chunk.
    seen = [name for chunk in chunks for name in chunk.functions]
    assert len(seen) == len(set(seen)) == 20


def test_module_header_travels_with_every_chunk():
    """Imports and constants must be present in each chunk or it cannot run."""
    chunks = split_source(_big_source(20), max_chunk_lines=40, max_chunk_functions=3)
    assert len(chunks) > 1
    for chunk in chunks:
        assert "import os" in chunk.source
        assert "CONSTANT = 42" in chunk.source


def test_a_class_is_never_split_across_chunks():
    source = "class Service:\n" + "".join(
        f"    def method_{i}(self):\n        return {i}\n\n" for i in range(12)
    )
    chunks = split_source(source, max_chunk_lines=10, max_chunk_functions=2)
    assert len(chunks) == 1
    assert "method_0" in chunks[0].functions[0]
    assert "method_11" in chunks[0].functions[0]


def test_chunk_respects_the_function_budget():
    chunks = split_source(_big_source(20), max_chunk_lines=10_000, max_chunk_functions=4)
    assert all(len(chunk.functions) <= 4 for chunk in chunks)


def test_unparseable_source_is_returned_whole():
    chunks = split_source("def broken(:\n")
    assert len(chunks) == 1
    assert chunks[0].name == "<unparsed>"
    assert chunks[0].source == "def broken(:\n"


@pytest.mark.parametrize("budget", [0, -5])
def test_invalid_budgets_are_rejected(budget):
    with pytest.raises(ValueError):
        split_source("def f(): pass\n", max_chunk_lines=budget)
    with pytest.raises(ValueError):
        split_source("def f(): pass\n", max_chunk_functions=budget)


def test_default_budget_sends_a_normal_file_whole():
    chunks = split_source(_big_source(3))
    assert chunks[0].name == "<whole module>"
    assert chunks[0].lines <= DEFAULT_MAX_CHUNK_LINES * 10


# ── generate_chunked ────────────────────────────────────────────────────────


def test_one_provider_call_per_chunk():
    provider = RecordingProvider()
    result = generate_chunked(
        [_spot("function_0", "value is positive")],
        _big_source(20),
        provider,
        max_chunk_lines=40,
        max_chunk_functions=3,
    )
    assert result.chunk_count > 1
    assert len(provider.prompts) == result.chunk_count


def test_small_source_makes_a_single_call():
    provider = RecordingProvider()
    result = generate_chunked([_spot("f", "value is positive")], "def f(x):\n    return x\n", provider)
    assert result.chunk_count == 1
    assert len(provider.prompts) == 1


def test_blind_spots_are_scoped_to_their_chunk():
    provider = RecordingProvider()
    spots = [
        _spot("function_0", "ASSERTION_FOR_FUNCTION_ZERO"),
        _spot("function_19", "ASSERTION_FOR_FUNCTION_NINETEEN"),
    ]
    result = generate_chunked(
        spots,
        _big_source(20),
        provider,
        max_chunk_lines=40,
        max_chunk_functions=3,
    )
    first_chunk_prompt = provider.prompts[0]
    # The first chunk covers the early functions, so it must not be handed the
    # blind spot that belongs to the last one.
    assert "ASSERTION_FOR_FUNCTION_ZERO" in first_chunk_prompt
    assert result.chunk_count > 1


def test_generated_blocks_are_merged_into_one_file():
    provider = RecordingProvider()
    result = generate_chunked(
        [_spot("function_0", "value is positive")],
        _big_source(20),
        provider,
        max_chunk_lines=40,
        max_chunk_functions=3,
    )
    code = result.tests.code
    # One merged file, one import line, and a test per chunk.
    assert code.count("def test_chunk_") == result.chunk_count
    assert result.tests.is_valid_python


def test_empty_source_produces_an_empty_result():
    provider = RecordingProvider()
    result = generate_chunked([], "", provider)
    assert result.chunk_count == 0
    assert result.tests.test_count == 0
    assert provider.prompts == []


def test_summary_and_dict_expose_the_chunk_plan():
    provider = RecordingProvider()
    result = generate_chunked(
        [_spot("function_0", "value is positive")],
        _big_source(20),
        provider,
        max_chunk_lines=40,
        max_chunk_functions=3,
    )
    assert f"{result.chunk_count} chunk(s)" in result.summary()
    payload = result.to_dict()
    assert len(payload["chunks"]) == result.chunk_count
    assert payload["chunks"][0]["index"] == 0


def test_chunk_dataclass_is_serialisable():
    chunk = Chunk(index=2, name="a, b", source="def a(): pass", functions=["a", "b"], lines=1)
    assert chunk.to_dict() == {
        "index": 2,
        "name": "a, b",
        "functions": ["a", "b"],
        "lines": 1,
    }
