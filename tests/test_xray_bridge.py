"""Tests for the optional xray bridge.

The profiler itself is exercised by one end-to-end run; the rest of the tests
pin the parts LMTrust owns: interpreter discovery, the "is this worth
profiling?" policy, CLI wiring, and the report section.  No test imports the
vendored xray modules — the bridge deliberately runs them in a child process.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from lmtrust.cli import cli
from lmtrust.report import generate_report
from lmtrust.xray import (
    XrayResult,
    XrayUnavailable,
    availability,
    format_summary,
    is_runnable_script,
    needs_profiling,
    run_xray,
)

# ── Helpers ───────────────────────────────────────────────────────────────────


def _write(path: Path, source: str) -> Path:
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _report_payload() -> dict:
    return {
        "mode": "sample",
        "status": "ok",
        "wall_s": 1.5,
        "cpu_s": 0.5,
        "wait_s": 1.0,
        "verdicts": {"ok": 10, "warn": 1, "bad": 2, "unrun": 3},
        "hotspots": [
            {
                "file": "app.py",
                "line": 12,
                "verdict": "bad",
                "share": 0.42,
                "cost_ms": 630.0,
                "cpu_ms": 2.0,
                "wait_ms": 628.0,
                "text": "time.sleep(0.5)",
                "reason": "dominant wait",
            },
            {
                "file": "app.py",
                "line": 20,
                "verdict": "warn",
                "share": 0.05,
                "cost_ms": 75.0,
                "cpu_ms": 75.0,
                "wait_ms": 0.0,
                "text": "total += i",
                "reason": "",
            },
        ],
        "artifacts": {"html": "report.html", "json": "report.json"},
        "error": "",
    }


# ── Availability ──────────────────────────────────────────────────────────────


def test_availability_rejects_unknown_target(tmp_path):
    target = _write(tmp_path / "notes.txt", "hello")
    check = availability(target)
    assert not check
    assert "unsupported target" in check.reason


def test_availability_reports_a_reason_when_unavailable(monkeypatch):
    monkeypatch.setattr("lmtrust.xray.XRAY_ENTRY", Path("missing-xray.py"))
    check = availability()
    assert not check
    assert "missing" in check.reason


# ── Run policy ────────────────────────────────────────────────────────────────


def test_library_module_is_not_a_runnable_script(tmp_path):
    target = _write(
        tmp_path / "library.py",
        """\
        import os

        LIMIT = 10

        def work(value):
            return value + 1
        """,
    )
    assert not is_runnable_script(target)


def test_main_guard_and_top_level_calls_are_runnable(tmp_path):
    guarded = _write(
        tmp_path / "guarded.py",
        """\
        def main():
            return 1

        if __name__ == "__main__":
            main()
        """,
    )
    top_level = _write(
        tmp_path / "script.py",
        """\
        def main():
            return 1

        main()
        """,
    )
    assert is_runnable_script(guarded)
    assert is_runnable_script(top_level)


def test_cpp_main_is_runnable(tmp_path):
    target = _write(
        tmp_path / "main.cpp",
        """\
        #include <iostream>
        int main() { std::cout << "ok"; return 0; }
        """,
    )
    assert is_runnable_script(target)


def test_auto_policy_skips_a_library(tmp_path):
    target = _write(tmp_path / "library.py", "def f():\n    return 1\n")
    should, reason = needs_profiling(target)
    assert not should
    assert "not a runnable entry point" in reason


def test_auto_policy_profiles_performance_blind_spots(tmp_path):
    target = _write(
        tmp_path / "app.py",
        """\
        def main(n):
            total = 0
            for i in range(n):
                total += i
            return total

        if __name__ == "__main__":
            main(1000)
        """,
    )
    analysis = SimpleNamespace(
        assumptions=[
            SimpleNamespace(
                description="quadratic growth on large inputs",
                violation="n = 1e6",
                suggested_layer="L9",
                suggested_direction="D9",
            )
        ],
        invariants=[],
        findings=[],
    )
    should, reason = needs_profiling(target, analysis)
    assert should
    assert "performance" in reason


def test_auto_policy_recognises_hot_loop_without_llm_analysis(tmp_path):
    target = _write(
        tmp_path / "hot.py",
        """\
        def main():
            total = 0
            for i in range(100):
                for j in range(100):
                    total += i * j
            return total

        if __name__ == "__main__":
            main()
        """,
    )
    should, reason = needs_profiling(target)
    assert should
    assert "hot-loop" in reason


# ── Runner and formatting ─────────────────────────────────────────────────────


def test_run_xray_rejects_unsupported_extension(tmp_path):
    target = _write(tmp_path / "notes.txt", "hello")
    with pytest.raises(XrayUnavailable):
        run_xray(target, output=tmp_path / "out")


def test_format_summary_lists_hotspots_and_artifacts(tmp_path):
    result = XrayResult(
        ok=True,
        status="ok",
        mode="sample",
        json_path=tmp_path / "report.json",
        html_path=tmp_path / "report.html",
        report={
            "meta": {"mode": "sample", "wall_s": 1.5, "status": "ok"},
            "totals": {"cpu_s": 0.5, "wait_s": 1.0, "verdicts": {"ok": 1, "bad": 1}},
            "hotspots": [
                {
                    "file": "app.py",
                    "n": 12,
                    "v": "bad",
                    "share": 0.42,
                    "cpu_ms": 2.0,
                    "wait_ms": 628.0,
                    "text": "time.sleep(0.5)",
                }
            ],
        },
    )
    summary = format_summary(result)
    assert "xray [sample]" in summary
    assert "BAD  app.py:12" in summary
    assert "report.html" in summary


def test_format_summary_reports_failure_without_a_report():
    result = XrayResult(
        ok=False,
        status="error",
        mode="sample",
        error="Python 3.12+ is required",
        stderr="line one\nline two",
    )
    summary = format_summary(result)
    assert "xray failed" in summary
    assert "Python 3.12+" in summary


def test_to_report_dict_is_compact():
    result = XrayResult(ok=True, status="ok", mode="sample", report=_report_payload())
    payload = result.to_report_dict(max_hotspots=1)
    assert payload["mode"] == "sample"
    assert len(payload["hotspots"]) == 1
    assert payload["hotspots"][0]["line"] == 12
    assert payload["artifacts"]["html"] == "report.html"


@pytest.mark.skipif(
    not availability(),
    reason="xray needs a Python 3.12+ interpreter",
)
def test_run_xray_timeout_kills_the_child(tmp_path):
    target = _write(
        tmp_path / "slow.py",
        """\
        import time

        if __name__ == "__main__":
            time.sleep(30)
        """,
    )
    result = run_xray(
        target,
        output=tmp_path / "profile" / "timeout",
        timeout=2,
    )
    assert not result.ok
    assert result.status == "timeout"
    assert "timed out" in result.error


@pytest.mark.skipif(
    not availability(),
    reason="xray needs a Python 3.12+ interpreter",
)
def test_run_xray_end_to_end(tmp_path):
    target = _write(
        tmp_path / "app.py",
        """\
        import time

        def main():
            time.sleep(0.1)
            total = 0
            for i in range(2000):
                total += i
            return total

        if __name__ == "__main__":
            main()
        """,
    )
    result = run_xray(
        target,
        mode="sample",
        output=tmp_path / "profile" / "report",
        timeout=120,
    )
    assert result.ok
    assert result.status == "ok"
    assert result.json_path and result.json_path.is_file()
    assert result.html_path and result.html_path.is_file()
    assert result.report["meta"]["status"] == "ok"
    assert result.report["files"]


# ── CLI wiring ────────────────────────────────────────────────────────────────


def test_xray_command_is_registered():
    result = CliRunner().invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "xray" in result.output


def test_xray_cli_passes_program_arguments(monkeypatch, tmp_path):
    target = _write(tmp_path / "app.py", "print('hi')\n")
    captured = {}

    def fake_run_xray(target_arg, **kwargs):
        captured["target"] = target_arg
        captured.update(kwargs)
        return XrayResult(
            ok=True,
            status="ok",
            mode=kwargs.get("mode", "sample"),
            json_path=tmp_path / "report.json",
            html_path=tmp_path / "report.html",
            report={"meta": {"mode": "sample", "wall_s": 0.1, "status": "ok"},
                    "totals": {"cpu_s": 0.1, "wait_s": 0.0, "verdicts": {}},
                    "hotspots": []},
        )

    monkeypatch.setattr("lmtrust.xray.run_xray", fake_run_xray)
    result = CliRunner().invoke(
        cli,
        ["xray", "--mode", "auto", "--memory", str(target), "--", "--flag", "value"],
    )
    assert result.exit_code == 0, result.output
    assert captured["mode"] == "auto"
    assert captured["memory"] is True
    assert captured["args"] == ["--flag", "value"]


def test_xray_cli_json_output(monkeypatch, tmp_path):
    target = _write(tmp_path / "app.py", "print('hi')\n")

    def fake_run_xray(target_arg, **kwargs):
        return XrayResult(ok=True, status="ok", mode="sample", report=_report_payload())

    monkeypatch.setattr("lmtrust.xray.run_xray", fake_run_xray)
    result = CliRunner().invoke(cli, ["xray", "--json", str(target)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["mode"] == "sample"
    assert payload["hotspots"]


def test_xray_cli_reports_unavailable(monkeypatch, tmp_path):
    target = _write(tmp_path / "app.py", "print('hi')\n")

    def fake_run_xray(target_arg, **kwargs):
        raise XrayUnavailable("Python 3.12+ is required")

    monkeypatch.setattr("lmtrust.xray.run_xray", fake_run_xray)
    result = CliRunner().invoke(cli, ["xray", str(target)])
    assert result.exit_code == 2
    assert "xray unavailable" in result.output


# ── Report integration ────────────────────────────────────────────────────────


def test_markdown_report_includes_xray_section():
    content = generate_report("app", fmt="markdown", xray_report=_report_payload())
    assert "xray profile" in content
    assert "Performance profile (xray)" in content
    assert "`app.py:12`" in content


def test_json_report_embeds_xray():
    content = generate_report("app", fmt="json", xray_report=_report_payload())
    payload = json.loads(content)
    assert payload["xray"]["mode"] == "sample"
    assert payload["xray"]["hotspots"][0]["line"] == 12


def test_report_unchanged_without_xray():
    content = generate_report("app", fmt="markdown")
    assert "xray" not in content.lower()


def test_run_help_exposes_xray_flags():
    result = CliRunner().invoke(cli, ["run", "--help"])
    assert result.exit_code == 0
    assert "--xray" in result.output
    assert "--full" in result.output


# ── run --full / --xray wiring ────────────────────────────────────────────────


_LLM_JSON = json.dumps(
    {
        "assumptions": [
            {
                "function": "calculate",
                "description": "quadratic growth on large inputs",
                "violation": "n = 1e6",
                "suggested_layer": "L9",
                "suggested_direction": "D9",
                "severity": "MEDIUM",
            }
        ],
        "invariants": [],
    }
)

_LLM_CODE = """\
import pytest


class TestBlindSpots:
    @pytest.mark.lmtrust(layer="L9", direction="D9")
    def test_large_input(self):
        assert calculate(10) >= 0
"""


def _fake_provider():
    from lmtrust.analyze import CallableProvider

    def complete(system_prompt: str, user_prompt: str) -> str:
        if "blind spot test generator" in system_prompt.lower():
            return _LLM_CODE
        return _LLM_JSON

    return CallableProvider(complete)


def _run_target(tmp_path: Path) -> Path:
    return _write(
        tmp_path / "sample.py",
        """\
        def calculate(value):
            return value * value

        if __name__ == "__main__":
            calculate(10)
        """,
    )


def test_plain_run_never_starts_xray(monkeypatch, tmp_path):
    target = _run_target(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("lmtrust.cli.OpenAIProvider", lambda **kwargs: _fake_provider())
    monkeypatch.setattr(
        "lmtrust.xray.run_xray",
        lambda *args, **kwargs: pytest.fail("xray must not run without --xray/--full"),
    )
    result = CliRunner().invoke(cli, ["run", str(target), "-o", str(tmp_path / "out")])
    assert result.exit_code == 0, result.output
    assert "Step 4b: xray profile (skipped" in result.output


def test_full_run_profiles_when_auto_policy_says_yes(monkeypatch, tmp_path):
    target = _run_target(tmp_path)
    out_dir = tmp_path / "out"
    report_path = out_dir / "report.json"
    captured = {}

    def fake_run_xray(target_arg, **kwargs):
        captured["target"] = target_arg
        captured.update(kwargs)
        return XrayResult(
            ok=True,
            status="ok",
            mode=kwargs.get("mode", "sample"),
            json_path=tmp_path / "xray.json",
            html_path=tmp_path / "xray.html",
            report={
                "meta": {"mode": "sample", "wall_s": 0.2, "status": "ok"},
                "totals": {"cpu_s": 0.1, "wait_s": 0.1, "verdicts": {"ok": 2, "bad": 1}},
                "hotspots": [
                    {
                        "file": "sample.py",
                        "n": 2,
                        "v": "bad",
                        "share": 0.9,
                        "cpu_ms": 20.0,
                        "wait_ms": 0.0,
                        "text": "return value * value",
                    }
                ],
            },
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("lmtrust.cli.OpenAIProvider", lambda **kwargs: _fake_provider())
    monkeypatch.setattr("lmtrust.xray.needs_profiling", lambda *a, **k: (True, "D9"))
    monkeypatch.setattr("lmtrust.xray.run_xray", fake_run_xray)

    def no_mutmut(*args, **kwargs):
        raise RuntimeError("mutmut is not installed")

    monkeypatch.setattr("lmtrust.cli.run_mutmut", no_mutmut)
    result = CliRunner().invoke(
        cli,
        [
            "run", str(target),
            "-o", str(out_dir),
            "--report", str(report_path),
            "--format", "json",
            "--full",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Step 4b: Profiling with xray" in result.output
    assert captured["mode"] == "sample"
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["xray"]["mode"] == "sample"
    assert payload["xray"]["hotspots"][0]["line"] == 2


def test_xray_availability_cpp_and_compiler(monkeypatch, tmp_path):
    from lmtrust.xray import _compiler_available, xray_available

    cpp_file = _write(tmp_path / "main.cpp", "int main() { return 0; }\n")
    monkeypatch.setenv("CXX", "g++")
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/g++" if name == "g++" else None)
    assert _compiler_available() == "g++"
    assert xray_available(cpp_file) is True

    monkeypatch.delenv("CXX", raising=False)
    monkeypatch.delenv("CC", raising=False)
    monkeypatch.setattr("shutil.which", lambda _name: None)
    assert _compiler_available() == ""
    assert xray_available(cpp_file) is False


def test_run_xray_validation_and_error_paths(monkeypatch, tmp_path):
    target = _write(tmp_path / "app.py", "print(1)\n")

    with pytest.raises(ValueError, match="unknown xray mode"):
        run_xray(target, mode="bogus")

    with pytest.raises(FileNotFoundError):
        run_xray(tmp_path / "missing.py")

    monkeypatch.setattr("lmtrust.xray.XRAY_ENTRY", tmp_path / "missing_entry.py")
    with pytest.raises(XrayUnavailable, match="missing"):
        run_xray(target)


def test_run_xray_flags_timeout_and_bad_json(monkeypatch, tmp_path):
    target = _write(tmp_path / "app.py", "print(1)\n")
    out_base = tmp_path / "out" / "xray"
    seen_cmd: list[str] = []

    monkeypatch.setattr("lmtrust.xray.find_xray_python", lambda: (["python3"], (3, 12, 0)))

    def fake_comm(cmd, *, cwd, timeout):
        seen_cmd.extend(cmd)
        return (0, "ok", "", False)

    monkeypatch.setattr("lmtrust.xray._communicate", fake_comm)
    res = run_xray(
        target,
        mode="exact",
        output=out_base,
        memory=True,
        interval_ms=10,
        root=tmp_path,
        baseline=tmp_path / "base.json",
        mem_frames=5,
        coverage=False,
        sources=[target],
        cxxflags="-O2",
        cov_flags="--coverage",
        keep_build=True,
        alloc_sample=8,
        args=["--flag"],
    )
    assert "--exact" in seen_cmd
    assert "--memory" in seen_cmd
    assert "--no-coverage" in seen_cmd
    assert "--keep-build" in seen_cmd
    assert "--" in seen_cmd
    assert not res.ok  # no JSON written

    # Timeout branch
    monkeypatch.setattr("lmtrust.xray._communicate", lambda *_a, **_k: (1, "", "slow", True))
    t_res = run_xray(target, output=out_base, timeout=2.0)
    assert t_res.status == "timeout"
    assert "timed out" in t_res.error

    # OSError branch
    def raise_os(*_a, **_k):
        raise OSError("spawn failed")

    monkeypatch.setattr("lmtrust.xray._communicate", raise_os)
    o_res = run_xray(target, output=out_base)
    assert o_res.status == "error"
    assert "could not start xray" in o_res.error

    # Corrupt JSON report branch
    out_base.with_suffix(".json").write_text("{bad json", encoding="utf-8")
    monkeypatch.setattr("lmtrust.xray._communicate", lambda *_a, **_k: (0, "", "", False))
    j_res = run_xray(target, output=out_base)
    assert j_res.status == "error"
    assert "unreadable JSON report" in j_res.error

    # C++ target without compiler raises XrayUnavailable
    cpp_target = _write(tmp_path / "prog.cpp", "int main() { return 0; }\n")
    monkeypatch.setattr("lmtrust.xray._compiler_available", lambda: "")
    with pytest.raises(XrayUnavailable, match="no C/C\\+\\+ compiler found"):
        run_xray(cpp_target, output=out_base)

    # Error detail from JSON report on non-zero exit
    out_base.with_suffix(".json").write_text(
        json.dumps({"meta": {"status": "error", "detail": "boom"}}),
        encoding="utf-8",
    )
    monkeypatch.setattr("lmtrust.xray._communicate", lambda *_a, **_k: (1, "", "err", False))
    err_res = run_xray(target, output=out_base)
    assert err_res.ok is False
    assert err_res.error == "boom"
