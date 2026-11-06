"""_meta.py — single source of truth for package identity.

Version and project URL previously lived in three places (pyproject.toml,
``__init__.__version__``, and hardcoded strings inside the SARIF builders) and
had already drifted: the SARIF output advertised ``0.4.0`` and a different
GitHub organisation. Anything that needs to stamp the package identity imports
it from here.
"""

from __future__ import annotations

__version__ = "0.7.0"
PROJECT_NAME = "LMTrust"
PROJECT_URL = "https://github.com/Aslan008/lmtrust"
