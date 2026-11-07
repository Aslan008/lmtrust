"""test_documented_silence.py — `except: pass` is only noise when undocumented.

The rule "exception silently swallowed by pass" was the single most common
finding on real code (625 of 718 on one 333k-line codebase), and almost all of
them were deliberate best-effort cleanup. Reporting an explained handler trained
people to ignore the rule, so a handler that carries a comment is no longer
reported — an unexplained one still is.
"""

from __future__ import annotations

from lmtrust.heuristics import heuristic_audit

TITLE = "Exception silently swallowed by 'pass'"


def _titles(source: str) -> list[str]:
    return [f.title for f in heuristic_audit(source, "mod.py")]


def test_undocumented_pass_is_still_reported():
    source = """
def f(path):
    try:
        path.unlink()
    except OSError:
        pass
"""
    assert TITLE in _titles(source)


def test_comment_above_the_pass_silences_it():
    source = """
def f(path):
    try:
        path.unlink()
    except OSError:
        # Best effort: the file is already gone or locked by someone else.
        pass
"""
    assert TITLE not in _titles(source)


def test_trailing_comment_on_the_except_line_silences_it():
    source = """
def f(path):
    try:
        path.unlink()
    except OSError:  # best effort, nothing to do
        pass
"""
    assert TITLE not in _titles(source)


def test_trailing_comment_on_the_pass_line_silences_it():
    source = """
def f(path):
    try:
        path.unlink()
    except OSError:
        pass  # best effort
"""
    assert TITLE not in _titles(source)


def test_comment_above_the_except_silences_it():
    source = """
def f(path):
    try:
        path.unlink()
    # The caller already removed it; a race here is expected.
    except OSError:
        pass
"""
    assert TITLE not in _titles(source)


def test_a_comment_far_away_does_not_silence_it():
    source = """
# A leading comment about something else entirely.
def f(path):
    try:
        path.unlink()

    except OSError:
        pass
"""
    assert TITLE in _titles(source)


def test_bare_except_is_still_high_severity_regardless_of_comments():
    source = """
def f(path):
    try:
        path.unlink()
    except:  # best effort
        pass
"""
    findings = heuristic_audit(source, "mod.py")
    bare = [f for f in findings if "Bare except" in f.title]
    assert bare, "a bare except must stay HIGH even when commented"
    assert bare[0].severity == "HIGH"


def test_comment_inside_a_string_does_not_silence_it():
    """Only real comments count: tokenizing, not substring matching."""
    source = '''
def f(path):
    note = "# not a comment"
    try:
        path.unlink()
    except OSError:
        pass
'''
    assert TITLE in _titles(source)


def test_source_that_does_not_parse_still_reports_the_syntax_error():
    assert "File does not parse" in _titles("def broken(:\n    pass\n")


def test_documented_handler_does_not_hide_other_findings():
    """Silencing one rule must not suppress unrelated findings in the same file."""
    source = """
def f(path):
    try:
        path.unlink()
    except OSError:
        # best effort
        pass
    return eval(input())
"""
    titles = _titles(source)
    assert TITLE not in titles
    assert any("eval" in t.lower() for t in titles)
