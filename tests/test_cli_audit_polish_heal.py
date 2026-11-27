"""test_cli_audit_polish_heal.py — CLI tests for audit, polish, heal, and review commands."""

from __future__ import annotations

from click.testing import CliRunner

from lmtrust.cli import cli


def test_cli_help_commands():
    runner = CliRunner()
    
    result = runner.invoke(cli, ["audit", "--help"])
    assert result.exit_code == 0
    assert "Perform deep logic defect" in result.output

    result = runner.invoke(cli, ["polish", "--help"])
    assert result.exit_code == 0
    assert "Code polish, contract hardening" in result.output

    result = runner.invoke(cli, ["heal", "--help"])
    assert result.exit_code == 0
    assert "Closed-loop self-healing" in result.output

    result = runner.invoke(cli, ["review", "--help"])
    assert result.exit_code == 0
    assert "Diff-aware PR and commit review" in result.output


def test_cli_audit_degrades_to_offline_without_api_key(tmp_path):
    """No credentials is not a failure: audit falls back to static heuristics."""
    f = tmp_path / "dummy.py"
    f.write_text("def f(data=[]):\n    return 1 / 0\n", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, ["audit", str(f)], env={"OPENAI_API_KEY": ""})
    assert result.exit_code == 0
    assert "OFFLINE heuristic audit" in result.output
    # The heuristics must actually find the two planted defects.
    assert "Division by literal zero" in result.output
    assert "Mutable default argument" in result.output


def test_cli_audit_offline_flag_ignores_provider(tmp_path):
    """--offline forces heuristics even when credentials are present."""
    f = tmp_path / "dummy.py"
    f.write_text("def f():\n    return 1 / 0\n", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(
        cli, ["audit", str(f), "--offline"], env={"OPENAI_API_KEY": "sk-not-used"}
    )
    assert result.exit_code == 0
    assert "OFFLINE heuristic audit" in result.output
    assert "Division by literal zero" in result.output


def test_cli_polish_missing_api_key_uses_agent_mode(tmp_path):
    f = tmp_path / "dummy.py"
    f.write_text("def f(): pass", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, ["polish", str(f)], env={"OPENAI_API_KEY": ""})
    assert result.exit_code == 0
    assert "Agent-LLM Mode" in result.output


def test_cli_heal_missing_api_key_uses_agent_mode(tmp_path):
    f = tmp_path / "dummy.py"
    f.write_text("def f(): pass", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, ["heal", str(f)], env={"OPENAI_API_KEY": ""})
    assert result.exit_code == 0
    assert "Agent-LLM Mode" in result.output


def test_cli_analyze_with_agent_response_file_no_api_key(tmp_path):
    import json

    src = tmp_path / "calc.py"
    src.write_text("def div(a, b): return a / b\n", encoding="utf-8")
    resp = tmp_path / "agent_response.json"
    resp.write_text(
        json.dumps({
            "assumptions": [
                {
                    "function": "div",
                    "description": "b != 0",
                    "category": "range",
                    "violating_input": "div(1, 0)",
                    "severity": "HIGH",
                }
            ],
            "invariants": [],
        }),
        encoding="utf-8",
    )
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["analyze", str(src), "--response", str(resp), "--format", "json"],
        env={"OPENAI_API_KEY": ""},
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["assumptions"][0]["function"] == "div"
    assert payload["assumptions"][0]["description"] == "b != 0"


def test_file_response_provider_multistep_and_stdin(monkeypatch, tmp_path):
    import io
    import json

    from lmtrust.analyze import FileResponseProvider

    multi = tmp_path / "multi.json"
    multi.write_text(json.dumps({"responses": ["first", "second"]}), encoding="utf-8")
    prov = FileResponseProvider(multi)
    assert prov.complete("s", "u") == "first"
    assert prov.complete("s", "u") == "second"
    assert prov.complete("s", "u") == "second"

    monkeypatch.setattr("sys.stdin", io.StringIO("from-stdin"))
    stdin_prov = FileResponseProvider("-")
    assert stdin_prov.complete("s", "u") == "from-stdin"


def test_cli_run_multistep_agent_session_without_api_key(tmp_path):
    import json

    src = tmp_path / "math_ops.py"
    src.write_text("def safe_div(a: int, b: int) -> float:\n    return a / b\n", encoding="utf-8")
    out_dir = tmp_path / "gen"
    report_file = tmp_path / "report.json"

    runner = CliRunner()
    env = {"OPENAI_API_KEY": ""}

    # Step 1: no response -> emits Analyze prompt (exit 0)
    r1 = runner.invoke(cli, ["run", str(src), "-o", str(out_dir)], env=env)
    assert r1.exit_code == 0, r1.output
    assert "Agent-LLM Mode" in r1.output

    # Step 2: supply Analyze response -> replays step 1, emits Generate prompt (exit 0)
    step1_resp = tmp_path / "step1.json"
    step1_resp.write_text(
        json.dumps({
            "assumptions": [
                {
                    "function": "safe_div",
                    "description": "b != 0",
                    "category": "range",
                    "violating_input": "safe_div(1, 0)",
                    "severity": "HIGH",
                }
            ],
            "invariants": [],
        }),
        encoding="utf-8",
    )
    r2 = runner.invoke(
        cli,
        ["run", str(src), "-o", str(out_dir), "--response", str(step1_resp)],
        env=env,
    )
    assert r2.exit_code == 0, r2.output
    assert "Step 2: Mapping blind spots" in r2.output
    assert "Agent-LLM Mode" in r2.output

    # Step 3: supply Generate response -> replays step 1, completes full pipeline!
    step2_resp = tmp_path / "step2.py"
    step2_resp.write_text(
        "import pytest\n\n"
        "class TestAdversarial:\n"
        "    @pytest.mark.lmtrust(layer='L4', direction='D1')\n"
        "    def test_div_zero(self):\n"
        "        with pytest.raises(ZeroDivisionError):\n"
        "            safe_div(1, 0)\n",
        encoding="utf-8",
    )
    r3 = runner.invoke(
        cli,
        [
            "run", str(src), "-o", str(out_dir),
            "--response", str(step2_resp),
            "--report", str(report_file),
            "--format", "json",
        ],
        env=env,
    )
    assert r3.exit_code == 0, r3.output
    assert report_file.is_file()
    payload = json.loads(report_file.read_text(encoding="utf-8"))
    assert payload["module"] == "math_ops"


def test_cli_prompt_out_writes_file_without_stdout_dump(tmp_path):
    src = tmp_path / "mod.py"
    src.write_text("def inc(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    prompt_file = tmp_path / "prompts" / "p1.txt"

    runner = CliRunner()
    res = runner.invoke(
        cli,
        ["analyze", str(src), "--prompt-out", str(prompt_file)],
        env={"OPENAI_API_KEY": ""},
    )
    assert res.exit_code == 0, res.output
    assert prompt_file.is_file()
    content = prompt_file.read_text(encoding="utf-8")
    assert "[SYSTEM PROMPT]" in content
    assert "[USER PROMPT]" in content
    assert "def inc(x: int)" in content
    assert "def inc(x: int)" not in res.output


def test_cli_polish_with_agent_response_file_no_api_key(tmp_path):
    import json

    src = tmp_path / "mod.py"
    src.write_text("def f(x):\n    if x is None:\n        return 0\n    return x\n", encoding="utf-8")
    resp = tmp_path / "polish.json"
    resp.write_text(
        json.dumps({
            "suggestions": [
                {
                    "category": "contract_hardening",
                    "title": "Type x as int instead of runtime None check",
                    "function": "f",
                    "line": 1,
                    "rationale": "Enforce non-null via type contract",
                    "before_snippet": "def f(x):",
                    "after_snippet": "def f(x: int) -> int:",
                    "impact": "HIGH",
                }
            ]
        }),
        encoding="utf-8",
    )
    runner = CliRunner()
    res = runner.invoke(
        cli,
        ["polish", str(src), "--response", str(resp), "--format", "json"],
        env={"OPENAI_API_KEY": ""},
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data[0]["suggestions"][0]["function"] == "f"
