"""test_dogfood_audit.py — Dogfood tests for audit, polish, and diagnostic findings across layers and directions."""

import json
from pathlib import Path

import pytest

from lmtrust.analyze import (
    CallableProvider,
    DiagnosticFinding,
    DiagnosticKind,
    audit_file,
    audit_source,
    polish_source,
)
from lmtrust.audit import format_audit_terminal, run_audit
from lmtrust.polish import format_polish_diff, run_polish


def _dogfood_audit_provider(sys_p: str, usr_p: str) -> str:
    return json.dumps({
        "findings": [
            {
                "kind": "LOGIC_BUG",
                "title": "Unchecked None in payment status",
                "function": "verify_payment",
                "line": 42,
                "description": "Status None causes unhandled TypeError",
                "poc_scenario": "verify_payment(None)",
                "suggested_layer": "L4",
                "suggested_direction": "D4",
                "severity": "HIGH",
                "suggested_action": "patch",
            },
            {
                "kind": "PERFORMANCE",
                "title": "Quadratic iteration in order reconciliation",
                "function": "reconcile",
                "line": 88,
                "description": "Nested loop over large transaction list",
                "poc_scenario": "reconcile(list(range(10000)))",
                "suggested_layer": "L0",
                "suggested_direction": "D9",
                "severity": "MEDIUM",
                "suggested_action": "refactor",
            },
        ]
    })


@pytest.mark.lmtrust(layer="L0", direction="D1")
class TestAuditSmoke:
    """L0 — Audit and diagnostic engine smoke tests."""

    def test_audit_source_callable(self):
        provider = CallableProvider(lambda s, u: json.dumps({"findings": []}))
        res = audit_source("def foo(): pass", filename="smoke.py", provider=provider)
        assert len(res.findings) == 0

    def test_polish_source_callable(self):
        provider = CallableProvider(lambda s, u: json.dumps({"suggestions": []}))
        res = polish_source("def foo(): pass", filename="smoke.py", provider=provider)
        assert len(res.suggestions) == 0


@pytest.mark.lmtrust(layer="L4", direction="D4")
class TestAuditAdversarial:
    """L4 — Adversarial error handling and bug hunting."""

    def test_dogfood_audit_l4_d4_adversarial(self):
        provider = CallableProvider(_dogfood_audit_provider)
        code = "def verify_payment(p):\n    return p.status == 'ok'\n"
        res = audit_source(code, filename="payment.py", provider=provider)

        assert len(res.bugs) == 1
        assert res.bugs[0].suggested_layer == "L4"
        assert res.bugs[0].suggested_direction == "D4"


@pytest.mark.lmtrust(layer="L0", direction="D9")
class TestAuditPerformance:
    """L0 / D9 — Performance finding discovery via audit."""

    def test_dogfood_audit_l0_d9_performance(self):
        provider = CallableProvider(_dogfood_audit_provider)
        code = "def reconcile(items):\n    return [x for x in items if x in items]\n"
        res = audit_source(code, filename="reconcile.py", provider=provider)

        assert len(res.smells) == 1
        assert res.smells[0].suggested_direction == "D9"
        assert res.smells[0].kind == DiagnosticKind.PERFORMANCE


@pytest.mark.lmtrust(layer="L1", direction="D7")
class TestPolishContract:
    """L1 / D7 — Contract hardening suggestions via polish."""

    def test_dogfood_polish_contract_hardening(self):
        provider = CallableProvider(lambda s, u: json.dumps({
            "suggestions": [
                {
                    "title": "Type-safe UserId contract",
                    "function": "get_user",
                    "line": 15,
                    "category": "contract_hardening",
                    "description": "Use NewType for UserId to avoid primitive obsession",
                    "before_snippet": "def get_user(uid: int): pass",
                    "after_snippet": "UserId = NewType('UserId', int)\ndef get_user(uid: UserId): pass",
                    "rationale": "Prevents passing order_id as user_id",
                    "severity": "HIGH",
                }
            ]
        }))

        res = polish_source("def get_user(uid: int): pass", filename="user.py", provider=provider)
        assert len(res.suggestions) == 1
        assert "UserId = NewType" in res.suggestions[0].after_snippet
        assert "--- a/user.py" in res.to_diff()

