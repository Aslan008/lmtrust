"""_source.py — tiny helpers for reading Python source on Windows.

A UTF-8 byte-order mark is invisible and extremely common on Windows: Notepad,
PowerShell's ``Set-Content`` and several editors write one by default. Python's
text reader keeps it, and ``ast.parse`` then fails with "invalid non-printable
character U+FEFF".

The effect was not cosmetic. Before this module:

  * ``audit`` reported every BOM file as "File does not parse" — a HIGH-severity
    false positive on ordinary, correct code;
  * mutation testing found zero mutants and reported a 0.0% kill score, which
    reads as "your tests are terrible" rather than "nothing was measured".

Reading with ``utf-8-sig`` and stripping a leading mark before parsing makes both
behave the same way they do on a BOM-less file.
"""

from __future__ import annotations

from pathlib import Path

BOM = "\ufeff"

# Read as UTF-8 and drop a BOM if present. `utf-8-sig` also reads plain UTF-8,
# so this is safe for files that have no mark.
SOURCE_ENCODING = "utf-8-sig"


def strip_bom(source: str) -> str:
    """Remove a leading UTF-8 byte-order mark from *source*, if there is one."""
    if source.startswith(BOM):
        return source[len(BOM) :]
    return source


def read_source(path: str | Path) -> str:
    """Read a source file as text, without a byte-order mark."""
    return strip_bom(Path(path).read_text(encoding=SOURCE_ENCODING))
