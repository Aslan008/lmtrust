"""profiles/__init__.py — Language profile registry.

Selects the appropriate LanguageProfile based on file extension or
explicit ``--language`` flag.
"""

from __future__ import annotations

from pathlib import Path

from lmtrust.profile import LanguageProfile
from lmtrust.profiles.cpp import CppProfile
from lmtrust.profiles.csharp import CSharpProfile
from lmtrust.profiles.lean import LeanProfile
from lmtrust.profiles.python import PythonProfile
from lmtrust.profiles.rust import RustProfile


def get_profile(language: str = "python") -> LanguageProfile:
    """Return the LanguageProfile for the given language name.

    Raises:
        ValueError: If the language is not supported.
    """
    if language == "python":
        return PythonProfile()
    if language == "csharp":
        return CSharpProfile()
    if language == "rust":
        return RustProfile()
    if language in ("cpp", "c++"):
        return CppProfile()
    if language == "lean":
        return LeanProfile()
    raise ValueError(
        f"Unsupported language: {language!r}. "
        f"Supported: 'python', 'csharp', 'rust', 'cpp', 'lean'."
    )


def detect_language(file_path: str | Path) -> str:
    """Detect the source language from a file extension.

    Raises:
        ValueError: If the extension is not recognized.
    """
    ext = Path(file_path).suffix.lower()
    if ext == ".py":
        return "python"
    if ext == ".cs":
        return "csharp"
    if ext == ".rs":
        return "rust"
    if ext in (".c", ".cpp", ".cc", ".cxx", ".c++", ".hpp", ".h", ".hxx", ".hh"):
        return "cpp"
    if ext == ".lean":
        return "lean"
    raise ValueError(
        f"Cannot detect language from extension {ext!r}. "
        f"Supported extensions: .py, .cs, .rs, .cpp, .hpp, .cc, .h, .lean. "
        f"Use --language to specify explicitly."
    )