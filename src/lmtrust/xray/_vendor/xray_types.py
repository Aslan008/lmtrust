# -*- coding: utf-8 -*-
"""Общие структуры статического слоя (используются и анализатором Python, и анализатором C/C++)."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass


@dataclass
class Smell:
    code: str
    sev: str      # info | warn | bad
    msg: str
    fix: str


@dataclass
class Block:
    id: int
    kind: str
    name: str
    start: int
    end: int
    depth: int


class StaticInfo:
    def __init__(self, path, lines, exec_lines, blocks, smells, loop_at):
        self.path = path
        self.lines = lines
        self.exec_lines = exec_lines
        self.blocks = blocks
        self.smells = smells
        self.loop_at = loop_at
        self.line_blocks: dict[int, list[int]] = defaultdict(list)
        for b in sorted(blocks, key=lambda b: -b.depth):   # сначала самые вложенные
            for ln in range(b.start, b.end + 1):
                self.line_blocks[ln].append(b.id)
