# LMTrust Phase 4 — Implementation Plan

## Task 1: Self-Healing Tests in `generate.py`

### What
Add a retry loop inside `generate_tests()`: if the LLM returns code with SyntaxError, send a fix prompt back to the LLM (up to `MAX_RETRIES = 3` times) before raising `GenerateError`.

### Changes to `src/lmtrust/generate.py`
1. Add `MAX_RETRIES = 3` constant
2. Refactor `_parse_generated_code()` → split into `_strip_and_validate(response)` that returns code or raises `GenerateError` with the SyntaxError attached
3. Add `_build_retry_prompt(error_msg, previous_code, original_prompt)` — constructs a user prompt: "Your previous response had a SyntaxError: {error_msg}. Please fix and return the full corrected code."
4. Modify `generate_tests()`:
   - Loop up to MAX_RETRIES:
     - Call `provider.complete()`
     - Try `_parse_generated_code()` 
     - If SyntaxError → build retry prompt, loop again
     - If success → break
   - If all retries exhausted → raise `GenerateError("Failed to generate valid Python after {MAX_RETRIES} attempts")`
5. Add `_check_undefined_names(code)` — lightweight AST check for obvious NameError risks (uses `ast` to find names used but not imported/defined). Returns list of warnings (not blocking — just appended to retry prompt if found).

### Tests (`tests/test_generate.py`)
- `test_self_healing_succeeds_on_retry` — provider returns invalid code first, valid code second
- `test_self_healing_exhausts_retries` — provider always returns invalid code, raises GenerateError
- `test_self_healing_max_retries_constant` — verify MAX_RETRIES = 3
- `test_retry_prompt_contains_error_message` — verify the retry prompt includes the SyntaxError text
- `test_self_healing_preserves_valid_result` — first-try valid code doesn't trigger retry

### Dogfood tests (`tests/dogfood/test_generate.py`)
- L0/D7: smoke — self-healing produces valid code after 1 retry
- L4/D1: adversarial — provider always returns garbage, GenerateError raised
- L2/D1: boundary — exactly MAX_RETRIES attempts made
- L9/D3: negative — retry prompt doesn't leak into generated code

---

## Task 2: WSL Routing for mutmut in `verify.py`

### What
On Windows, automatically route `mutmut` commands through WSL. Convert Windows paths to WSL paths. If WSL unavailable, graceful degradation with warning message.

### Changes to `src/lmtrust/verify.py`
1. Add `import os` and `import shutil`
2. Add `_is_windows()` → returns `os.name == 'nt'`
3. Add `_wsl_available()` → runs `wsl --status` via subprocess, returns bool
4. Add `_to_wsl_path(windows_path)` → runs `wsl wslpath -a '<path>'`, returns Linux path
5. Add `_build_mutmut_cmd(module, tests_dir, use_wsl=False)` — constructs command list. If `use_wsl=True`, prepends `["wsl"]` and converts paths.
6. Modify `run_mutmut()`:
   - If `_is_windows()`:
     - If `_wsl_available()`: convert paths, prepend `wsl` to commands
     - Else: print warning via `click.secho` (import click), return empty `VerifyResult()`
   - Else: use existing behavior
7. Keep `runner` parameter injectable for testing — WSL functions also injectable via `_runner` param

### Tests (`tests/test_verify.py`)
- `test_wsl_path_conversion` — mock subprocess for `wslpath`, verify path translation
- `test_wsl_available_true` — mock `wsl --status` returning 0
- `test_wsl_available_false` — mock `wsl --status` raising FileNotFoundError
- `test_run_mutmut_windows_with_wsl` — mock all WSL functions, verify `wsl` prefix in command
- `test_run_mutmut_windows_no_wsl_returns_empty` — mock WSL unavailable, verify empty VerifyResult
- `test_run_mutmut_non_windows_unchanged` — mock `os.name != 'nt'`, verify no WSL prefix

### Dogfood tests (`tests/dogfood/test_verify.py`)
- L0/D7: smoke — WSL detection works
- L4/D1: adversarial — WSL not installed, graceful degradation
- L2/D1: boundary — path conversion edge cases (C:\, UNC paths)
- L9/D3: negative — WSL routing doesn't corrupt non-Windows behavior

---

## Task 3: PyPI Publication Prep

### Changes to `pyproject.toml`
- Bump version: `0.3.0` → `0.4.0`
- Add `authors = [{name = "LMTrust Team"}]`
- Add `classifiers`: Programming Language Python 3.10+, 3.11, 3.12, 3.13, OS Independent, Development Status Beta, Intended Audience Developers, Topic Software Testing
- Add `keywords = ["testing", "blind-spot", "mutation-testing", "llm", "pytest"]`
- Add `project.urls`: Homepage, Repository, Issues
- Verify `[project.scripts]` already has `lmtrust = "lmtrust.cli:cli"` (it does)

### Create `.github/workflows/publish.yml`
- Trigger: push tag `v*`
- Job: build package (`python -m build`), publish to PyPI via `pypa/gh-action-pypi-publish`
- Uses `PYPI_API_TOKEN` secret

### Update `README.md`
- Add `## Installation` section at top: `pip install lmtrust` + optional extras
- Add `## Architecture` section: describe 11 layers × 10 directions matrix in simple terms
- Add `## Quick Example` section: `lmtrust run path/to/file.py` with explanation
- Keep existing Russian sections intact (they're for the SKILL.md methodology)

### Update `src/lmtrust/__init__.py`
- Bump `__version__` to `"0.4.0"`

---

## Execution Order
1. Task 1 (generate.py self-healing) — most complex, most test impact
2. Task 2 (verify.py WSL routing) — independent module
3. Task 3 (PyPI prep) — config/docs only, no code logic

## Test Strategy
- Run full suite (`tests/` + `tests/dogfood/`) after each task
- Clear `__pycache__` before each run
- All 770+ existing tests must still pass
- New tests must pass and not break existing ones