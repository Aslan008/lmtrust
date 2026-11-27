# LMTrust — Deep Blind Spot Testing

[Russian version below](#lmtrust--глубокое-тестирование-слепых-зон-русский)

> Measures where your tests execute code without checking it, fails CI on
> coverage and mutation thresholds, and audits source offline for defects
> provable from the syntax tree.

## What this does, measured

Every claim below has a number behind it in
[`benchmarks/README.md`](benchmarks/README.md). Read that before relying on
anything here.

| Capability | Result |
|---|---|
| `measure` — coverage + mutation score with a diagnosis of the gap | works; found `cache.py` at 93% coverage but 25% mutation — "tests run the code, don't check it" |
| `gate` — CI thresholds on coverage, mutation, HIGH findings | works; exit 1 on breach |
| `audit --offline` — AST rules, no key, no cost | precision 1.000 / recall 1.000 on a 31-case corpus; **1.95 findings per KLOC** on 219k lines of third-party code, only **2** of them HIGH |
| `verify` — mutation score | works |
| `probe` — calls each function with edge-case arguments, no model | **10 of 10** known crash/contract defects found, **0 false positives** on 6 correct controls; blind to a wrong-but-valid result |
| `prove` — bounded bit-vector SMT | works, with the limits below |
| `analyze` — LLM extracts assumptions, localized against real bug fixes | **0 of 53** BugsInPy bugs, no better than picking lines at random |
| `generate` — LLM writes blind-spot tests | **1 test in 29** fails on buggy code and passes on fixed |
| `generate --expectations` — mines docstrings and existing tests as the source of truth | **measured, not supported**: found **6 of 14** defects the suite misses, against **9 of 14** without it; all 3 disagreements favoured the plain prompt (McNemar p=0.25, n=14 — too small to call it harmful, large enough to stop claiming it helps). Method and data: [`benchmarks/expectations_measurement.md`](benchmarks/expectations_measurement.md) |

**Use it for:** finding modules whose tests run code without asserting anything;
gating a pipeline on coverage and mutation; a free quiet pre-commit lint that
will not drown you in noise.

**Do not use it as:** a bug finder. Measured against real, already-fixed bugs it
finds almost nothing, and the LLM modes rarely produce a test that reveals a
defect. Any claim that it "finds bugs ordinary tests miss" is unsupported by the
benchmarks in this repository.

## Installation

```bash
pip install lmtrust

# With LLM analysis support (OpenAI, Ollama, etc.):
pip install lmtrust[analyze]

# With hypothesis property-based testing:
pip install lmtrust[hypothesis]

# Full dev setup:
pip install lmtrust[dev,analyze,hypothesis]
```

### Optional runtime dependencies

`pip install lmtrust` installs only `click`. Everything that needs more says so
up front instead of failing halfway:

| Command | Requirement | Without it |
|---|---|---|
| `audit` | an OpenAI-compatible endpoint (`--api-key`/`--base-url` or `OPENAI_API_KEY`) | falls back to **offline static heuristics** (AST checks; no PoC) |
| `audit --offline` | — | always available |
| `polish`, `heal`, `analyze`, `generate`, `run` | an OpenAI-compatible endpoint | exits with a clear `OPENAI_API_KEY not set` error — these are semantic operations with no offline substitute |
| `prove` | `pip install lmtrust[prove]` (Z3, the default backend). A custom CDCL engine can still be used by pointing `LMTRUST_SMT_PATH` at it | reports the solver is missing and exits — it never claims a proof it did not perform |
| `verify` | `mutmut` (Python), `dotnet-stryker`, `cargo-mutants`, or `mull` on `PATH` | exits with the missing-tool error |
| `xray` | Python 3.12+ for Python targets (LMTrust itself still runs on 3.10+); a C/C++ compiler for C/C++ targets | `lmtrust xray` explains what is missing; `lmtrust run --full` skips the profile and finishes the rest of the pipeline |

### Optional: xray performance profile

xray is vendored with LMTrust but is **not part of the normal pipeline**. It
measures where a program spends CPU, waiting and memory, then writes one
self-contained HTML report plus JSON. It starts only when you ask for it:

```bash
# Explicit request: profile a script (options before TARGET, program args after --)
lmtrust xray app.py -- --config prod.json
lmtrust xray --mode auto --memory app.py

# Add a profile to the full pipeline
lmtrust run src/module.py --xray --xray-mode exact

# Full run: verify, and profile only if the target is runnable and the
# analysis contains performance-related blind spots (direction D9)
lmtrust run src/module.py --full
```

`--xray` always runs the profiler. `--full` uses a conservative auto-policy: a
library module with no entry point is never profiled, and a runnable script is
profiled only when the analysis mentions performance or the source contains a
hot-loop/allocation pattern. Nothing is launched implicitly without one of
those flags. Artifacts default to `reports/xray/`; the compact hotspot table is
embedded in the LMTrust markdown/JSON report while the full xray report stays
in its own files.

### What `prove` guarantees, and what it does not

Four things keep a `PROVEN (UNSAT)` line worth trusting:

1. **Defined semantics.** Bit-vectors are **unsigned**. Z3's own comparison
   operators are signed, which would make `0 <= v <= 255` an empty range and
   turn every query into a vacuous "proof" — so the backend routes every
   comparison through the explicit unsigned primitives instead.
2. **A self-test before any result.** Each run executes known-answer queries
   (an unsigned full range must be satisfiable, `v > 200` must have a model,
   `x * 8 == x << 3` must hold, `v < 0` must be unsatisfiable). If the backend
   disagrees, `prove` refuses to report anything and exits 2.
3. **Explicit trust.** `prove` imports the spec files it discovers, so it will
   not do that without `--trust-specs`.
4. **Bounds must fit the bit-width.** `verify_integer_bounds` rejects a range
   that does not fit the declared width (and any negative lower bound). Without
   that check `0 <= v <= 1000` at 8 bits is a truncated range, and an empty one
   makes every query vacuously `UNSAT` — the tool would print "proven" for
   something it never proved.

It is not a general theorem prover: the variable types, bit-widths and bounds
come from your spec, so the proof is only as complete as that description. A
`SAT` answer is a concrete counterexample worth reading; `UNKNOWN` means the
backend gave up and proves nothing. Arithmetic wraps at the declared width, and
constants inside a condition are truncated to it too — `v > 300` at 8 bits is
`v > 44`. That is bit-vector semantics, not Python's.

## Quick Example

```bash
# 1. Audit logic, bugs, and inconsistencies (with PoC):
#    Works offline — without an API key this falls back to static heuristics.
lmtrust audit src/mymodule.py --severity high

# 2. Code polish, contract hardening, and refactoring diff:
lmtrust polish src/mymodule.py --focus contracts --diff

# 3. Closed-loop self-healing (Bug -> PoC -> Patch -> Verify):
lmtrust heal src/mymodule.py --apply

# 4. Formally prove invariants & equivalence (Mode E, Z3 backend):
#    pip install lmtrust[prove] --trust-specs is needed because prove imports
#    the spec files it finds (that is arbitrary code execution).
lmtrust prove examples/ --bits 32 --trust-specs

# 5. Run full test generation pipeline on a source file:
lmtrust run src/mymodule.py --base-url http://localhost:11434/v1 --model qwen2.5-coder:7b

# 6. Check test coverage matrix:
lmtrust coverage tests/test_mymodule.py

# 7. Scaffold test skeletons from source (Python, C#, Rust, C++):
lmtrust scaffold src/mymodule.py --layers L0,L1,L4,L9

# 8. Optional runtime profile (xray; never started implicitly):
lmtrust xray app.py -- --config prod.json
```

## What it is

LMTrust is a methodology and LLM skill that systematically finds blind spots in code and generates violating tests for each of them.

**Ordinary tests ask:** "Does the code do what it should?"

**Blind spot tests ask:** "What does the code do that it SHOULD NOT? What assumptions does it make? What happens when they break? What is NOT tested?"

## Architecture

LMTrust uses an **11-layer × 10-direction coverage matrix** (110 cells) to systematically categorize test coverage:

- **Layers (L0–L9 + L4b):** Smoke, Contract, Boundary, Property, Adversarial, Fallback, State, Cross-System, Compositional, Temporal, Negative Space
- **Directions (D1–D10):** Range, State/Transition, Scale, Error Handling, Resource, Concurrency, Contract, Security, Performance, Negative

The pipeline has 5 steps:

```
Source Code → 1. Analyze → 2. Map → 3. Generate → 4. Verify → 5. Report
```

| Step | What it does | LLM or Mechanical? |
|------|-------------|-------------------|
| Analyze | Extract assumptions and invariants from code | LLM (semantics) |
| Map | Cross-reference assumptions with coverage matrix | Mechanical |
| Generate | Create pytest tests that violate each assumption | LLM (semantics) |
| Verify | Run mutation testing (mutmut) for kill score | Mechanical |
| Report | Generate markdown/JSON report | Mechanical |

**Principle:** Framework = mechanics, LLM = semantics. The framework handles prompt construction, API calls, parsing, coverage matrices, and reporting. The LLM provides the semantic understanding of what assumptions the code makes.

## Quick Start

1. **Read `SKILL.md`** — the main file. It contains the complete methodology:
   - 11 test layers (L0–L9 + L4b)
   - 10 directions (D1–D10) + 2 named patterns
   - Decision tree for selecting layers by code type
   - 4 examples (pure function, stateful object, file I/O, external API)
   - 8 anti-patterns
   - Pre-merge checklist
   - Verification step (mutmut/Stryker)

2. **Use templates** from `templates/` — a starting point for each test layer.

3. **Run Verification** — after generating tests, verify them via mutation testing:
   - Python: `mutmut run --paths-to-mutate=<module> --tests-dir=tests/`
   - C#/.NET: `dotnet stryker --project <project>.csproj`
   - Rust: `cargo mutants`
   - C++: `mull-runner <binary>`

## Structure

```
LMTrust/
├── SKILL.md              # Main product — LLM skill
├── README.md             # This file
├── examples/             # Live specs for formal verification (e.g. spec_combat_math.py)
├── references/           # Methodology, directions, and examples
│   └── examples/         # Deep usage examples
├── templates/            # Complete 11-layer templates for all 4 languages:
│   ├── l0_smoke.py ... l9_negative_space.py  # Python
│   ├── csharp/          # C# (xUnit / FluentAssertions)
│   ├── rust/            # Rust (cargo test / proptest)
│   └── cpp/             # C++ (GoogleTest)
├── src/lmtrust/          # Python framework + CLI
│   ├── __init__.py
│   ├── analyze.py        # Assumption & Invariant extraction + Diagnostics
│   ├── audit.py          # Logic bug & vulnerability audit engine
│   ├── polish.py         # Code polish, hardening & refactoring engine
│   ├── heal.py           # Closed-loop self-healing engine (PoC -> Patch -> Verify)
│   ├── map.py            # Cross-reference assumptions → blind spots
│   ├── generate.py       # LLM-based violator tests generation
│   ├── sandbox.py        # Pytest sandbox runner for Runtime Healing
│   ├── cli.py            # CLI entry point (click)
│   ├── scaffold.py       # Test skeletons generator from AST
│   ├── verify.py         # mutmut wrapper: runner, parsing, kill score
│   ├── report.py         # Report generation (markdown/json/sarif)
│   ├── diff.py           # Git diff-aware analysis
│   └── coverage.py       # Layer × Direction matrix
├── tests/                # Framework unit tests
│   ├── conftest.py
│   ├── test_analyze.py
│   ├── test_map.py
│   ├── test_generate.py
│   ├── test_sandbox.py
│   ├── test_coverage.py
│   ├── test_verify.py
│   ├── test_report.py
│   └── test_scaffold.py
├── tests/dogfood/        # Blind-spot tests (dogfooding)
│   ├── test_analyze.py
│   ├── test_coverage.py
│   ├── test_cross_system.py   # L6+L7+L8: cross-module, compositional, temporal
│   ├── test_fallback.py       # L4b: fallback behavior
│   ├── test_generate.py
│   ├── test_map.py
│   ├── test_property.py       # L3: invariant/property tests
│   ├── test_report.py
│   ├── test_scaffold.py
│   └── test_verify.py
└── pyproject.toml        # Packaging (pip install -e .)
```

## CLI (Phase 2)

```bash
# Installation
pip install -e ".[dev]"

# Scaffold: extract functions from .py, generate test skeletons
lmtrust scaffold <file.py> [--output tests/] [--layers L0,L1,L4,L9]

# Coverage: show Layer × Direction matrix for a test file
lmtrust coverage <test_file.py> [--format markdown|json]

# Verify: run mutmut on a module, report kill score
lmtrust verify <module> [--tests-dir tests/] [--kill-threshold 0.5]

# Probe: call each function with edge-case arguments and report what actually
#   breaks — uncaught exceptions the docstring does not declare, and return values
#   that contradict the annotation. No model, no API key, no network.
#   --trust is required because it imports and executes the module.
lmtrust probe <module.py> --trust [--json probe.json]

# Measure: line coverage AND mutation score on one page, with a diagnosis.
#   Two axes on purpose: coverage without a mutation score hides weak
#   assertions; a mutation score without coverage hides untouched code.
lmtrust measure <source.py> --tests tests/test_source.py [--mutations] \
                [--format text|markdown|json] [-o report.md]

# Generate: feeds the project's own docstrings and existing tests into the prompt.
#   Measured on 14 defects the suite misses this did NOT improve detection
#   (6/14 against 9/14 without), so treat it as an experiment, not a default.
lmtrust generate <source.py> --expectations tests/ [-t tests/test_source.py]

# Gate: fail the build on thresholds. Exit 0 = pass, 1 = breach.
#   Every check is optional; only the ones you pass are enforced.
lmtrust gate <path> --tests tests/ [--min-coverage 80] [--max-high 0] \
                    [--min-mutation 60] [--json gate.json]

# Audit: logic defects, inconsistencies, vulnerabilities (Mode B)
#   With credentials: semantic LLM audit. Without: offline static heuristics.
#   --offline forces the heuristic pass even when credentials are present.
lmtrust audit <file_or_dir> [--severity high] [--offline] \
              [--format text|markdown|json|sarif] [-o report.sarif]

# Analyze: extract assumptions and invariants via LLM (Step 1)
#   Requires OPENAI_API_KEY or --base-url. Install: pip install lmtrust[analyze]
lmtrust analyze <file.py> [--model gpt-4o-mini] [--format markdown|json] [--output report.md]

# Map: assumptions → blind spots (Step 2) — cross-reference with coverage matrix
lmtrust map <file.py> [--test-file tests/test_foo.py] [--format markdown|json] [--output blind_spots.md]

# Generate: generate violating tests for blind spots (Step 3)
lmtrust generate <file.py> [--test-file tests/test_foo.py] [--output tests/] [--model gpt-4o-mini]

# Report: generate report
lmtrust report <file.py> [--format markdown|json] [--test-file tests/test_foo.py]

# Run: full pipeline in one command (Analyze → Map → Generate → [Verify] → Report)
#   Requires OPENAI_API_KEY or --base-url. Install: pip install lmtrust[analyze]
#   --runtime-heal: run generated tests in sandbox, heal ERRORs
lmtrust run <file.py> [--test-file tests/test_foo.py] [--output tests/] \
           [--report report.md] [--verify] [--model gpt-4o-mini] [--base-url URL] \
           [--format markdown|json] [--runtime-heal] [--heal-retries 3]

# Example with Ollama:
lmtrust run src/lmtrust/coverage.py --base-url http://localhost:11434/v1 \
           --model qwen2.5-coder:7b -o reports/generated -r reports/demo.md
```

### Pipeline (5 steps)

```
Code → 1. Analyze → 2. Map → 3. Generate → 4. Verify → 5. Report
```

| Step | CLI | Module | What it does |
|-----|-----|--------|------------|
| 1. Analyze | `lmtrust analyze` | `analyze.py` | LLM extracts assumptions and invariants |
| 2. Map | `lmtrust map` | `map.py` | Cross-reference with coverage matrix → blind spots |
| 3. Generate | `lmtrust generate` | `generate.py` | LLM generates violator tests |
| 4. Verify | `lmtrust verify` | `verify.py` | mutmut: kill score |
| 5. Report | `lmtrust report` | `report.py` | Markdown/JSON report |
| **All** | **`lmtrust run`** | **all** | **Full pipeline in one command** |

### Analyze (LLM-based)

The `analyze` command sends code to the LLM with the SKILL.md context (assumptions table, layers, directions) and gets a structured JSON. The framework provides the mechanics (prompt, API call, parsing, formatting) — the LLM provides semantics.

Provider-agnostic: any OpenAI-compatible endpoint via `--base-url` (Ollama, LM Studio, Azure). For custom integrations — `CallableProvider`.

### Map (Step 2)

The `map` command takes assumptions from `analyze` (where the LLM already determined `suggested_layer`, `suggested_direction`, `severity`) and cross-references them with the coverage matrix. Uncovered cells = blind spots. Mechanics without heuristics — all semantics come from the LLM.

### Generate (Step 3)

The `generate` command takes uncovered blind spots from `map` and asks the LLM to generate actual pytest tests that violate each assumption. The tests **must fail** — this is how blind spots are found. Each test gets a `@pytest.mark.lmtrust` marker.

### Runtime Healing (Phase 5)

The `--runtime-heal` flag in the `run` command executes generated tests in a pytest sandbox right inside the pipeline. If tests crash with an `ERROR` (bad imports, missing fixtures, wrong mocks), the errors are sent back to the LLM for fixing. The cycle repeats until success or up to `--heal-retries` attempts.

**Important:** Only `ERROR`s (the test itself is broken) are healed. `FAILED`s (blind spot found — test failed on an assertion) are NOT healed — this is the goal of the testing.

```bash
# Example with Runtime Healing:
lmtrust run src/mymodule.py --base-url http://localhost:11434/v1 \
           --model kimi-k2.7-code:cloud --runtime-heal --heal-retries 3
```

### Coverage markers

For accurate coverage tracking, use pytest markers in your tests:

```python
@pytest.mark.lmtrust(layer="L4", direction="D1")
def test_nan_crit(self):
    ...
```

`lmtrust coverage` parses markers from AST — reliable, without false positives. If markers are missing, a fallback is used: class name → layer, method name → direction.

## Test Layers

| Layer | Question | Blind Spot |
| ------ | -------- | ------------- |
| L0: Smoke | Is it alive at all? | Code doesn't run |
| L1: Contract | Does it do what it says? | Violates contract |
| L2: Boundary | What happens at the edges? | Breaks at boundaries |
| L3: Property | What is ALWAYS true? | Violates invariants |
| L4: Adversarial | What if assumptions are false? | Breaks upon violation |
| L4b: Fallback | What when the happy path is unavailable? | Fallback breaks |
| L5: State | Are all states reachable? | Breaks on transitions |
| L6: Cross-System | Does A+B break? | Interaction fails |
| L7: Compositional | Do two things break at once? | Combination of failures |
| L8: Temporal | Does order matter? | Breaks in different order |
| L9: Negative Space | What should NOT happen? | Does unintended things |

## Kern Gate Integration

For critical mathematical and business logic — use [Kern Gate](https://pypi.org/project/kern-gate/) for formal verification of contracts and invariants. LMTrust supplements it.

## Limitations

Worth knowing before you rely on this:

- **The semantic modes need a model.** `analyze`, `audit` (deep), `polish`,
  `heal`, `generate` and `run` send your source to an LLM endpoint. Their output
  is bounded by that model, not by the framework.
- **The offline heuristics are a floor, not a substitute.** They catch defects
  provable from the syntax tree, and follow taint across one function boundary —
  one level, one file, no aliasing or field sensitivity. That is not CodeQL, and
  it cannot see a wrong business rule.
- **`prove` proves only what the spec states.** Variable types, bit-widths and
  bounds come from your spec; a `SAT` answer is a counterexample, `UNKNOWN`
  proves nothing.
- **Accuracy here is measured on a hand-written corpus**
  (`benchmarks/README.md`), so precision/recall figures describe the rules, not
  real-world defect detection. No independent benchmark has been run yet.
- **Generated tests are model output.** They run in a temp directory, not an
  OS-level sandbox — see [SECURITY.md](SECURITY.md).

## License

MIT

---

# LMTrust — Глубокое тестирование слепых зон (Русский)

> Система глубокого тестирования «слепых зон» — находит ошибки, недоступные обычным тестам: нарушение неявных предположений, композиционные сбои, негативное пространство.

## Installation / Установка

```bash
pip install lmtrust

# С поддержкой LLM анализа (OpenAI, Ollama, и т.д.):
pip install lmtrust[analyze]

# С hypothesis (property-based тестирование):
pip install lmtrust[hypothesis]

# Полный набор для разработки:
pip install lmtrust[dev,analyze,hypothesis]
```

### Опциональные зависимости времени выполнения

`pip install lmtrust` ставит только `click`. Всё остальное требует явного
источника и говорит об этом сразу, а не падает на середине:

| Команда | Что нужно | Если нет |
|---|---|---|
| `audit` | OpenAI-совместимый endpoint (`--api-key`/`--base-url` или `OPENAI_API_KEY`) | уходит в **оффлайн-эвристики** (проверки по AST; без PoC) |
| `audit --offline` | — | доступна всегда |
| `polish`, `heal`, `analyze`, `generate`, `run` | OpenAI-совместимый endpoint | завершается понятной ошибкой `OPENAI_API_KEY not set` — это семантические операции, оффлайн-замены нет |
| `prove` | `pip install lmtrust[prove]` (Z3 — бэкенд по умолчанию). Свой CDCL-солвер подключается через `LMTRUST_SMT_PATH` | сообщает об отсутствии солвера и выходит — никогда не выдаёт доказательство, которого не выполнял |
| `verify` | `mutmut` (Python), `dotnet-stryker`, `cargo-mutants` или `mull` в `PATH` | выходит с ошибкой об отсутствующем инструменте |

## Быстрый пример

```bash
# Полный пайплайн для файла (требует LLM):
lmtrust run src/mymodule.py --base-url http://localhost:11434/v1 --model qwen2.5-coder:7b

# Матрица покрытия:
lmtrust coverage tests/test_mymodule.py

# Генерация скелетов тестов:
lmtrust scaffold src/mymodule.py --layers L0,L1,L4,L9
```

## Что это

LMTrust — методология и скилл для LLM, который систематически находит слепые зоны в коде и генерирует тесты-нарушители для каждой из них.

**Обычные тесты спрашивают:** «Код делает то, что должен?»

**Blind spot тесты спрашивают:** «Что код делает, чего НЕ должен? Какие предположения он делает? Что происходит, когда они ломаются? Что НЕ тестируется?»

## Architecture (Архитектура)

LMTrust uses an **11-layer × 10-direction coverage matrix** (110 cells) to systematically categorize test coverage:

- **Слои (L0–L9 + L4b):** Smoke, Contract, Boundary, Property, Adversarial, Fallback, State, Cross-System, Compositional, Temporal, Negative Space
- **Направления (D1–D10):** Range, State/Transition, Scale, Error Handling, Resource, Concurrency, Contract, Security, Performance, Negative

Пайплайн состоит из 5 шагов:

```
Исходный код → 1. Analyze → 2. Map → 3. Generate → 4. Verify → 5. Report
```

| Шаг | Что делает | LLM или Механика? |
|------|-------------|-------------------|
| Analyze | Извлекает предположения и инварианты | LLM (семантика) |
| Map | Сверяет предположения с матрицей | Механика |
| Generate | Создаёт тесты-нарушители | LLM (семантика) |
| Verify | Мутационное тестирование (mutmut) | Механика |
| Report | Генерация отчётов | Механика |

**Принцип:** Фреймворк = механика, LLM = семантика. Фреймворк берет на себя промпты, API, парсинг и матрицы. LLM дает семантическое понимание логики.

## Быстрый старт

1. **Прочитай `SKILL.md`** — главный файл. Содержит полную методологию:
   - 11 слоёв тестов (L0–L9 + L4b)
   - 10 направлений (D1–D10) + 2 именованных паттерна
   - Дерево решений для выбора слоёв по типу кода
   - 4 примера (чистая функция, stateful объект, файловый I/O, внешний API)
   - 8 антипаттернов
   - Pre-merge checklist
   - Шаг Verification (mutmut/Stryker)

2. **Используй шаблоны** из `templates/` — отправная точка для каждого слоя тестов.

3. **Запусти Verification** — после генерации тестов, проверь их через мутационное тестирование:
   - Python: `mutmut run --paths-to-mutate=<module> --tests-dir=tests/`
   - C#/.NET: `dotnet stryker --project <project>.csproj`

## Структура

```
LMTrust/
├── SKILL.md              # Главный продукт — скилл для LLM
├── README.md             # Этот файл
├── references/
│   └── examples/         # Примеры использования
├── templates/            # Python-шаблоны для каждого слоя
├── src/lmtrust/          # Phase 2 — Python фреймворк + CLI
│   ├── analyze.py        # LLM-based извлечение предположений (Step 1)
│   ├── map.py            # Cross-reference assumptions → blind spots (Step 2)
│   ├── generate.py       # LLM-based генерация тестов-нарушителей (Step 3)
│   ├── sandbox.py        # Pytest sandbox runner для Runtime Healing
│   ├── cli.py            # CLI entry point (click)
│   ├── scaffold.py       # Генератор тестовых скелетов из AST
│   ├── verify.py         # mutmut wrapper: запуск, парсинг, kill score
│   ├── report.py         # Генерация отчётов (markdown/json)
│   └── coverage.py       # Матрица Layer × Direction
├── tests/                # Unit-тесты фреймворка
└── tests/dogfood/        # Blind-spot тесты (dogfooding)
```

## CLI (Phase 2)

```bash
# Установка
pip install -e ".[dev]"

# Scaffold: извлечь функции из .py, сгенерировать скелет тестов
lmtrust scaffold <file.py> [--output tests/] [--layers L0,L1,L4,L9]

# Coverage: показать матрицу Layer × Direction для тестового файла
lmtrust coverage <test_file.py> [--format markdown|json]

# Verify: запустить mutmut на модуле, отчёт kill score
lmtrust verify <module> [--tests-dir tests/] [--kill-threshold 0.5]

# Analyze: извлечь предположения и инварианты через LLM (Step 1)
#   Требует OPENAI_API_KEY или --base-url. Установите: pip install lmtrust[analyze]
lmtrust analyze <file.py> [--model gpt-4o-mini] [--format markdown|json] [--output report.md]

# Map: предположения → слепые зоны (Step 2) — сверка с coverage matrix
lmtrust map <file.py> [--test-file tests/test_foo.py] [--format markdown|json] [--output blind_spots.md]

# Generate: сгенерировать тесты-нарушители для слепых зон (Step 3)
lmtrust generate <file.py> [--test-file tests/test_foo.py] [--output tests/] [--model gpt-4o-mini]

# Report: сгенерировать отчёт
lmtrust report <file.py> [--format markdown|json] [--test-file tests/test_foo.py]

# Run: полный пайплайн в одной команде (Analyze → Map → Generate → [Verify] → Report)
#   Требует OPENAI_API_KEY или --base-url. Установите: pip install lmtrust[analyze]
#   --runtime-heal: запуск сгенерированных тестов в песочнице, лечение ERROR-ошибок
lmtrust run <file.py> [--test-file tests/test_foo.py] [--output tests/] \
           [--report report.md] [--verify] [--model gpt-4o-mini] [--base-url URL] \
           [--format markdown|json] [--runtime-heal] [--heal-retries 3]
```

### Analyze (LLM-based)

Команда `analyze` отправляет код в LLM с контекстом SKILL.md и получает структурированный JSON. Фреймворк предоставляет механику (промпт, API-вызов, парсинг, форматирование) — LLM обеспечивает семантику. Поддерживается любой OpenAI-совместимый endpoint через `--base-url`.

### Map (Step 2)

Команда `map` берёт предположения из `analyze` и сверяет с coverage matrix. Непокрытые ячейки = слепые зоны. Механика без эвристик — вся семантика от LLM.

### Generate (Step 3)

Команда `generate` просит LLM сгенерировать реальные pytest-тесты, которые нарушают каждое предположение. Тесты **должны падать** — так находятся слепые зоны.

### Runtime Healing (Phase 5)

Флаг `--runtime-heal` запускает сгенерированные тесты в песочнице pytest. Если тесты падают с `ERROR` (ошибки импортов, отсутствующие фикстуры), ошибки отправляются обратно в LLM для исправления. `FAILED` (найденная слепая зона) НЕ лечатся — это цель тестирования.

### Coverage markers

Для точного отслеживания покрытия используйте pytest markers в тестах:

```python
@pytest.mark.lmtrust(layer="L4", direction="D1")
def test_nan_crit(self):
    ...
```

## Слои тестов

| Слой | Вопрос | Слепая зона |
| ------ | -------- | ------------- |
| L0: Smoke | Оно вообще живое? | Код не запускается |
| L1: Contract | Делает то, что говорит? | Нарушает контракт |
| L2: Boundary | Что на краях? | Ломается на границах |
| L3: Property | Что ВСЕГДА истинно? | Нарушает инварианты |
| L4: Adversarial | Что если предположения — ложь? | Ломается при нарушении |
| L4b: Fallback | Что когда основной путь недоступен? | Fallback ломается |
| L5: State | Все ли состояния достижимы? | Ломается при переходах |
| L6: Cross-System | A+B ломается? | Взаимодействие проваливается |
| L7: Compositional | Две вещи ломаются одновременно? | Комбинация сбоев |
| L8: Temporal | Зависит ли порядок? | Ломается в другом порядке |
| L9: Negative Space | Что НЕ должно происходить? | Делает лишнее |

## Интеграция с Kern Gate

Для критической математической и бизнес логики — используй [Kern Gate](https://pypi.org/project/kern-gate/) для формальной верификации контрактов и инвариантов. LMTrust дополняет.

## Лицензия

MIT
