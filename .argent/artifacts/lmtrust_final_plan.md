# LMTrust — Deep Blind Spot Testing Framework
## Единый финальный план проекта

---

## Оглавление

1. [Видение и Философия](#1-видение-и-философия)
2. [Трёхмерная архитектура](#2-трёхмерная-архитектура)
3. [Слои (L0–L9 + L4b)](#3-слои-l0–l9--l4b)
4. [Направления (D1–D12)](#4-направления-d1–d12)
5. [Матрица Layer × Direction](#5-матрица-layer--direction)
6. [Assumption Extraction Engine](#6-assumption-extraction-engine)
7. [Blind Spot Mapper](#7-blind-spot-mapper)
8. [Test Generation Pipeline](#8-test-generation-pipeline)
9. [Verification — валидация тестов](#9-verification--валидация-тестов)
10. [Антипаттерны (AP1–AP8)](#10-антипаттерны-ap1–ap8)
11. [Pre-Merge Checklist](#11-pre-merge-checklist)
12. [Интеграция с Kern Gate](#12-интеграция-с-kern-gate)
13. [LLM Skill Interface (SKILL.md)](#13-llm-skill-interface-skillmd)
14. [CLI Interface](#14-cli-interface)
15. [Структура проекта](#15-структура-проекта)
16. [Фазы реализации](#16-фазы-реализации)
17. [Пример: полный прогон](#17-пример-полный-прогон)
18. [Риски и ограничения](#18-риски-и-ограничения)
19. [Отличия от существующих систем](#19-отличия-от-существующих-систем)

---

## 1. Видение и Философия

### Проблема

Даже тщательно написанные тесты пропускают ошибки. Не потому, что тесты плохие, а
потому что они разделяют **слепые пятна** с реализацией:

- Тест проверяет, что код делает то, что должен — но не проверяет, что он **не делает
  того, чего не должен**
- Тест строится на тех же неявных предположениях, что и реализация
- Тест проверяет поведение в нормальных условиях — но не при **нарушении
  предположений**
- Тест проверяет компоненты изолированно — но не их **взаимодействие**
- Тест проверяет, что функция работает — но не что она **продолжает работать при
  cascading failures**
- Тест проверяет «счастливый путь» и несколько краёв — но не **всё пространство
  состояний**
- Тест проверяет, что код делает — но не **что он НЕ делает** (негативное пространство)
- Тест проверяет, что правильный результат получен — но не **в правильном ли месте**
- Тест проверяет каждый слой — но не **преобразование данных между слоями**

### Решение

LMTrust — система тестирования, которая систематически атакует слепые зоны:

1. **Извлекает предположения** из кода (неявные контракты, которые код считает
   истинными)
2. **Картирует негативное пространство** — что не протестировано, какие предположения
   не проверены
3. **Генерирует тесты-нарушители** — тесты, которые целенаправленно ломают
   предположения
4. **Композирует сбои** — тестирует, что происходит при одновременных независимых
   отказах
5. **Валидирует тесты мутациями** — если тест не ловит мутацию кода, он бесполезен
6. **Проверяет негативное пространство** — что то, чего не должно быть, не происходит
7. **Тестирует fallback-пути** — что происходит, когда основной путь недоступен
8. **Верифицирует кросс-слойную консистентность** — преобразования между слоями

### Ключевой принцип

> **Обычные тесты спрашивают: «Код делает то, что должен?»**
> **Blind spot тесты спрашивают: «Что код делает, чего НЕ должен? Какие
> предположения он делает? Что происходит, когда они ломаются? Что НЕ
> тестируется? Попал ли результат в правильное место? Корректно ли данные
> преобразуются между слоями?»**

### Три режима использования

| Режим | Пользователь | Интерфейс |
|-------|-------------|-----------|
| **LLM Skill** | AI-модель (GPT, Claude, и др.) | SKILL.md — инструкции для генерации тестов |
| **CLI Analysis** | Разработчик | `lmtrust analyze <path>` — анализ и предложения |
| **Automated Gen** | CI/CD pipeline | `lmtrust generate <path>` — автогенерация + прогон |
| **Manual Checklist** | Тестировщик-человек | Чек-лист по слоям и направлениям |

---

## 2. Трёхмерная архитектура

Система имеет три ортогональных измерения. Каждый тест находится на пересечении
слоя × направления × режима.

```
         Слои (вертикаль — глубина)
         L0 → L9 (+ L4b)
          |
          |    Направления (горизонталь — охват)
          |    D1 → D12
          |   /
          |  /
          | /
          +------------------→ Режимы (применение)
                              M1 → M4
```

Пересечение Layer × Direction даёт конкретную категорию тестов. Например:
- **L4 (Adversarial) × D1 (Math)** = «Что происходит при нарушении математических
  предположений (неотрицательность, диапазон)?»
- **L7 (Compositional) × D4 (Error Handling)** = «Что происходит, когда две системы
  падают одновременно во время обработки ошибок?»
- **L9 (Negative Space) × D3 (Data Integrity)** = «Проверить, что данные никогда не
  повреждаются молча»

Итого: **11 слоёв (+1 подслой) × 12 направлений = 132+ категории тестов**.

---

## 3. Слои (L0–L9 + L4b)

Каждый слой атакует определённый класс слепых зон. Слои расположены по возрастанию
глубины: от «вообще работает?» до «тесты сами по себе валидны?».

### L0: Smoke / Existence — «Оно вообще живое?»

**Слепая зона:** Код не запускается, не импортируется, падает на пустом вызове.

**Что тестирует:**
- Модуль импортируется без ошибок
- Функция вызывается с минимальным валидным входом и не падает
- Класс инстанцируется
- Возвращается значение (не `None` когда не должно)
- Нет исключений на тривиальном пути

**Пример:**
```python
def test_smoke_import():
    import my_module  # ImportError = катастрофа
def test_smoke_call():
    result = calculate_damage(100, 20, 1.0)
    assert result is not None  # не молчаливый None
```

---

### L1: Contract / Functional — «Оно делает то, что говорит?»

**Слепая зона:** Код работает на типичных входах, но нарушает свой собственный
контракт.

**Что тестирует:**
- Документированные примеры (input → expected output)
- Возвращаемый тип соответствует контракту
- Побочные эффекты соответствуют спецификации
- Контракт не нарушается при вариациях «нормальных» входов

**Пример:**
```python
def test_contract_damage():
    assert calculate_damage(100, 20, 1.0) == 90.0
    assert calculate_damage(100, 20, 2.0) == 180.0
    assert isinstance(calculate_damage(100, 20, 1.0), float)
```

---

### L2: Boundary / Edge — «Что на краях?»

**Слепая зона:** Код работает в середине диапазона, но ломается на границах.

**8 обязательных граничных условий для каждого параметра:**

| # | Условие | Пример |
|---|---------|--------|
| 1 | Пустой ввод | `""`, `[]`, `None` |
| 2 | Один элемент | файл из 1 строки, список из 1 элемента |
| 3 | Минимальное значение | `line=0`, `index=0`, `hp=0` |
| 4 | Максимальное значение | последняя строка, последний индекс |
| 5 | За пределами | `line=N+1`, `index=-1`, `hp=-10` |
| 6 | Граница включения/исключения | `end_line=N` — включает N или нет? |
| 7 | Специальные символы | BOM, CRLF, null bytes, NaN, Inf |
| 8 | Mixed | mixed encoding, mixed types, mixed line endings |

**Пример:**
```python
def test_boundary_zero():
    assert calculate_damage(0, 0, 0) == 0.0
def test_boundary_negative():
    result = calculate_damage(-10, 20, 1.0)
    assert math.isfinite(result)  # Как минимум: не краш, не NaN
def test_boundary_nan():
    result = calculate_damage(float('nan'), 20, 1.0)
    assert math.isfinite(result)
```

---

### L3: Property / Invariant — «Что ВСЕГДА должно быть истинным?»

**Слепая зона:** Код работает на конкретных входах, но нарушает инварианты на
случайных.

**Что тестирует:**
- Инварианты, которые должны выполняться ВСЕГДА (damage >= 0, shield >= 0)
- Conservation laws (HP + shield = const, XP только растёт)
- Монотонность (больше armor → меньше damage)
- Идемпотентность (f(f(x)) == f(x))
- Коммутативность/ассоциативность где применимо
- Round-trip свойства (encode → decode == identity)
- Свойства симметрии

**Пример:**
```python
@given(st.floats(min_value=0, max_value=1000),
       st.floats(min_value=0, max_value=500),
       st.floats(min_value=0, max_value=10))
def test_property_damage_nonnegative(base, armor, crit):
    result = calculate_damage(base, armor, crit)
    assert result >= 0, f"Damage {result} is negative for base={base}, armor={armor}"

@given(st.floats(min_value=0, max_value=1000),
       st.floats(min_value=0, max_value=500))
def test_property_monotonic_armor(base, armor1, armor2):
    d1 = calculate_damage(base, armor1, 1.0)
    d2 = calculate_damage(base, armor2, 1.0)
    if armor1 > armor2:
        assert d1 <= d2
```

---

### L4: Adversarial / Assumption Violation — «Что если предположения — ложь?»

**Это ключевой слой LMTrust.** Он систематически нарушает каждое неявное
предположение кода.

**Слепая зона:** Код молчаливо предполагает, что входы «правильные», и ломается при
нарушении.

**Что тестирует:**
- Отрицательные значения, когда ожидается положительное
- NaN / Inf, когда ожидается конечное число
- Пустые коллекции, когда ожидается непустая
- `None`, когда ожидается объект
- Неправильный тип, который «случайно» работает (int вместо float)
- Нарушение предусловий (вызов до инициализации)
- Нарушение постусловий (предыдущий вызов не завершился)
- Несовместимые комбинации параметров

**Пример:**
```python
def test_adversarial_negative_armor():
    # Предположение: armor >= 0. Что если armor < 0?
    result = calculate_damage(100, -20, 1.0)
    # -20 * 0.5 = -10; 100 - (-10) = 110 — броня УВЕЛИЧИВАЕТ урон!
    assert result <= 100, "Negative armor should not increase damage"

def test_adversarial_nan_crit():
    result = calculate_damage(100, 20, float('nan'))
    assert math.isfinite(result), "NaN crit multiplier must not produce NaN"

def test_adversarial_inf_base():
    result = calculate_damage(float('inf'), 20, 1.0)
    assert math.isfinite(result), "Inf base must not propagate to Inf"
```

---

### L4b: Fallback Path — «Что когда основной путь недоступен?»

**Слепая зона:** Основной путь работает, но fallback — ломается или не активируется.

**Что тестирует:**
- Fallback активируется когда должен
- Fallback возвращает корректные результаты (не пустой, не краш)
- Fallback НЕ активируется когда не должен
- Переход между основным и fallback — корректный

**Пример:**
```python
def test_fallback_damage_when_shield_system_down():
    # Основной путь: shield поглощает урон
    # Fallback: HP напрямую принимает урон
    player = Player(hp=100, shield=0)  # shield system не активна
    result = player.take_damage(30)
    assert player.hp == 70, f"Fallback failed: HP should be 70, got {player.hp}"

def test_fallback_not_activated_when_primary_available():
    player = Player(hp=100, shield=50)  # shield system активна
    player.take_damage(30)
    assert player.shield == 20, "Primary path should be used, not fallback"
    assert player.hp == 100, "HP should not be damaged when shield is active"
```

---

### L5: State Machine / Transition — «Все ли состояния достижимы?»

**Слепая зона:** Код работает в нормальной последовательности состояний, но ломается
при необычных переходах.

**Что тестирует:**
- Все достижимые состояния
- Все валидные переходы (state × event × guard)
- Недостижимые состояния (мёртвый код, недостижимые ветки)
- Циклы в графе состояний
- Корректность переходов при ошибках
- Восстановление после некорректного состояния
- Повторные переходы (idempotent state changes)

**Пример:**
```python
def test_state_dead_after_kill():
    enemy = Enemy(hp=100)
    enemy.take_damage(100)
    assert enemy.state == "dead"
    enemy.heal(50)  # Можно ли лечить мёртвого?
    assert enemy.state == "dead", "Dead enemies must not be healable"

def test_state_double_death():
    enemy = Enemy(hp=100)
    enemy.take_damage(100)
    enemy.take_damage(50)  # Уже мёртв, ещё удар
    assert enemy.hp == 0, "HP must not go below 0 for dead enemy"
```

---

### L6: Cross-System / Interaction — «A работает, B работает, но A+B ломается»

**Слепая зона:** Каждый компонент проходит свои тесты, но их взаимодействие
проваливается.

**Принцип No-Mock E2E:** Хотя бы один тест для каждой подсистемы — без единого мока.
Если хотя бы один слой замокан, тест не считается end-to-end. Исключение: мокать
только побочные эффекты, не влияющие на результат (логирование, метрики).

**Что тестирует:**
- Разделяемое мутабельное состояние
- Порядок вызовов между системами
- Побочные эффекты, невидимые изолированно
- Конфликты ресурсов (две системы хотят один ресурс)
- Состояние, изменяемое одной системой, читаемое другой
- Инварианты, которые держатся в изоляции, но нарушаются при композиции

**Пример:**
```python
def test_interaction_shield_and_heal():
    player = Player(hp=50, shield=30)
    player.take_damage(40)  # Shield: 30→0, HP: 50 (shield gating)
    player.heal(20)          # Heal: HP 50→70
    assert player.hp == 70
    assert player.shield == 0  # или shield должен регенерить?
```

---

### L7: Compositional Failure — «Что если две вещи ломаются одновременно?»

**Слепая зона:** Код обрабатывает одиночные сбои корректно, но ломается при
комбинации.

**Что тестирует:**
- Два одновременных сбоя (network down + disk full)
- Сбой во время обработки другого сбоя (error during error handling)
- Каскадные сбои (A падает → B зависит от A → B падает → C зависит от B)
- Частичные сбои (половина операции прошла, половина нет)
- Сбой при откате (rollback тоже падает)
- Сбой при восстановлении (recovery тоже падает)

**Пример:**
```python
def test_compositional_damage_during_heal_failure():
    player = Player(hp=50, shield=0)
    try:
        player.heal(float('nan'))  # NaN heal — сбой
    except:
        pass
    result = player.take_damage(30)
    assert math.isfinite(result), "State corrupted by failed heal"
```

---

### L8: Temporal / Ordering — «Зависит ли порядок от чего-то?»

**Слепая зона:** Код работает в одном порядке вызовов, но ломается в другом.

**Что тестирует:**
- Порядок вызовов (init → use → cleanup vs use → init)
- Идемпотентность при повторных вызовах
- Race conditions (concurrent access)
- Временные зависимости (timeout, delay, expiry)
- Изменение состояния с течением времени
- Order-dependent floating point (a+b+c ≠ c+b+a из-за rounding)

**Пример:**
```python
def test_temporal_heal_then_damage_vs_damage_then_heal():
    p1 = Player(hp=50, shield=30)
    p1.heal(20)
    p1.take_damage(40)

    p2 = Player(hp=50, shield=30)
    p2.take_damage(40)
    p2.heal(20)

    assert p1.hp == p2.hp, "Order independence violated"

def test_temporal_repeated_damage():
    enemy = Enemy(hp=100)
    for _ in range(1000):
        enemy.take_damage(0)  # Нулевой урон 1000 раз
    assert enemy.hp == 100, "Zero damage must not accumulate"
```

---

### L9: Negative Space / Prohibition — «Что НЕ должно происходить?»

**Слепая зона:** Код делает что-то, чего не должен, но никто не проверяет, что этого
НЕ происходит.

**Что тестирует:**
- Данные не теряются молча
- Состояние не повреждается без ошибки
- Неавторизованный доступ не разрешается
- Побочные эффекты не происходят когда не должны
- Ресурсы не утекают
- Инварианты не нарушаются молча
- Ошибки не проглатываются

**Пример:**
```python
def test_negative_no_silent_data_loss():
    player = Player(hp=100)
    player.take_damage(200)  # Больше чем HP
    assert player.hp >= 0, "HP must not go negative silently"

def test_negative_no_silent_overflow():
    result = calculate_damage(1e308, 0, 1.0)
    assert math.isfinite(result), "Overflow must not be silent"

def test_negative_heal_does_not_exceed_max():
    player = Player(hp=50, max_hp=100)
    player.heal(200)
    assert player.hp <= 100, "Heal must not exceed max HP silently"
```

---

### ~~L10: Meta / Self-Test~~ → поглощён в шаг Verification

**Изменение:** L10 убран как слой тестов. TestCanFail убран (AP4 покрывает принцип,
mutmut делает лучше). Мутационное тестирование делегировано внешним инструментам
(mutmut/Stryker). L10 не содержал тестов для написания — только инструкцию
«запусти внешний инструмент и интерпретируй». Это не категория тестов, а шаг
workflow. См. раздел Verification ниже.

> **Исходный L10 удалён.** TestCanFail убран (хрупкий, дублирует мутационное
> тестирование). Мутационное тестирование делегировано mutmut/Stryker. Принцип
> «тест должен мочь провалиться» живёт в AP4. См. раздел Verification ниже.

---

## 4. Направления (D1–D12)

Направления ортогональны слоям. Каждый тест находится на пересечении Layer × Direction.

### D1: Mathematical / Numeric
- Float precision, rounding, accumulation errors
- Integer overflow, underflow
- NaN, Inf, -Inf propagation
- Division by zero (и почти-ноль)
- Mixed-type arithmetic (int + float)
- Random number determinism
- Statistical properties (distribution, variance)

### D2: State / Transition
- State machines, lifecycle, ordering
- Unreachable/dead states
- State corruption and recovery
- Transition guards and preconditions
- Concurrent state access

### D3: Data Integrity
- Data corruption (partial writes, truncation)
- Data loss (silent, undetected)
- Consistency (invariants across data structures)
- Persistence (save/load round-trip)
- Serialization/deserialization fidelity
- Reference vs value semantics

### D4: Error Handling
- Error propagation (does the right error reach the right handler?)
- Error recovery (can the system continue after an error?)
- Error during error handling (cascading failures)
- Silent error swallowing
- Error state consistency (system in valid state after error)
- Error type correctness (right exception type)

### D5: Resource
- Memory leaks (references held after use)
- File handle leaks
- Connection leaks (database, network)
- Resource exhaustion (out of memory, disk full)
- Resource cleanup on error paths
- Resource contention (two users, one resource)

### D6: Concurrency
- Race conditions
- Deadlocks
- Atomicity violations
- Visibility (changes visible to other threads?)
- Ordering guarantees (happens-before)
- Lock-free correctness

### D7: API Contract
- Interface violations (wrong types, wrong order)
- Protocol violations (calling before init, after close)
- Backwards compatibility (old callers still work?)
- Versioning (schema changes, migration)
- Nullability contracts
- Exception contracts (what can be thrown?)

### D8: Security
- Injection (SQL, command, path traversal)
- Buffer overflow / underflow
- Privilege escalation
- Authentication bypass
- Authorization checks
- Input validation (malicious input)

### D9: Performance
- Degradation (O(n²) where O(n) expected)
- Memory growth (unbounded collections)
- Timeout behaviour
- Cold start vs warm start
- Scaling (does it work at 10x scale?)

### D10: Invariant
- Conservation laws (total = const)
- Monotonicity (value only increases/decreases)
- Idempotency (f(f(x)) == f(x))
- Symmetry (f(a,b) == f(b,a))
- Bounds (value in [min, max])
- Type invariants (always non-null, always positive)

### D11: Precision / Coordinates ✨
**Вопрос:** Указывают ли операции именно туда, куда должны?

**Концепция:** Проверяет не ЧТО произошло, а ГДЕ. Критично для файловых операций,
буферов/массивов, LSP/AST, игровых координат.

**Метод:**
- Создать структуру с уникальным маркером на каждой позиции
- Запросить операцию для позиции N
- Проверить, что результат содержит маркер N (а не N-1 или N+1)
- Для операций записи: проверить, что изменён именно маркер N

**Пример:**
```python
def test_precision_damage_applies_to_correct_enemy():
    enemies = [Enemy(hp=100), Enemy(hp=200), Enemy(hp=300)]
    apply_damage(enemies, 1, 50)  # index 1 = второй враг
    assert enemies[0].hp == 100, "Wrong enemy damaged!"
    assert enemies[1].hp == 150, "Target enemy not damaged!"
    assert enemies[2].hp == 300, "Wrong enemy damaged!"
```

### D12: Cross-Layer Consistency ✨
**Вопрос:** Корректно ли преобразуются данные между слоями?

**Концепция:** Каждый слой имеет свои конвенции (1-indexed vs 0-indexed, тип данных).
Ошибки преобразования — классический источник багов.

**Метод:**
- Идентифицировать каждый слой и его конвенцию
- Для каждого перехода — проверить, что преобразование корректно
- Проверить, что преобразование происходит ровно один раз (не дважды, не ноль)
- Проверить обратное преобразование при возврате

**Пример:**
```python
def test_cross_layer_indexing_consistency():
    ui_line = 1  # 1-indexed (UI слой)
    internal_index = ui_line - 1  # преобразование: 1→0
    file_line = internal_index  # 0-indexed (файловый слой)
    assert file_line == 0, f"Double conversion: expected 0, got {file_line}"
    result_ui_line = file_line + 1  # обратное преобразование
    assert result_ui_line == ui_line, "Round-trip conversion failed"
```

---

## 5. Матрица Layer × Direction

Полная матрица даёт 12 × 11 = 132 категории тестов (+ L4b). Не все применимы к
каждому проекту, но система должна знать об их существовании и явно отмечать, какие
неприменимы.

Ключевые пересечения:

| Layer | Direction | Что тестирует |
|-------|-----------|---------------|
| L4 Adversarial | D1 Math | Нарушение математических предположений |
| L4 Adversarial | D7 API | Нарушение контракта интерфейса |
| L4b Fallback | D4 Error | Fallback-пути при недоступности основного |
| L5 State | D2 State | Нелегальные переходы состояний |
| L6 Interaction | D3 Data | Данные, повреждаемые взаимодействием систем |
| L6 Interaction | D12 Cross-Layer | Преобразования данных между слоями |
| L7 Compositional | D4 Error | Сбой во время обработки сбоя |
| L7 Compositional | D5 Resource | Утечка ресурса при ошибке |
| L8 Temporal | D6 Concurrency | Race condition при переупорядочивании |
| L9 Negative | D3 Data | Молчаливая потеря данных |
| L9 Negative | D8 Security | Несанкционированный доступ |
| L1 Contract | D11 Precision | Операция нацелена в правильное место |
| L9 Negative | D10 Invariant | Инварианты нарушаются молча |

---

## 6. Assumption Extraction Engine

**Это ядро LMTrust и его главное новшество.**

### Концепция

Каждый кусок кода делает неявные предположения. Обычные тесты работают ВНУТРИ этих
предположений. LMTrust извлекает их и тестирует, что происходит при их нарушении.

### Типы предположений

| Тип | Пример в коде | Что нарушает |
|-----|---------------|-------------|
| **Range** | `x / y` | y ≠ 0 |
| **Type** | `x + y` | x и y одного типа |
| **Non-null** | `obj.method()` | obj ≠ None |
| **Non-empty** | `list[0]` | list непустой |
| **Initialized** | `self.x` | self.x был установлен |
| **Ordering** | `init(); use()` | init вызван до use |
| **Single-threaded** | нет блокировок | нет concurrent access |
| **Finite** | `x * y` | x, y конечные (не NaN/Inf) |
| **Non-negative** | `math.sqrt(x)` | x ≥ 0 |
| **Within bounds** | `arr[i]` | 0 ≤ i < len(arr) |
| **Monotonic** | `if x > prev_x` | x растёт |
| **Resource available** | `file.read()` | file открыт |
| **State valid** | `self.hp -= dmg` | self.hp ≥ dmg |
| **Atomic** | `a = b; c = a` | a не меняется между |

### Методы извлечения

#### 6.1 Статический анализ (Pattern-based)

Автоматическое извлечение через паттерны кода:

```
Деление (x / y, x % y)         → предполагает y ≠ 0
Индексация (arr[i])             → предполагает 0 ≤ i < len(arr)
Атрибут (obj.attr)              → предполагает obj ≠ None
Метод (obj.method())           → предполагает obj инициализирован
Сравнение (x > 0)               → предполагает x может быть ≤ 0
math.sqrt(x)                    → предполагает x ≥ 0
list[0]                         → предполагает list непустой
self.x = ...; ... self.x        → предполагает self.x установлен
```

#### 6.2 LLM-анализ (Semantic)

LLM читает код и извлекает семантические предположения:

- «Функция `calculate_damage` предполагает, что `base` неотрицательный»
- «Класс `Player` предполагает, что `take_damage` вызывается после `init`»
- «Система `inventory` предполагает, что `combat` не модифицирует инвентарь во
  время боя»
- «`heal` предполагает, что игрок жив»

#### 6.3 Invariant Discovery

Автоматическое обнаружение инвариантов:

- **Conservation:** `hp + shield` должно быть константой после damage+heal
- **Monotonicity:** `xp` только растёт
- **Bounds:** `hp` в `[0, max_hp]`
- **Idempotency:** `take_damage(0)` не меняет состояние

#### 6.4 Assumption Dependency Graph

Предположения зависят друг от друга. Граф:

```
"shield > 0" → "hp_damage == 0" (shield gating)
"hp > 0" → "player is alive"
"player is alive" → "can take_damage"
"can take_damage" → "can heal"
```

Нарушение корневого предположения (shield > 0) каскадно нарушает все зависящие.

### Выход Assumption Extraction Engine

```json
{
  "assumptions": [
    {
      "id": "A1",
      "type": "range",
      "description": "base damage >= 0",
      "source": "calculate_damage, line 3",
      "violated_by": [-1, -100, float('-inf')],
      "depends_on": [],
      "test_layer": "L4",
      "test_direction": "D1"
    }
  ],
  "invariants": [
    {
      "id": "I1",
      "description": "damage result is always >= 0",
      "test_layer": "L3",
      "test_direction": "D10"
    }
  ],
  "dependency_graph": {
    "A1": [],
    "I1": ["A1"]
  }
}
```

---

## 7. Blind Spot Mapper

### Концепция

После извлечения предположений система картирует, что НЕ протестировано.

### Что картирует

1. **Assumption Coverage** — какие предположения проверены тестами, какие нет
2. **Layer Coverage** — какие слои покрыты, какие нет
3. **Direction Coverage** — какие направления покрыты, какие нет
4. **State Coverage** — какие состояния протестированы, какие нет
5. **Negative Space** — какие запреты проверены, какие нет
6. **Combinatorial Gaps** — какие комбинации параметров не протестированы
7. **Mutation Coverage** — какие мутации не ловятся существующими тестами
8. **Precision Coverage** — какие операции проверены на точность нацеливания
9. **Cross-Layer Coverage** — какие преобразования между слоями проверены

### Выход Blind Spot Mapper

```json
{
  "blind_spots": [
    {
      "id": "BS1",
      "type": "untested_assumption",
      "description": "Assumption A2 (crit finite) is not tested",
      "severity": "high",
      "suggested_test": "L4 × D1: test calculate_damage with NaN crit_multiplier"
    },
    {
      "id": "BS2",
      "type": "missing_layer",
      "description": "Layer L7 (Compositional Failure) has zero tests",
      "severity": "medium",
      "suggested_test": "L7 × D4: test damage during failed heal"
    }
  ],
  "coverage_matrix": {
    "layers": {"L0": true, "L1": true, "L2": "partial", "L3": false, ...},
    "directions": {"D1": true, "D2": false, "D3": "partial", ..., "D11": false, "D12": false}
  }
}
```

---

## 8. Test Generation Pipeline

### Конвейер

```
Код → Извлечение предположений → Картирование слепых зон → Генерация тестов → Verification → Отчёт
```

### Шаги

1. **Analyze** — LLM-анализ кода → извлечение предположений и инвариантов
2. **Map** — картирование слепых зон, построение coverage matrix
3. **Generate** — для каждой слепой зоны генерируется тест (слои L0–L9, L4b)
4. **Verify** — запустить mutmut/Stryker, интерпретировать kill score, усилить слабые тесты
5. **Report** — что найдено, что ещё непокрыто, приоритеты

### Шаблон генерации тестов

Для каждой функции/фичи генерируется один файл с классами тестов:

```python
# test_<feature>.py

class TestSmoke:              # L0: импорт, вызов, не падает
class TestContract:           # L1 × D7: документированный контракт
class TestCoordinates:        # L1 × D11: точные координаты/позиции
class TestEdgeCases:          # L2 × D1: 8 граничных условий
class TestProperties:         # L3 × D10: инварианты на случайных входах
class TestAdversarial:        # L4 × D1-D12: нарушение предположений
class TestFallback:           # L4b × D4: fallback-пути
class TestState:              # L5 × D2: состояния и переходы
class TestIntegration:        # L6 × No-Mock: E2E без моков
class TestLayerConsistency:   # L6 × D12: кросс-слойные преобразования
class TestCompositional:      # L7 × D4: композиционные сбои
class TestTemporal:           # L8 × D6: порядок, идемпотентность
class TestNegativeSpace:      # L9 × D3: что НЕ должно происходить
# Verification — отдельный шаг workflow (не класс тестов):
#   запустить mutmut/Stryker, интерпретировать kill score, усилить слабые тесты
```

### Стратегии генерации входных данных

| Стратегия | Когда | Как |
|-----------|------|-----|
| **Boundary values** | L2 | 0, -1, max, min, NaN, Inf, empty |
| **Property-based fuzzing** | L3 | Hypothesis/QuickCheck-style random generation |
| **Assumption violation** | L4 | Значения, нарушающие конкретное предположение |
| **Fallback injection** | L4b | Отключение основного пути, проверка fallback |
| **State enumeration** | L5 | Все состояния × все события |
| **Combinatorial** | L6 | Декартово произведение параметров систем |
| **Failure injection** | L7 | Моки, patching, exception injection |
| **Ordering permutation** | L8 | Все перестановки последовательностей вызовов |
| **Negative assertion** | L9 | Проверка, что что-то НЕ происходит |
| **Known coordinates** | D11 | Уникальные маркеры на каждой позиции |

---

## 9. Verification — валидация тестов

### Концепция

Тест, который не ловит ни одну мутацию кода — не тест, а тавтология (AP4).
Verification — шаг workflow после генерации тестов: запустить внешний
мутационный инструмент, интерпретировать kill score, усилить слабые тесты.

### Инструменты

**Python:**
```bash
pip install mutmut
mutmut run --paths-to-mutate=<module> --tests-dir=tests/
mutmut results          # показать непойманные мутации
mutmut show <id>        # показать конкретную непойманную мутацию
```

**C# / .NET / Unity:**
```bash
dotnet tool install -g dotnet-stryker
dotnet stryker --project <project>.csproj
```

### Интерпретация kill score

| Kill score | Оценка | Действие |
|-----------|--------|----------|
| ≥ 80% | Отлично | Тесты сильные |
| 50–80% | Приемлемо | Проверить непойманные мутации |
| < 50% | Слабые | Каждая непойманная мутация = слепая зона в тестах |

### Что делать со слабыми тестами

1. Найти непойманную мутацию (`mutmut show <id>`)
2. Определить, какой слой/направление должен был её поймать
3. Усилить assertion: конкретное значение вместо `is not None`, точная позиция
   вместо `in result`, тип вместо `assert result`
4. Проверить, что нет AP4 (тест, который не может провалиться)
5. Перезапустить mutmut/Stryker — kill score должен вырасти

---

## 10. Антипаттерны (AP1–AP8)

Эти антипаттерны — из боевого опыта. Каждый из них — реальный баг, который
прошёл через «хорошие» тесты.

### AP1: Мокать то, что тестируешь
```python
# ПЛОХО: мок calculate_damage не проверяет логику расчёта
with patch('combat.calculate_damage', return_value=50):
    assert combat.attack(player, enemy) == 50  # Бесполезно

# ХОРОШО: реальный вызов
assert combat.attack(player, enemy) == 45  # Реальный расчёт
```

### AP2: Тестировать только happy path
```python
# ПЛОХО: только существующий текст
assert replace_in_file("old", "new")  # Что если "old" нет?

# ХОРОШО: и happy path, и failure path
assert replace_in_file("old", "new") == True
assert replace_in_file("nonexistent", "new") == False
```

### AP3: Проверять «что» вместо «где»
```python
# ПЛОХО: "REPLACED" где-то в результате — но где?
assert "REPLACED" in result

# ХОРОШО: проверяем конкретную позицию
assert result.lines[5] == "REPLACED"
assert result.lines[4] == "original_line_4"  # соседние не задеты
```

### AP4: Тест, который не может провалиться
```python
# ПЛОХО: проходит всегда
assert True
assert len(result) >= 0  # Всегда True
assert result is not None  # Почти всегда True

# ХОРОШО: конкретное значение
assert result == 90.0
assert len(result) == 3
```

### AP5: Мокать побочные эффекты, влияющие на результат
```python
# ПЛОХО: мок памяти скрывает баг в checkpoint
with patch('memory.save') as mock_save:
    checkpoint.create()

# ХОРОШО: мокаем только то, что не влияет на результат
with patch('logging.write') as mock_log:
    checkpoint.create()
    assert checkpoint.data == expected
```

### AP6: Предполагать Unix line endings
```python
# ПЛОХО: split("\n") оставляет \r на Windows
lines = content.split("\n")

# ХОРОШО: обрабатываем CRLF
lines = content.splitlines()
```

### AP7: Не проверять тип возвращаемого значения
```python
# ПЛОХО: assert result проходит для [], "", None, 0, False
assert result

# ХОРОШО: конкретный тип и значение
assert isinstance(result, float)
assert result == 90.0
```

### AP8: Тестировать реализацию, а не контракт
```python
# ПЛОХО: проверяем внутреннее состояние
assert manager._line == 9  # Приватный атрибут

# ХОРОШО: проверяем публичный контракт
assert result.line == 10  # Публичный атрибут
```

---

## 11. Pre-Merge Checklist

Конкретный, выполнимый чеклист перед мержем каждой фичи/изменения:

### Контракт и координаты
- [ ] Каждый параметр с семантическим описанием проверен контрактом (L1 × D7)
- [ ] Каждая операция с координатами проверена известными координатами (L1 × D11)
- [ ] Каждое преобразование между слоями проверено (L6 × D12)

### Границы (8 условий для каждого параметра)
- [ ] Пустой ввод (`""`, `[]`, `None`)
- [ ] Один элемент (файл из 1 строки, список из 1 элемента)
- [ ] Минимальное значение (`line=0`, `index=0`)
- [ ] Максимальное значение (последняя строка, последний индекс)
- [ ] За пределами (`line=N+1`, `index=-1`)
- [ ] Граница включения/исключения (`end_line=N` — включает N?)
- [ ] Специальные символы (BOM, CRLF, null bytes, NaN, Inf)
- [ ] Mixed (mixed encoding, mixed types, mixed line endings)

### Глубина
- [ ] Хотя бы один тест проходит полную цепочку без моков (L6 × No-Mock E2E)
- [ ] Каждый fallback-путь проверен (L4b × D4)
- [ ] Каждый найденный баг имеет регрессионный тест
- [ ] Каждый тестовый файл проверен мутационным тестированием (mutmut/Stryker)
- [ ] Каждое неявное предположение извлечено и протестировано (L4 × все D)
- [ ] Каждый инвариант проверен на случайных входах (L3 × D10)
- [ ] Хотя бы один композиционный сбой протестирован (L7 × D4)
- [ ] Хотя бы один негативный тест — что НЕ должно происходить (L9 × D3)
- [ ] Мутационная проверка — kill score ≥50% (mutmut/Stryker, шаг Verification)

---

## 12. Интеграция с Kern Gate

### Разделение ответственности

| Аспект | Kern Gate | LMTrust |
|--------|-----------|---------|
| Математическая логика | ✅ Контрактная верификация | L3/L4 как дополнение |
| Состояния | ❌ | ✅ L5 |
| Взаимодействие систем | ❌ | ✅ L6 |
| Композиционные сбои | ❌ | ✅ L7 |
| Негативное пространство | ❌ | ✅ L9 |
| Мутационная валидация | ❌ | ✅ Verification (mutmut/Stryker) |
| Формальное доказательство | ✅ Proved | ❌ |
| Точность нацеливания | ❌ | ✅ D11 |
| Кросс-слойная консистентность | ❌ | ✅ D12 |
| Fallback-пути | ❌ | ✅ L4b |

### Мост LMTrust → Kern Gate

1. LMTrust анализирует код и извлекает математические предположения
2. Генерирует `spec_<function>.py` для Kern Gate (REFERENCE, EXAMPLES, PROPERTIES,
   DOMAIN, EXHAUSTIVE)
3. Kern Gate верифицирует через свою лестницу рангов
4. Результат ранга записывается в coverage matrix LMTrust

### Мост Kern Gate → LMTrust

1. Kern Gate находит контрпример при верификации
2. LMTrust использует контрпример как тест-кейс для L1/L2
3. Если Kern Gate даёт ранг «Исчерпание», LMTrust отмечает L3 (Property) как покрытый

---

## 13. LLM Skill Interface (SKILL.md)

### Структура скилла

Скилл для LLM содержит:

1. **Когда запускать** — триггеры (написание нового кода, модификация критической
   логики, ревью)
2. **Как анализировать** — инструкция по извлечению предположений
3. **Как генерировать тесты** — шаблоны для каждого слоя
4. **Как валидировать** — шаг Verification: mutmut/Stryker, интерпретация kill score
5. **Как отчитываться** — формат слепых зон и покрытия
6. **Антипаттерны** — чего избегать
7. **Чеклист** — pre-merge checklist

### Пример инструкции из скилла

```markdown
## L4: Adversarial Test Generation

For each function under test:

1. List all implicit assumptions (range, type, non-null, non-empty, finite,
   ordering, state)
2. For each assumption, generate a test that violates it:
   - Input that violates the assumption
   - Assert that the function either handles it gracefully OR fails explicitly
   - The function must NOT silently produce wrong results
3. For each assumption, also test the boundary (value that barely satisfies)
4. Document each assumption violation: what was violated, what happened, correct?

Template:
def test_adversarial_<assumption_name>():
    """Violates assumption: <description>"""
    result = function(<violating_input>)
    assert <expected_behavior>, f"Failed: <description>"
```

---

## 14. CLI Interface

```bash
# Анализ кода — извлечение предположений и картирование слепых зон
lmtrust analyze <path> [--output report.json]

# Генерация тестов для слепых зон
lmtrust generate <path> [--layer L4] [--direction D1] [--output tests/]

# Прогон сгенерированных тестов
lmtrust run <path> [--tests-dir tests/]

# Мутационная валидация существующих тестов
lmtrust mutate <path> [--tests-dir tests/] [--kill-threshold 0.5]

# Полный отчёт покрытия
lmtrust report <path> [--format json|markdown|html]

# Интеграция с Kern Gate
lmtrust kern <path> [--gate-path C:\Users\mshat\Desktop\kern\gate.py]
```

---

## 15. Структура проекта

```
LMTrust/
├── README.md                         # Описание проекта
├── SKILL.md                          # Скилл для LLM (главный интерфейс для AI)
├── docs/
│   ├── architecture.md               # Архитектура системы
│   ├── layers.md                     # Детали 10 слоёв (L0–L9 + L4b)
│   ├── directions.md                 # Детали 10 направлений + 2 named patterns
│   ├── assumption_extraction.md       # Извлечение предположений (LLM-анализ)
│   ├── blind_spot_mapping.md          # Картирование слепых зон
│   ├── verification.md                # Шаг Verification (mutmut/Stryker)
│   ├── anti_patterns.md              # 8 антипаттернов
│   ├── kern_integration.md           # Интеграция с Kern Gate
│   └── examples/                     # Примеры для каждого слоя
│       ├── 1_pure_function.md         # calculate_damage
│       ├── 2_stateful_object.md        # Player (HP/shield/heal)
│       ├── 3_file_io.md              # save/load (CRLF, кодировки)
│       └── 4_external_api.md          # HTTP-клиент (timeout, retry, fallback)
```

> **Примечание:** Структура выше — для условных Фаз 2–5 (после валидации SKILL.md).
> Фаза 1 (обязательная) — только SKILL.md + docs/ + templates/:

---

## 16. Фазы реализации

### Фаза 1: SKILL.md (обязательная)
**Приоритет: ВЫСОКИЙ — минимально жизнеспособный продукт**

- Создать SKILL.md — инструкции для LLM по написанию blind spot тестов
- Определить 10 слоёв (L0–L9 + L4b) и 10 направлений + 2 named patterns
- Включить дерево решений для выбора слоёв/направлений по типу кода
- Включить 8 антипаттернов (AP1-AP8)
- Включить pre-merge checklist
- Включить шаг Verification (mutmut/Stryker)
- Создать 4 разнородных примера (чистая функция, stateful объект, файловый I/O, API)
- Создать шаблоны тестов для каждого слоя
- **Результат:** LLM может читать SKILL.md и писать blind spot тесты вручную

### Фазы 2–5 (условные, только после валидации SKILL.md на реальных проектах):

**Фаза 2:** Покрытие узких мест, которые SKILL.md не закрывает
- Интеграция с mutmut/Stryker (обёртка, не замена)
- Coverage tracking по Layer × Direction

**Фаза 3:** CLI как обёртка над существующими инструментами
- `lmtrust analyze` — извлечение предположений через LLM
- `lmtrust verify` — запуск mutmut/Stryker + интерпретация
- `lmtrust report` — отчёт покрытия

**Фаза 4:** Kern Gate bridge
- Генерация spec-файлов из анализа кода
- Импорт контрпримеров как тест-кейсов

**Фаза 5:** Polish + Self-Test
- Dogfood: применить LMTrust к самому себе
- Документация, examples, manual checklist mode

---

## 17. Пример: полный прогон на `calculate_damage`

### Исходный код

```python
def calculate_damage(base, armor, crit_multiplier):
    damage = base - armor * 0.5
    if damage < 0:
        damage = 0
    if crit_multiplier > 1:
        damage *= crit_multiplier
    return damage
```

### Шаг 1: Assumption Extraction

```json
{
  "assumptions": [
    {"id": "A1", "type": "range", "desc": "base >= 0", "violated_by": [-1, -100]},
    {"id": "A2", "type": "range", "desc": "armor >= 0", "violated_by": [-1, -100]},
    {"id": "A3", "type": "finite", "desc": "base is finite", "violated_by": [NaN, Inf]},
    {"id": "A4", "type": "finite", "desc": "armor is finite", "violated_by": [NaN, Inf]},
    {"id": "A5", "type": "finite", "desc": "crit_multiplier is finite", "violated_by": [NaN, Inf]},
    {"id": "A6", "type": "range", "desc": "crit_multiplier >= 0", "violated_by": [-1, -0.5]}
  ],
  "invariants": [
    {"id": "I1", "desc": "result >= 0", "layer": "L3", "direction": "D10"},
    {"id": "I2", "desc": "result is finite", "layer": "L9", "direction": "D1"},
    {"id": "I3", "desc": "result <= base * crit_multiplier", "layer": "L3", "direction": "D10"},
    {"id": "I4", "desc": "higher armor → lower or equal damage", "layer": "L3", "direction": "D10"}
  ]
}
```

### Шаг 2: Blind Spot Mapping

```json
{
  "blind_spots": [
    {"id": "BS1", "severity": "HIGH", "desc": "A2 (armor >= 0) untested — negative armor increases damage"},
    {"id": "BS2", "severity": "HIGH", "desc": "A5 (crit finite) untested — NaN crit produces NaN result"},
    {"id": "BS3", "severity": "HIGH", "desc": "A6 (crit >= 0) untested — negative crit could produce negative damage"},
    {"id": "BS4", "severity": "MEDIUM", "desc": "I2 (result finite) untested — Inf base produces Inf result"},
    {"id": "BS5", "severity": "MEDIUM", "desc": "L7 (Compositional) — no tests for failure composition"},
    {"id": "BS6", "severity": "LOW", "desc": "L8 (Temporal) — no ordering tests"}
  ]
}
```

### Шаг 3: Generated Tests

```python
# L0: Smoke
class TestSmoke:
    def test_import(self):
        from damage_module import calculate_damage
    def test_call(self):
        result = calculate_damage(100, 20, 1.0)
        assert result is not None

# L1: Contract
class TestContract:
    def test_documented_examples(self):
        assert calculate_damage(100, 20, 1.0) == 90.0
        assert calculate_damage(100, 20, 2.0) == 180.0
        assert calculate_damage(10, 50, 1.0) == 0.0
    def test_return_type(self):
        assert isinstance(calculate_damage(100, 20, 1.0), float)

# L2: Boundary (8 conditions)
class TestEdgeCases:
    def test_empty_input(self):
        # Нет "пустого" для чисел, но проверяем 0
        assert calculate_damage(0, 0, 0) == 0.0
    def test_one_element(self):
        assert calculate_damage(1, 0, 1.0) == 1.0
    def test_min_value(self):
        assert calculate_damage(0, 0, 0) == 0.0
    def test_max_value(self):
        result = calculate_damage(float('inf'), 0, 1.0)
        assert math.isfinite(result), "Max value must not produce Inf"
    def test_out_of_bounds(self):
        result = calculate_damage(-10, 20, 1.0)
        assert math.isfinite(result)
    def test_inclusion_exclusion(self):
        # crit_multiplier > 1 — строго больше, не >=
        assert calculate_damage(100, 20, 1.0) == 90.0  # crit=1 → NO multiplier
        assert calculate_damage(100, 20, 1.0000001) != 90.0  # crit>1 → multiplier
    def test_special_chars(self):
        result = calculate_damage(float('nan'), 20, 1.0)
        assert math.isfinite(result), "NaN input must not produce NaN"
    def test_mixed_types(self):
        result = calculate_damage(100, 20, 1)  # int crit, not float
        assert result == 90.0

# L3: Property
class TestProperties:
    @given(st.floats(min_value=0, max_value=1000),
           st.floats(min_value=0, max_value=500),
           st.floats(min_value=0, max_value=10))
    def test_damage_nonnegative(self, base, armor, crit):
        result = calculate_damage(base, armor, crit)
        assert result >= 0
    @given(st.floats(min_value=0, max_value=1000),
           st.floats(min_value=0, max_value=500))
    def test_monotonic_armor(self, base, armor1, armor2):
        d1 = calculate_damage(base, armor1, 1.0)
        d2 = calculate_damage(base, armor2, 1.0)
        if armor1 > armor2:
            assert d1 <= d2

# L4: Adversarial
class TestAdversarial:
    def test_negative_armor(self):
        result = calculate_damage(100, -20, 1.0)
        assert result <= 100, f"Negative armor increased damage: {result}"
    def test_nan_crit(self):
        result = calculate_damage(100, 20, float('nan'))
        assert math.isfinite(result), "NaN crit produced non-finite"
    def test_negative_crit(self):
        result = calculate_damage(100, 20, -2.0)
        assert result >= 0, f"Negative crit produced negative damage: {result}"
    def test_inf_base(self):
        result = calculate_damage(float('inf'), 20, 1.0)
        assert math.isfinite(result), "Inf base must not propagate to Inf"

# L9: Negative Space
class TestNegativeSpace:
    @given(st.floats(allow_nan=True, allow_infinity=True),
           st.floats(allow_nan=True, allow_infinity=True),
           st.floats(allow_nan=True, allow_infinity=True))
    def test_result_always_finite(self, base, armor, crit):
        result = calculate_damage(base, armor, crit)
        assert math.isfinite(result), f"Non-finite result for base={base}, armor={armor}, crit={crit}"

```

### Шаг 4: Verification (mutmut/Stryker)

```bash
$ mutmut run --paths-to-mutate=damage_module --tests-dir=tests/
$ mutmut results
```

```
Mutation: `if damage < 0` → `if damage <= 0`
  test_edge_cases.test_inclusion_exclusion: CAUGHT ✓
  test_properties.test_damage_nonnegative: CAUGHT ✓

Mutation: `damage *= crit_multiplier` → `damage /= crit_multiplier`
  test_contract.test_documented_examples: CAUGHT ✓ (90.0 → 90.0, 180.0 → 45.0)

Mutation: `armor * 0.5` → `armor * 0.4`
  test_contract.test_documented_examples: CAUGHT ✓ (90.0 → 92.0)

Mutation: remove `if crit_multiplier > 1`
  test_edge_cases.test_inclusion_exclusion: CAUGHT ✓

Kill score: 78% (12/15 tests catch ≥50% of mutations)
Weak tests: 3 (kill score < 50%) → усилить assertions
```

### Шаг 5: Report

```
LMTrust Analysis Report for calculate_damage
=============================================
Assumptions found: 6
Invariants found: 4
Blind spots found: 6 (3 HIGH, 2 MEDIUM, 1 LOW)

Coverage Matrix:
     L0  L1  L2  L3  L4  L4b L5  L6  L7  L8  L9
D1   ✓   ✓   ✓   ✓   ✓   —   —   —   ✗   ✗   ✓
D2   —   —   —   —   —   —   —   —   —   —   —   —
...

Tests generated: 14 (L0–L9, L4b)
Verification: mutmut kill score 78% — 3 weak tests усилены
```

---

## 18. Риски и ограничения

### Что LMTrust НЕ может

1. **Не заменяет формальную верификацию** — Kern Gate (Proved) сильнее для математики
2. **Не ловит логические ошибки в спецификации** — если контракт неверен, тесты
   проверят неверный контракт
3. **Не гарантирует 100% покрытие** — слепые зоны могут быть в местах, которые
   система не анализирует
4. **Не работает без runnable кода** — для тестов нужен исполняемый код
5. **LLM-анализ может галлюцинировать** — предположения, извлечённые LLM, могут быть
   неверными
6. **Мутационное тестирование медленное** — прогон всех мутаций занимает время
7. **Не все слои применимы ко всему коду** — L6 (Interaction) не имеет смысла для
   чистой функции

### Митигация

1. Начать с SKILL.md (ручной режим для LLM) — немедленная польза без кода
2. LLM-анализ — первичный метод извлечения предположений (не AST)
3. Мутационное тестирование через mutmut/Stryker, ограничить по времени
4. Позволить пользователю явно отметить неприменимые слои/направления
5. Фреймворк — только после валидации SKILL.md на реальных проектах

---

## 19. Отличия от существующих систем

| Система | Что делает | Чего не делает | LMTrust добавляет |
|---------|-----------|----------------|-------------------|
| **pytest/unittest** | Запускает тесты | Не находит слепые зоны | Систематическое картирование |
| **Hypothesis** | Property-based fuzzing | Не извлекает предположения | Извлечение + нарушение |
| **Stryker/mutmut** | Mutation testing | Не генерирует тесты | LMTrust генерирует, Stryker/mutmut валидирует (Verification) |
| **Kern Gate** | Формальная верификация математики | Не покрывает состояния/взаимодействия | L5-L9, L4b, D11, D12 |
| **Coverage tools** | Line/branch coverage | Не покрывает предположения | Assumption coverage |
| **Fuzzing (AFL)** | Случайный fuzzing | Не целенаправленно | Нарушение конкретных предположений |

**Главное отличие:** LMTrust не просто запускает тесты или генерирует случайные
входы — он **систематически извлекает предположения, картирует негативное
пространство, и генерирует тесты-нарушители для каждого предположения.**

---

## Итог

LMTrust — это система, которая превращает «unknown unknowns» в «known unknowns», а
затем в «tested and verified». Она делает это через:

1. **Извлечение предположений** — явное формулирование того, что код считает
   истинным
2. **Картирование слепых зон** — систематический учёт того, что НЕ протестировано
3. **Генерацию тестов-нарушителей** — целенаправленная атака на каждое
   предположение
4. **Композиционное тестирование сбоев** — что происходит, когда множественные
   предположения нарушаются одновременно
5. **Verification** — мутационная валидация через mutmut/Stryker, усиление слабых тестов
6. **Негативное пространство** — проверка, что НЕ происходит того, чего не должно
7. **Точность нацеливания** — проверка, что результат попал в правильное место
8. **Кросс-слойную консистентность** — проверка преобразований между слоями
9. **Fallback-тестирование** — проверка запасных путей
10. **Антипаттерны** — конкретные ловушки, которых избегать

**10 слоёв (L0–L9 + L4b) × 10 направлений = 100 категорий тестов** + шаг Verification,
систематически покрывающих глубину и охват, от «вообще запускается?» до
«что НЕ должно происходить?». Мутационная валидация — через mutmut/Stryker.

Система работает в четырёх режимах: как скилл для LLM, как CLI для разработчиков,
как автоматический генератор для CI/CD, и как чек-лист для ручного тестирования.

**Первичный продукт: SKILL.md** — скилл для LLM, язык-агностичен. Тесты могут
генерироваться для любого языка. **Verification:** mutmut (Python), Stryker
(C#/.NET/JS). **Язык фреймворка (условный, Фаза 2+):** Python — консистентно с
Kern Gate, pytest, Hypothesis.