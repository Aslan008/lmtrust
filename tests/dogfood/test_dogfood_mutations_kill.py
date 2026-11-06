import json
from pathlib import Path
import pytest

from lmtrust.cache import CacheProvider
from lmtrust.map import map_assumptions, BlindSpotReport, BlindSpot
from lmtrust.analyze import AnalysisResult, Assumption, Invariant, CallableProvider
from lmtrust.coverage import CoverageMatrix, TestItem
from lmtrust.verify import VerifyResult, parse_mutmut_results, format_result
from lmtrust.scaffold import scaffold_tests, _generate_skeleton, FunctionInfo, extract_functions
from lmtrust.sandbox import run_pytest_sandbox, format_errors_for_prompt, PytestResult, PytestError
from lmtrust.report import generate_report, ScaffoldInfo


# ── Cache Mutants Kill ────────────────────────────────────────────────────────


class TestCacheMutantsKill:
    @pytest.mark.lmtrust(layer="L2", direction="D3")
    def test_cache_hits_and_misses_increment(self, tmp_path):
        dummy_llm = CallableProvider(lambda s, u: f"resp:{u}")
        cache = CacheProvider(provider=dummy_llm, cache_dir=tmp_path / ".cache")
        assert cache.stats["hits"] == 0
        assert cache.stats["misses"] == 0

        # Miss
        val = cache.complete("sys", "u1")
        assert val == "resp:u1"
        assert cache.stats["misses"] == 1
        assert cache.stats["hits"] == 0

        # Hit
        val2 = cache.complete("sys", "u1")
        assert val2 == "resp:u1"
        assert cache.stats["hits"] == 1
        assert cache.stats["misses"] == 1

        # Second Hit
        val3 = cache.complete("sys", "u1")
        assert val3 == "resp:u1"
        assert cache.stats["hits"] == 2

    @pytest.mark.lmtrust(layer="L2", direction="D3")
    def test_cache_directory_auto_created(self, tmp_path):
        nested = tmp_path / "deep" / "nested" / "cache"
        assert not nested.exists()
        dummy_llm = CallableProvider(lambda s, u: "hello")
        cache = CacheProvider(provider=dummy_llm, cache_dir=nested, enabled=True)
        assert nested.exists()
        res = cache.complete("s", "u")
        assert res == "hello"


# ── Map Mutants Kill ──────────────────────────────────────────────────────────


class TestMapMutantsKill:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_map_uncovered_vs_covered_count(self):
        analysis = AnalysisResult(
            source_file="sample.py",
            assumptions=[
                Assumption(
                    type="range",
                    function="f1",
                    line=10,
                    description="a1",
                    violation="v1",
                    suggested_layer="L0",
                    suggested_direction="D1",
                    severity="HIGH",
                ),
                Assumption(
                    type="non-null",
                    function="f2",
                    line=20,
                    description="a2",
                    violation="v2",
                    suggested_layer="L4",
                    suggested_direction="D4",
                    severity="LOW",
                ),
            ],
            invariants=[],
        )

        matrix = CoverageMatrix(
            items=[
                TestItem(
                    name="test_f1",
                    layer="L0",
                    direction="D1",
                    source="marker",
                    class_name="TestSmoke",
                    lineno=10,
                )
            ]
        )

        report = map_assumptions(analysis, matrix)
        assert isinstance(report, BlindSpotReport)
        assert report.covered_count == 1
        assert report.uncovered_count == 1
        assert len(report.covered) == 1
        assert len(report.uncovered) == 1
        assert report.uncovered[0].assumption.function == "f2"

    @pytest.mark.lmtrust(layer="L2", direction="D10")
    def test_blind_spot_report_empty(self):
        analysis = AnalysisResult(source_file="empty.py", assumptions=[], invariants=[])
        report = map_assumptions(analysis, CoverageMatrix())
        assert report.covered_count == 0
        assert report.uncovered_count == 0
        assert report.to_dict()["uncovered_count"] == 0


# ── Verify Mutants Kill ───────────────────────────────────────────────────────


class TestVerifyMutantsKill:
    @pytest.mark.lmtrust(layer="L1", direction="D1")
    def test_verify_result_kill_score_zero_total(self):
        vr = VerifyResult(killed=0, survived=0, timeout=0, skipped=0, total=0)
        assert vr.kill_score == 0.0
        assert vr.rating == "weak"

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_verify_result_rating_thresholds(self):
        vr_exc = VerifyResult(killed=85, survived=15)
        assert vr_exc.rating == "excellent"
        assert "Отлично" in vr_exc.rating_label

        vr_acc = VerifyResult(killed=60, survived=40)
        assert vr_acc.rating == "acceptable"
        assert "Приемлемо" in vr_acc.rating_label

        vr_weak = VerifyResult(killed=30, survived=70)
        assert vr_weak.rating == "weak"
        assert "Слабые" in vr_weak.rating_label

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_parse_mutmut_results_with_survived_ids(self):
        raw = (
            "Killed: 15\n"
            "Survived: 2\n"
            "Timeout: 1\n"
            "Skipped: 0\n"
            "  12 : src/module.py:45\n"
            "  14 : src/module.py:89\n"
        )
        res = parse_mutmut_results(raw)
        assert res.killed == 15
        assert res.survived == 2
        assert res.timeout == 1
        assert res.total == 18
        assert "12" in res.survived_ids
        assert "14" in res.survived_ids

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_format_result_contains_survived_ids(self):
        res = VerifyResult(killed=5, survived=1, total=6, survived_ids=["101"])
        formatted = format_result(res)
        assert "Survived IDs: 101" in formatted


# ── Scaffold Mutants Kill ─────────────────────────────────────────────────────


class TestScaffoldMutantsKill:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_extract_functions_docstring_and_params(self):
        source = (
            "def greet(name: str, times: int = 1) -> str:\n"
            "    '''Docstring greeting.'''\n"
            "    return name * times\n"
        )
        funcs = extract_functions(source)
        assert len(funcs) == 1
        fn = funcs[0]
        assert fn.name == "greet"
        assert fn.params == ["name", "times"]

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_generate_skeleton_includes_layer_classes(self):
        funcs = [FunctionInfo(name="do_work", params=["data"])]
        code = _generate_skeleton(funcs, ["L0", "L1", "L4"], "my_worker")
        assert "TestSmoke" in code
        assert "TestContract" in code
        assert "TestAdversarial" in code
        assert "def test_do_work" in code


# ── Report Mutants Kill ───────────────────────────────────────────────────────


class TestReportMutantsKill:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_generate_report_html_format(self):
        cov = CoverageMatrix(
            items=[
                TestItem(
                    name="test_a",
                    layer="L0",
                    direction="D1",
                    source="marker",
                    class_name="TestSmoke",
                    lineno=1,
                )
            ]
        )
        ver = VerifyResult(killed=10, survived=2, total=12)
        scaff = ScaffoldInfo(source_file="src/mod.py")
        html = generate_report("mod", cov, ver, scaff, fmt="html")
        assert "<html" in html.lower()
        assert "LMTrust Report" in html
        assert "83.3%" in html  # 10/12 kill score percentage

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_generate_report_json_format(self):
        scaff = ScaffoldInfo(source_file="src/mod.py")
        json_rep = generate_report("mod", None, None, scaff, fmt="json")
        data = json.loads(json_rep)
        assert data["module"] == "mod"
        assert "scaffold" in data
