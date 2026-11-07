"""tests/test_source_direct.py — direct tests for the BOM helpers.

Written by following the loop lmtrust exposes without any model:

  1. `lmtrust measure src/lmtrust/_source.py -T tests/ --mutations`
     reported 75% coverage, 20% mutation score, and named four survivors:
     mut_0_23 (BOM), mut_1_27 (SOURCE_ENCODING), mut_3_39, mut_4_33.
  2. `lmtrust scaffold src/lmtrust/_source.py` produced the per-function skeleton.
  3. These tests were written against exactly those survivors.

Each test is designed so that the mutant it targets makes it fail: if `BOM` stops
being the byte-order mark, or `strip_bom` returns None, the assertion breaks.
"""

from __future__ import annotations

import pytest

from lmtrust._source import BOM, SOURCE_ENCODING, read_source, strip_bom

# ── strip_bom: kills mut_0_23 (BOM constant) and mut_4_33 (return -> None) ──


def test_strip_bom_removes_a_leading_mark():
    assert strip_bom(BOM + "abc") == "abc"


def test_strip_bom_leaves_text_without_a_mark_alone():
    assert strip_bom("abc") == "abc"


def test_strip_bom_of_only_a_mark_is_empty():
    assert strip_bom(BOM) == ""


def test_strip_bom_of_empty_text_is_empty():
    assert strip_bom("") == ""


def test_strip_bom_removes_only_the_leading_mark():
    """A mark in the middle is data, not an encoding artefact."""
    assert strip_bom("a" + BOM + "b") == "a" + BOM + "b"


def test_the_bom_constant_is_the_byte_order_mark():
    assert BOM == "\ufeff"
    assert len(BOM) == 1


# ── read_source: kills mut_1_27 (encoding) and mut_3_39 (return -> None) ────


def test_read_source_drops_a_mark_from_the_file(tmp_path):
    path = tmp_path / "marked.py"
    path.write_bytes(b"\xef\xbb\xbfx = 1\n")

    assert read_source(path) == "x = 1\n"


def test_read_source_reads_plain_utf8(tmp_path):
    path = tmp_path / "plain.py"
    path.write_text("x = 1\n", encoding="utf-8")

    assert read_source(path) == "x = 1\n"


def test_read_source_decodes_non_ascii(tmp_path):
    path = tmp_path / "unicode.py"
    path.write_text("# комментарий\n", encoding="utf-8")

    assert read_source(path) == "# комментарий\n"


def test_read_source_accepts_a_string_path(tmp_path):
    path = tmp_path / "plain.py"
    path.write_text("y = 2\n", encoding="utf-8")

    assert read_source(str(path)) == "y = 2\n"


def test_read_source_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_source(tmp_path / "nope.py")


def test_the_source_encoding_tolerates_a_mark():
    """`utf-8-sig` reads plain UTF-8 too, so one constant serves both files."""
    assert SOURCE_ENCODING == "utf-8-sig"
