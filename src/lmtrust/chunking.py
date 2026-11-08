"""chunking.py — split a large module so generation does not degrade with size.

"Test Wars" (arXiv 2501.10200) measured that LLM-based test generation degrades
faster than search-based or symbolic methods as the class under test grows, and
is especially sensitive to its size. Chunking is the cheap mitigation: send the
model one cluster of functions at a time plus the module header, then merge.

A class is kept whole on purpose — splitting a class across chunks would break
the very relationships the tests are meant to exercise, and would hand the model
methods whose `self` state it never sees.

Nothing here calls a model, so the chunking itself is fully testable offline.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from lmtrust._source import strip_bom
from lmtrust.generate import GeneratedTests, _merge_imports, generate_tests
from lmtrust.map import BlindSpot
from lmtrust.profile import LanguageProfile

# A file below this size is sent whole: chunking it would only fragment context.
DEFAULT_MAX_CHUNK_LINES = 120
DEFAULT_MAX_CHUNK_FUNCTIONS = 8


@dataclass
class Chunk:
    """One generation unit: the module header plus a cluster of definitions."""

    index: int
    name: str
    source: str
    functions: list[str] = field(default_factory=list)
    lines: int = 0

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "name": self.name,
            "functions": self.functions,
            "lines": self.lines,
        }


@dataclass
class ChunkedGeneration:
    """Generated tests plus the chunk plan they came from."""

    tests: GeneratedTests
    chunks: list[Chunk] = field(default_factory=list)

    @property
    def chunk_count(self) -> int:
        return len(self.chunks)

    def summary(self) -> str:
        return (
            f"{self.tests.test_count} test(s) from {self.chunk_count} chunk(s) "
            f"of at most {max((c.lines for c in self.chunks), default=0)} lines"
        )

    def to_dict(self) -> dict:
        payload = self.tests.to_dict()
        payload["chunks"] = [c.to_dict() for c in self.chunks]
        return payload


def _lines(text: str) -> int:
    return text.count("\n") + 1 if text else 0


def split_source(
    source: str,
    filename: str = "<unknown>",
    max_chunk_lines: int = DEFAULT_MAX_CHUNK_LINES,
    max_chunk_functions: int = DEFAULT_MAX_CHUNK_FUNCTIONS,
) -> list[Chunk]:
    """Split *source* into header + function clusters.

    Returns a single chunk when the file is small enough, so callers can always
    treat the result uniformly. An unparseable file is also returned as one
    chunk — chunking cannot improve on source the tool cannot read.

    Raises:
        ValueError: when *max_chunk_lines* or *max_chunk_functions* is not positive.
            Both are caller mistakes rather than source problems, so they are not
            folded into the empty-chunk result above.
    """
    if not source or not source.strip():
        return []
    if max_chunk_lines <= 0:
        raise ValueError(f"max_chunk_lines must be positive, got {max_chunk_lines}")
    if max_chunk_functions <= 0:
        raise ValueError(
            f"max_chunk_functions must be positive, got {max_chunk_functions}"
        )

    source = strip_bom(source)
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError:
        return [
            Chunk(
                index=0,
                name="<unparsed>",
                source=source,
                functions=[],
                lines=_lines(source),
            )
        ]

    header_parts: list[str] = []
    units: list[tuple[str, int, str]] = []

    for node in tree.body:
        segment = ast.get_source_segment(source, node)
        if segment is None:  # pragma: no cover - defensive
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            units.append((node.name, _lines(segment), segment))
        elif isinstance(node, ast.ClassDef):
            methods = [
                child.name
                for child in node.body
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            label = f"{node.name}({', '.join(methods)})" if methods else node.name
            # The whole class is one unit: its methods share `self`.
            units.append((label, _lines(segment), segment))
        else:
            header_parts.append(segment)

    header = "\n\n".join(header_parts)
    header_lines = _lines(header)
    total_lines = _lines(source)

    # Both budgets must be satisfied to skip chunking: a short file with many
    # tiny functions still needs splitting when the caller capped the function
    # count. A single unit (one big class) is never split regardless.
    fits_whole = (
        total_lines <= max_chunk_lines and len(units) <= max_chunk_functions
    )
    if len(units) <= 1 or fits_whole:
        return [
            Chunk(
                index=0,
                name="<whole module>",
                source=source,
                functions=[name for name, _, _ in units],
                lines=total_lines,
            )
        ]

    groups: list[list[tuple[str, int, str]]] = []
    current: list[tuple[str, int, str]] = []
    current_lines = header_lines

    for unit in units:
        too_many = len(current) >= max_chunk_functions
        too_long = bool(current) and current_lines + unit[1] > max_chunk_lines
        if too_many or too_long:
            groups.append(current)
            current = []
            current_lines = header_lines
        current.append(unit)
        current_lines += unit[1]
    if current:
        groups.append(current)

    chunks: list[Chunk] = []
    for index, group in enumerate(groups):
        body = "\n\n".join(code for _, _, code in group)
        combined = f"{header}\n\n{body}".strip() if header else body
        chunks.append(
            Chunk(
                index=index,
                name=", ".join(name for name, _, _ in group),
                source=combined,
                functions=[name for name, _, _ in group],
                lines=_lines(combined),
            )
        )
    return chunks


def _spots_for_chunk(blind_spots: list[BlindSpot], chunk: Chunk) -> list[BlindSpot]:
    """Blind spots whose function belongs to this chunk.

    Falls back to the full set when nothing matches by name, so a chunk is never
    silently skipped just because the analysis attributed a spot differently.
    """
    if not chunk.functions:
        return blind_spots
    selected = [
        spot
        for spot in blind_spots
        if _belongs(getattr(spot.assumption, "function", ""), chunk.functions)
    ]
    return selected or blind_spots


def _belongs(function: str, labels: list[str]) -> bool:
    """Whether a spot's function belongs to a chunk described by *labels*.

    A class is one chunk labelled ``Machine(start, stop)``, while the analysis names
    its spots ``Machine.start``. Plain equality never matched, so the fallback
    below handed *every* blind spot to *every* chunk — including chunks of unrelated
    module-level functions.
    """
    for label in labels:
        if function == label:
            return True
        if not (label.endswith(")") and "(" in label):
            continue
        class_name, methods = label.split("(", 1)
        method_names = {name.strip() for name in methods[:-1].split(",")}
        owner, _, short = function.rpartition(".")
        if short in method_names and owner in ("", class_name):
            return True
    return False


def generate_chunked(
    blind_spots: list[BlindSpot],
    source_code: str,
    provider,
    source_filename: str = "source.py",
    module_import: str = "",
    profile: LanguageProfile | None = None,
    max_chunk_lines: int = DEFAULT_MAX_CHUNK_LINES,
    max_chunk_functions: int = DEFAULT_MAX_CHUNK_FUNCTIONS,
    extra_context: str = "",
) -> ChunkedGeneration:
    """Generate tests per chunk and merge them into one test file.

    This keeps each request inside the model's comfortable working set, which is
    where the size sensitivity described in Test Wars bites.
    """
    chunks = split_source(
        source_code,
        filename=source_filename,
        max_chunk_lines=max_chunk_lines,
        max_chunk_functions=max_chunk_functions,
    )
    if not chunks:
        empty = GeneratedTests(
            code="# Nothing to generate: the source is empty.\n",
            test_count=0,
            blind_spots_covered=0,
            markers=[],
        )
        return ChunkedGeneration(tests=empty, chunks=[])

    blocks: list[str] = []
    total_tests = 0
    covered = 0
    markers: list[tuple[str, str]] = []

    for chunk in chunks:
        generated = generate_tests(
            _spots_for_chunk(blind_spots, chunk),
            chunk.source,
            provider,
            source_filename=f"{source_filename}#chunk{chunk.index}",
            module_import=module_import,
            profile=profile,
            extra_context=extra_context,
        )
        blocks.append(generated.code)
        total_tests += generated.test_count
        covered += generated.blind_spots_covered
        for marker in generated.markers:
            if marker not in markers:
                markers.append(marker)

    merged = GeneratedTests(
        code=_merge_imports(blocks),
        test_count=total_tests,
        blind_spots_covered=covered,
        markers=markers,
    )
    return ChunkedGeneration(tests=merged, chunks=chunks)
