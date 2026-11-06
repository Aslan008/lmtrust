# LMTrust Phase 2 — Implementation Plan

## Порядок (по рекомендации анализа)
1. pyproject.toml + __init__.py
2. coverage.py — pytest markers (не keyword эвристики)
3. verify.py — mutmut wrapper (unit tests мокают subprocess)
4. report.py — markdown/json отчёты
5. scaffold.py — --layers primary, AST fallback с предупреждением
6. cli.py — click entry point
7. tests/ — dogfood тесты для каждого модуля
8. conftest.py — регистрация pytest markers

## Ключевые решения (из анализа)
- coverage.py: `@pytest.mark.lmtrust(layer="L4", direction="D1")` вместо keyword эвристик
- verify.py: unit tests мокают subprocess, integration test помечен `@pytest.mark.slow`
- scaffold.py: `--layers` как primary, AST-эвристики как fallback с ⚠️ предупреждением
- Шаблоны содержат реальные assertions (не pass-заглушки)