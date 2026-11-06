"""tests/test_scaffold.py — dogfood tests for scaffold.py."""

import ast
import os

import pytest

from lmtrust.scaffold import (
    FunctionInfo,
    ScaffoldResult,
    extract_functions,
    auto_detect_layers,
    scaffold_tests,
    _detect_stateful_classes,
    _detect_file_io,
    _detect_pure_functions,
    _generate_skeleton,
)


# ── extract_functions ────────────────────────────────────────────────────────


class TestExtractFunctions:
    def test_extracts_top_level_function(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        names = [f.name for f in funcs]
        assert "calculate_damage" in names

    def test_extracts_methods(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        enemy_methods = [f for f in funcs if f.class_name == "Enemy"]
        assert any(f.name == "take_damage" for f in enemy_methods)
        assert all(f.is_method for f in enemy_methods)

    def test_excludes_self_from_params(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        take_damage = next(f for f in funcs if f.name == "take_damage")
        assert "self" not in take_damage.params
        assert "damage" in take_damage.params

    def test_extracts_params_for_pure_function(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        calc = next(f for f in funcs if f.name == "calculate_damage")
        assert calc.params == ["base", "armor", "crit_multiplier"]
        assert calc.is_method is False

    def test_empty_source(self):
        funcs = extract_functions("")
        assert funcs == []

    def test_function_with_no_params(self):
        source = "def get_count():\n    return 42\n"
        funcs = extract_functions(source)
        assert len(funcs) == 1
        assert funcs[0].params == []


# ── AST heuristics ───────────────────────────────────────────────────────────


class TestDetectStatefulClasses:
    def test_detects_self_assignment(self, sample_source_module):
        tree = ast.parse(sample_source_module)
        assert _detect_stateful_classes(tree) is True

    def test_no_state_in_pure_functions(self):
        source = "def add(a, b):\n    return a + b\n"
        tree = ast.parse(source)
        assert _detect_stateful_classes(tree) is False


class TestDetectFileIO:
    def test_detects_open_call(self):
        source = 'def load(path):\n    with open(path) as f:\n        return f.read()\n'
        tree = ast.parse(source)
        assert _detect_file_io(tree) is True

    def test_detects_pathlib(self):
        source = 'def load(path):\n    return path.read_text()\n'
        tree = ast.parse(source)
        assert _detect_file_io(tree) is True

    def test_no_io_in_pure_function(self):
        source = "def add(a, b):\n    return a + b\n"
        tree = ast.parse(source)
        assert _detect_file_io(tree) is False


class TestDetectPureFunctions:
    def test_detects_top_level_function(self):
        source = "def add(a, b):\n    return a + b\n"
        tree = ast.parse(source)
        assert _detect_pure_functions(tree) is True

    def test_no_pure_functions(self):
        source = "x = 42\n"
        tree = ast.parse(source)
        assert _detect_pure_functions(tree) is False


# ── auto_detect_layers ───────────────────────────────────────────────────────


class TestAutoDetectLayers:
    def test_pure_function_gets_l2_l3_l4(self):
        source = "def add(a, b):\n    return a + b\n"
        layers = auto_detect_layers(source)
        assert "L0" in layers
        assert "L1" in layers
        assert "L2" in layers
        assert "L3" in layers
        assert "L4" in layers
        assert "L9" in layers

    def test_stateful_class_gets_l5(self, sample_source_module):
        layers = auto_detect_layers(sample_source_module)
        assert "L5" in layers
        assert "L4b" in layers

    def test_file_io_gets_l6(self):
        source = 'def load(path):\n    with open(path) as f:\n        return f.read()\n'
        layers = auto_detect_layers(source)
        assert "L6" in layers

    def test_always_includes_l0_l1(self):
        source = "x = 42\n"
        layers = auto_detect_layers(source)
        assert "L0" in layers
        assert "L1" in layers

    def test_no_duplicates(self):
        source = "def add(a, b):\n    return a + b\n"
        layers = auto_detect_layers(source)
        assert len(layers) == len(set(layers))


# ── _generate_skeleton ───────────────────────────────────────────────────────


class TestGenerateSkeleton:
    def test_contains_layer_classes(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        skeleton = _generate_skeleton(funcs, ["L0", "L4", "L5"], "damage")
        assert "class TestSmoke" in skeleton
        assert "class TestAdversarial" in skeleton
        assert "class TestState" in skeleton

    def test_contains_function_names(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        skeleton = _generate_skeleton(funcs, ["L0"], "damage")
        assert "calculate_damage" in skeleton
        assert "take_damage" in skeleton

    def test_contains_placeholder_comments(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        skeleton = _generate_skeleton(funcs, ["L0"], "damage")
        assert "TODO" in skeleton
        assert "pass" in skeleton

    def test_contains_hypothesis_import_for_l3(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        skeleton = _generate_skeleton(funcs, ["L3"], "damage")
        assert "hypothesis" in skeleton

    def test_no_hypothesis_import_without_l3(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        skeleton = _generate_skeleton(funcs, ["L0", "L4"], "damage")
        assert "hypothesis" not in skeleton

    def test_contains_lmtrust_marker_tip(self, sample_source_module):
        funcs = extract_functions(sample_source_module)
        skeleton = _generate_skeleton(funcs, ["L4"], "damage")
        assert "lmtrust" in skeleton
        assert "layer=" in skeleton


# ── scaffold_tests (integration) ─────────────────────────────────────────────


class TestScaffoldTests:
    def test_explicit_layers(self, tmp_path, sample_source_module):
        # Write source file
        src_file = tmp_path / "damage.py"
        src_file.write_text(sample_source_module, encoding="utf-8")
        output_dir = tmp_path / "tests"

        result = scaffold_tests(
            str(src_file),
            output_dir=str(output_dir),
            layers="L0,L1,L4,L5,L9",
        )

        assert result.layers_source == "explicit"
        assert result.layers == ["L0", "L1", "L4", "L5", "L9"]
        assert len(result.functions) > 0
        assert os.path.exists(result.output_file)

        content = open(result.output_file, encoding="utf-8").read()
        assert "class TestSmoke" in content
        assert "class TestAdversarial" in content

    def test_auto_detect_layers(self, tmp_path, sample_source_module, capsys):
        src_file = tmp_path / "damage.py"
        src_file.write_text(sample_source_module, encoding="utf-8")
        output_dir = tmp_path / "tests"

        result = scaffold_tests(
            str(src_file),
            output_dir=str(output_dir),
            layers=None,
        )

        assert result.layers_source == "auto"
        assert "L5" in result.layers  # stateful class detected

        # Warning should be printed to stderr
        captured = capsys.readouterr()
        assert "Auto-detected" in captured.err or "auto-detect" in captured.err.lower()

    def test_output_file_naming(self, tmp_path, sample_source_module):
        src_file = tmp_path / "combat.py"
        src_file.write_text(sample_source_module, encoding="utf-8")

        result = scaffold_tests(
            str(src_file),
            output_dir=str(tmp_path / "out"),
            layers="L0",
        )

        assert "test_combat.py" in result.output_file

    def test_creates_output_directory(self, tmp_path, sample_source_module):
        src_file = tmp_path / "damage.py"
        src_file.write_text(sample_source_module, encoding="utf-8")
        output_dir = tmp_path / "deep" / "nested" / "tests"

        result = scaffold_tests(
            str(src_file),
            output_dir=str(output_dir),
            layers="L0",
        )

        assert output_dir.exists()
        assert os.path.exists(result.output_file)