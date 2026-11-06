# LMTrust Phase 2 — Python Framework + CLI

## Контекст

Phase 1 (SKILL.md + references + templates) завершён и установлен как навык Argent.
Phase 2 — Python-фреймворк, автоматизирующий механические части pipeline SKILL.md.

**Принцип:** SKILL.md — методология (для LLM). Фреймворк — автоматизация (для CLI/CI).
Фреймворк НЕ заменяет LLM-анализ, а автоматизирует то, что механично:

1. **Scaffold** — извлечение сигнатур функций из .py файла, генерация тестового скелета из шаблонов
2. **Verify** — запуск mutmut, парсинг результатов, отчёт kill score
3. **Report** — структурированный отчёт по результатам анализа + верификации
4. **Coverage** — матрица Layer × Direction, отслеживание покрытых/непокрытых категорий

**Что фреймворк НЕ делает** (это работа LLM через SKILL.md):
- Analyze (извлечение предположений) — семантический анализ, нужен LLM
- Generate (написание тестов) — семантическая генерация, нужен LLM
- Map (картирование слепых зон) — семантический анализ, нужен LLM

## Архитектура

```
LMTrust/
├── SKILL.md                      # Phase 1 (готово)
├── references/                   # Phase 1 (готово)
├── templates/                    # Phase 1 (готово)
├── src/lmtrust/                  # Phase 2 — Python пакет
│   ├── __init__.py
│   ├── cli.py                    # CLI entry point (click)
│   ├── scaffold.py               # Извлечение сигнатур + генерация скелета тестов
│   ├── verify.py                 # mutmut wrapper: запуск, парсинг, kill score
│   ├── report.py                 # Генерация отчётов (markdown/json)
│   └── coverage.py               # Матрица Layer × Direction
├── tests/                        # Тесты самого фреймворка (dogfood)
│   ├── test_scaffold.py
│   ├── test_verify.py
│   ├── test_report.py
│   └── test_coverage.py
├── pyproject.toml                # Packaging (pip install -e .)
└── README.md                     # Обновить: + CLI документация
```

## Команды CLI

```bash
# Scaffold: извлечь функции из .py, сгенерировать скелет тестов
lmtrust scaffold <file.py> [--output tests/] [--layers L0,L1,L4,L9]

# Verify: запустить mutmut на модуле + тестах, отчёт kill score
lmtrust verify <module> [--tests-dir tests/] [--kill-threshold 0.5]

# Report: сгенерировать отчёт из результатов scaffold + verify
lmtrust report <file.py> [--format markdown|json] [--output report.md]

# Coverage: показать матрицу Layer × Direction для тестового файла
lmtrust coverage <test_file.py>
```

## Модули

### 1. scaffold.py — генератор тестовых скелетов

**Вход:** Python файл (например `damage_module.py`)
**Выход:** `test_damage_module.py` с классами тестов из шаблонов

**Логика:**
1. Парсит .py файл через `ast` — извлекает имена функций, классов, параметры
2. По дереву решений (из SKILL.md) определяет подходящие слои
   - Есть классы с state → +L5, +L4b
   - Есть file I/O → +L6, +L4b
   - Чистые функции → +L2, +L3, +L4
3. Загружает шаблоны из `templates/l*.py`
4. Подставляет имя функции/класса в шаблоны
5. Записывает готовый `test_<module>.py`

**Что НЕ делает:** не пишет assertions (это работа LLM через SKILL.md).
Она создаёт структуру с placeholder-комментариями, готовую для LLM-дописывания.

### 2. verify.py — mutmut wrapper

**Вход:** имя модуля + директория тестов
**Выход:** kill score, список непойманных мутаций

**Логика:**
1. Запускает `mutmut run --paths-to-mutate=<module> --tests-dir=<dir>` через subprocess
2. Парсит `mutmut results` — извлекает killed/survived/timeout
3. Считает kill score = killed / total
4. Возвращает структурированный результат

**Для C#/.NET:** `dotnet stryker --project <project>.csproj` — парсит JSON отчёт Stryker.

### 3. report.py — генератор отчётов

**Вход:** результаты scaffold + verify (JSON)
**Выход:** markdown или JSON отчёт

**Формат markdown:**
```markdown
# LMTrust Report for <module>

## Summary
- Functions analyzed: 3
- Test classes generated: 8 (L0, L1, L2, L4, L4b, L5, L7, L9)
- mutmut kill score: 78% (12/15 killed)

## Coverage Matrix
     L0  L1  L2  L3  L4  L4b L5  L6  L7  L8  L9
D1   ✓   ✓   ✓   ✓   ✓   —   —   —   ✗   ✗   ✓
D2   —   —   —   —   —   —   ✓   —   —   —   —
...

## Uncovered blind spots
- L3 × D10: no property test for invariant "result >= 0"
- L7 × D4: no compositional failure test
- L8 × D6: no temporal ordering test
```

### 4. coverage.py — матрица покрытия

**Вход:** тестовый файл (.py)
**Выход:** матрица 11×10 (Layer × Direction) с отметками покрытых ячеек

**Логика:**
1. Парсит тестовый файл через `ast`
2. Ищет классы `TestSmoke`, `TestContract`, `TestEdgeCases`, `TestProperties`, и т.д.
3. По имени класса определяет Layer (L0–L9 + L4b)
4. По содержимому тестов определяет Direction (D1–D10) — эвристики:
   - `math.isfinite`, `float('nan')` → D1
   - `state`, `dead`, `alive` → D2
   - `patch`, `raises` → D4
   - `@given` → D10 (property)
5. Возвращает матрицу покрытых ячеек

## Зависимости

- **click** — CLI framework
- **ast** (stdlib) — парсинг Python файлов
- **mutmut** — mutation testing (external, не встроен)
- **pytest** — запуск тестов (external)

## План реализации (4 шага)

### Шаг 1: scaffold.py + pyproject.toml
- `pyproject.toml` с зависимостями (click)
- `scaffold.py` — ast-парсинг, извлечение функций, генерация скелета
- Тест: `scaffold damage_module.py` → `test_damage_module.py` с правильной структурой

### Шаг 2: coverage.py
- Парсинг тестового файла, определение Layer × Direction
- Тест: `coverage templates/l4_adversarial.py` → матрица с L4 покрытым

### Шаг 3: verify.py
- mutmut wrapper: запуск, парсинг, kill score
- Тест: `verify` на templates/ → kill score

### Шаг 4: cli.py + report.py
- CLI entry point с командами scaffold/verify/report/coverage
- report.py — генерация markdown отчёта
- Тест: полный pipeline `scaffold → verify → report`