"""test_expectations.py — the project as a source of expected behaviour.

Provenance: the 2x2 differential experiment showed the generator's problem is not
test shape but the expectation itself. After the prompt was rewritten to demand an
oracle, 16 of 29 tests still failed on the *correct* code — the model wrote an
assertion and guessed its expected value wrong. These tests pin the collection of
material the project already states: docstrings and passing tests.
"""

from __future__ import annotations

from lmtrust.expectations import (
    Expectations,
    collect_expectations,
    expectations_from_paths,
)

SOURCE = '''"""Module: arithmetic helpers."""


class Calculator:
    """Adds things."""

    def add(self, a: int, b: int) -> int:
        """Return the sum of a and b."""
        return a + b


def divide(a: float, b: float) -> float:
    """Return a / b.

    Raise ValueError when b is zero.
    """
    if b == 0:
        raise ValueError("b must be non-zero")
    return a / b
'''

TESTS = {
    "tests/test_math.py": '''import pytest
from m import divide


def test_divide_by_zero_raises():
    with pytest.raises(ValueError):
        divide(1, 0)


def test_divide_works():
    assert divide(4, 2) == 2.0


def test_something_unrelated():
    assert 1 == 1
''',
}


# ── what gets collected ────────────────────────────────────────────────────


def test_signatures_keep_annotations():
    found = collect_expectations(SOURCE, filename="m.py")
    assert "def divide(a: float, b: float) -> float" in found.signatures
    assert "def add(self, a: int, b: int) -> int" in found.signatures


def test_function_docstrings_are_captured():
    found = collect_expectations(SOURCE, filename="m.py")
    assert any("Return a / b" in doc for doc in found.docstrings)
    assert any("Return the sum of a and b" in doc for doc in found.docstrings)


def test_class_and_module_docstrings_are_captured():
    found = collect_expectations(SOURCE, filename="m.py")
    joined = "\n".join(found.docstrings)
    assert "Adds things" in joined
    assert "arithmetic helpers" in joined


def test_existing_tests_that_use_the_function_are_collected():
    found = collect_expectations(SOURCE, TESTS, filename="m.py")
    names = [name for name, _ in found.existing_tests]
    assert "test_divide_by_zero_raises" in names
    assert "test_divide_works" in names


def test_unrelated_tests_are_not_collected():
    found = collect_expectations(SOURCE, TESTS, filename="m.py")
    names = [name for name, _ in found.existing_tests]
    assert "test_something_unrelated" not in names


def test_collected_test_keeps_its_body():
    found = collect_expectations(SOURCE, TESTS, filename="m.py")
    body = next(src for name, src in found.existing_tests if name == "test_divide_works")
    assert "divide(4, 2) == 2.0" in body


def test_max_tests_caps_the_material():
    many = {
        "tests/test_many.py": "\n\n".join(
            f"def test_case_{i}():\n    assert divide(1, 1) == 1.0\n" for i in range(20)
        )
    }
    found = collect_expectations(SOURCE, many, filename="m.py", max_tests=3)
    assert len(found.existing_tests) == 3


# ── the rendered block ─────────────────────────────────────────────────────


def test_block_is_empty_when_there_is_nothing():
    assert Expectations().to_prompt_block() == ""


def test_block_states_that_the_project_outranks_the_guess():
    found = collect_expectations(SOURCE, TESTS, filename="m.py")
    block = found.to_prompt_block()
    assert "What this code is supposed to do" in block
    assert "outranks your own guess" in block


def test_block_contains_docstrings_and_tests():
    found = collect_expectations(SOURCE, TESTS, filename="m.py")
    block = found.to_prompt_block()
    assert "Return a / b" in block
    assert "test_divide_by_zero_raises" in block


def test_block_respects_the_character_budget():
    """The budget bounds the material; the section headers are always present."""
    found = collect_expectations(SOURCE, TESTS, filename="m.py")
    small = found.to_prompt_block(char_limit=80)
    full = found.to_prompt_block()
    assert len(small) < len(full), "a small budget must shorten the block"
    # The docstrings eat the whole budget, so the existing tests never make it in.
    assert "test_divide_works" in full
    assert "test_divide_works" not in small
    assert "What this code is supposed to do" in small, "headers survive"


def test_has_tests_distinguishes_tests_from_docstrings():
    assert collect_expectations(SOURCE, filename="m.py").has_tests is False
    assert collect_expectations(SOURCE, TESTS, filename="m.py").has_tests is True


def test_to_dict_is_json_ready():
    import json

    payload = json.loads(json.dumps(collect_expectations(SOURCE, TESTS, "m.py").to_dict()))
    assert "test_divide_works" in payload["existing_tests"]


# ── robustness ─────────────────────────────────────────────────────────────


def test_unparseable_source_yields_nothing():
    assert collect_expectations("def broken(:\n", filename="m.py").is_empty


def test_unparseable_tests_are_skipped():
    found = collect_expectations(SOURCE, {"tests/bad.py": "def broken(:\n"}, "m.py")
    assert found.existing_tests == []
    assert found.docstrings, "the source docstrings must survive a broken test file"


def test_expectations_from_paths_reads_a_directory(tmp_path):
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_math.py").write_text(TESTS["tests/test_math.py"], encoding="utf-8")

    found = expectations_from_paths(SOURCE, [tests_dir], filename="m.py")

    assert [name for name, _ in found.existing_tests]
    assert "test_divide_by_zero_raises" in [n for n, _ in found.existing_tests]


def test_expectations_from_paths_ignores_non_test_files(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "notes.py").write_text("def test_not_a_test():\n    divide(1, 1)\n", encoding="utf-8")
    assert expectations_from_paths(SOURCE, [docs], filename="m.py").existing_tests == []
