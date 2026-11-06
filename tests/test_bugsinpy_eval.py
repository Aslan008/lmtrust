"""test_bugsinpy_eval.py — the instrument must be right before the verdict is read.

A measurement that reports 0% for everything is only believable if the parser
that defines "the bug is on this line" is demonstrably correct. These tests pin
the patch parser against a hand-verified diff.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "benchmarks" / "bugsinpy_eval.py"

pytestmark = pytest.mark.skipif(
    not SCRIPT.exists(), reason="bugsinpy_eval.py is not present"
)


def _load():
    name = "bugsinpy_eval_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # `@dataclass` resolves annotations through sys.modules[cls.__module__], so
    # the module has to be registered before it is executed.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod():
    return _load()


# The real shape of a BugsInPy patch, trimmed to what matters.
SAMPLE = """\
diff --git a/pkg/a.py b/pkg/a.py
index 1111111..2222222 100644
--- a/pkg/a.py
+++ b/pkg/a.py
@@ -8,6 +8,7 @@ import sys
 import os

 VALUE = 1
+EXTRA = 2

 def f():
     return VALUE
diff --git a/pkg/b.py b/pkg/b.py
index 3333333..4444444 100644
--- a/pkg/b.py
+++ b/pkg/b.py
@@ -84,7 +86,7 @@ def get_source():
     # comment
     # another comment
     if isinstance(source[0], bytes):
-        encoding = 'ascii'
+        encoding = 'utf-8'
     for line in source[:2]:
         pass
diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1,2 +1,2 @@
-old
+new
"""


def test_removed_lines_are_marked_as_touched(mod):
    touched = mod.parse_patch(SAMPLE)
    # `encoding = 'ascii'` sits on old line 87: hunk starts at 84, two comment
    # lines and the isinstance line precede it.
    assert 87 in touched["pkg/b.py"]


def test_context_lines_are_not_marked_as_touched(mod):
    touched = mod.parse_patch(SAMPLE)
    assert 84 not in touched["pkg/b.py"], "a context line is not the fix"
    assert 85 not in touched["pkg/b.py"]


def test_insertion_point_is_marked_when_the_hunk_only_adds(mod):
    touched = mod.parse_patch(SAMPLE)
    # `+EXTRA = 2` only adds; the position it lands at must still be reported.
    assert 8 in touched["pkg/a.py"]


def test_every_patched_file_is_present(mod):
    touched = mod.parse_patch(SAMPLE)
    assert set(touched) == {"pkg/a.py", "pkg/b.py", "README.md"}


def test_parse_info_reads_quoted_values(mod):
    info = mod.parse_info(
        'python_version="3.8.1"\n'
        'buggy_commit_id="e21a31162f4c54be693d8ca8260e42393b39abd3"\n'
        'fixed_commit_id="56f22f8ffe1c6b2be4d2cf3ad1987fdb66113da2"\n'
    )
    assert info["buggy_commit_id"] == "e21a31162f4c54be693d8ca8260e42393b39abd3"
    assert info["python_version"] == "3.8.1"


def test_empty_patch_yields_no_files(mod):
    assert mod.parse_patch("") == {}


def test_bug_result_serialises(mod):
    result = mod.BugResult(project="p", bug_id="1", exact_hits=1)
    payload = result.to_dict()
    assert payload["localised"] is True
    assert payload["project"] == "p"


def test_a_finding_on_the_touched_line_counts_as_localised(mod, tmp_path):
    """End-to-end on a synthetic bug: the hit path must actually work.

    Without this, a 0% result could just mean the comparison never fires.
    """
    # The fix replaces the mutable default on line 1, which is exactly where the
    # rule reports the defect — so this pair must produce a hit.
    patch = (
        "diff --git a/mod.py b/mod.py\n"
        "--- a/mod.py\n"
        "+++ b/mod.py\n"
        "@@ -1,2 +1,2 @@\n"
        "-def f(x=[]):\n"
        "+def f(x=None):\n"
        "     return x\n"
    )
    touched = mod.parse_patch(patch)
    assert touched["mod.py"] == {1}

    source = "def f(x=[]):\n    return x\n"
    findings = mod.heuristic_audit(source, "mod.py")
    lines = {f.line for f in findings}
    assert lines & touched["mod.py"], "the mutable-default finding must hit line 1"


def test_parse_model_response_extracts_assumptions_and_invariants(mod):
    raw = """
    ```json
    {
      "assumptions": [
        {
          "type": "non_zero",
          "function": "divide",
          "line": 42,
          "description": "b != 0",
          "violation": "b == 0",
          "suggested_layer": "L4",
          "suggested_direction": "D1",
          "severity": "HIGH"
        }
      ],
      "invariants": [
        {
          "description": "result >= 0",
          "function": "divide",
          "line": 43,
          "suggested_layer": "L3",
          "suggested_direction": "D10"
        }
      ]
    }
    ```
    """
    assumptions, invariants = mod._parse_response(raw)
    assert len(assumptions) == 1
    assert assumptions[0].line == 42
    assert assumptions[0].function == "divide"
    assert assumptions[0].severity == "HIGH"
    assert len(invariants) == 1
    assert invariants[0].line == 43
    assert invariants[0].function == "divide"


def test_analyze_cache_save_and_load(mod, tmp_path):
    cache_dir = tmp_path / "cache"
    assumptions = [
        mod.Assumption(
            type="range",
            function="calc",
            line=10,
            description="x > 0",
            violation="x <= 0",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )
    ]
    invariants = [
        mod.Invariant(
            description="ret >= 0",
            function="calc",
            line=12,
            suggested_layer="L3",
            suggested_direction="D10",
        )
    ]
    mod.save_cached_analysis(cache_dir, "pkg/calc.py", "abc1234", assumptions, invariants)

    cached = mod.load_cached_analysis(cache_dir, "pkg/calc.py", "abc1234")
    assert cached is not None
    loaded_assumptions, loaded_invariants = cached
    assert len(loaded_assumptions) == 1
    assert loaded_assumptions[0].line == 10
    assert loaded_assumptions[0].description == "x > 0"
    assert len(loaded_invariants) == 1
    assert loaded_invariants[0].line == 12


def test_analyze_source_with_cache_avoids_repeated_llm_calls(mod, tmp_path):
    class MockProvider:
        def __init__(self):
            self.calls = 0

        def complete(self, system_prompt: str, user_prompt: str) -> str:
            self.calls += 1
            return '{"assumptions": [{"line": 15, "function": "f", "severity": "MEDIUM"}], "invariants": []}'

    cache_dir = tmp_path / "cache"
    provider = MockProvider()

    res1 = mod.analyze_source_with_cache("def f(): pass", "a.py", "c1", provider, cache_dir)
    assert len(res1[0]) == 1
    assert res1[0][0].line == 15
    assert provider.calls == 1

    # Second call for the same (path, commit) must hit cache
    res2 = mod.analyze_source_with_cache("def f(): pass", "a.py", "c1", provider, cache_dir)
    assert len(res2[0]) == 1
    assert res2[0][0].line == 15
    assert provider.calls == 1, "Cache hit must not call provider again"


def test_analyze_source_retries_on_invalid_json(mod, tmp_path):
    class FlakyProvider:
        def __init__(self):
            self.calls = 0

        def complete(self, system_prompt: str, user_prompt: str) -> str:
            self.calls += 1
            if self.calls == 1:
                return "Not valid JSON"
            return '{"assumptions": [{"line": 5, "function": "g"}], "invariants": []}'

    cache_dir = tmp_path / "cache"
    provider = FlakyProvider()
    res = mod.analyze_source_with_cache("def g(): pass", "b.py", "c2", provider, cache_dir)
    assert provider.calls == 2
    assert len(res[0]) == 1
    assert res[0][0].line == 5

    # If it fails twice, it raises AnalyzeError
    class BrokenProvider:
        def complete(self, system_prompt: str, user_prompt: str) -> str:
            return "Broken JSON"

    with pytest.raises(mod.AnalyzeError):
        mod.analyze_source_with_cache("def g(): pass", "b.py", "c3", BrokenProvider(), cache_dir)
