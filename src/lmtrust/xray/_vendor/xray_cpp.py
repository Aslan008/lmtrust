# -*- coding: utf-8 -*-
"""
xray для C / C++ (Linux, GCC/Clang + glibc).

Как это устроено (два прохода по одной и той же программе):

  Проход 1 — «профиль» (оптимизированная сборка -O2 -g, без инструментирования):
      LD_PRELOAD-библиотека xray_prof.c внутри процесса:
        • CPU-сэмплирование (SIGPROF): вес сэмпла = реально потреблённое процессом CPU-время;
        • точное измерение блокирующих вызовов (sleep, мьютексы, condvar, join, poll, read/write,
          fread/fwrite/fflush, сокеты) → «ожидание» привязывается к строке, которая ждёт;
        • границы фаз «до main / main / после main»;
        • (--memory) сэмплирование malloc по байтам и учёт живых блоков по месту выделения.
      Параллельно из внешнего процесса (xray.py) по /proc/<pid>: CPU, RSS, ввод-вывод, число потоков.
      Адреса стека → строки исходников: addr2line -i (с разворачиванием inline-функций).

  Проход 2 — «покрытие» (сборка -O0 --coverage, вывод программы скрыт):
      gcov даёт ТОЧНОЕ число выполнений каждой строки и вызовов каждой функции,
      а также какие строки не выполнялись вообще.

  Результат приводится к тому же виду, что и у Python-режима, и идёт через общий analyze() и HTML-отчёт.

Ограничения: динамическая линковка (LD_PRELOAD), glibc; ожидание через «голый» futex (std::future/std::async)
и внутренний вывод printf/puts напрямую не видно; строки в -O2 коде размыты оптимизатором
(у inline-функций стоимость приходит на строку-вызов в вашем коде).
"""
from __future__ import annotations

import bisect  # noqa: F401  (зарезервировано)
import glob
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import defaultdict

from xray_types import Smell, Block, StaticInfo

HERE = os.path.dirname(os.path.abspath(__file__))

SRC_EXTS = {".c", ".cc", ".cpp", ".cxx", ".c++", ".cp"}
HDR_EXTS = {".h", ".hh", ".hpp", ".hxx", ".h++", ".inl", ".ipp", ".tpp", ".tcc"}
CPP_EXTS = SRC_EXTS | HDR_EXTS

# файл → множество «исполняемых» строк (заполняется после прогона из gcov / сэмплов)
EXEC_LINES: dict[str, set] = {}

WAIT_KIND = {1: "sleep", 2: "мьютекс", 3: "condvar", 4: "join", 5: "poll/select", 6: "ввод-вывод", 7: "семафор"}


def ext_of(path):
    e = os.path.splitext(path)[1]
    return ".c++" if e == ".C" else e.lower()


def is_cpp_source(path):
    return ext_of(path) in SRC_EXTS


def is_cpp_file(path):
    return ext_of(path) in CPP_EXTS


# ════════════════════════════════════════════════════════════════════════════
#  Статический анализ C/C++ (без компилятора: чистка текста + разбор скобок)
# ════════════════════════════════════════════════════════════════════════════
def clean_source(src):
    """Заменяет комментарии, строки/символьные литералы и директивы препроцессора пробелами,
    сохраняя разбиение на строки и позиции символов."""
    res = list(src)
    n = len(src)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if res[k] != "\n":
                res[k] = " "

    i, line_start = 0, True
    raw_re = re.compile(r'"([^()\\ \t\n]{0,16})\(')
    while i < n:
        c = src[i]
        if c == "\n":
            line_start = True
            i += 1
            continue
        if line_start and c in " \t\r":
            i += 1
            continue
        if line_start and c == "#":
            j = i
            while j < n:
                if src[j] == "\n" and not (j > i and src[j - 1] == "\\"):
                    break
                j += 1
            blank(i, j)
            i = j
            continue
        line_start = False
        if c == "/" and src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if c == "/" and src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
            continue
        if c == '"':
            is_raw = False
            if i > 0 and src[i - 1] == "R":
                p = i - 1
                if p >= 2 and src[p - 2:p] == "u8":
                    p -= 2
                elif p >= 1 and src[p - 1] in "LuU":
                    p -= 1
                if p == 0 or not (src[p - 1].isalnum() or src[p - 1] == "_"):
                    is_raw = True
            if is_raw:
                m = raw_re.match(src, i)
                if m:
                    end = src.find(")" + m.group(1) + '"', m.end())
                    j = n if end < 0 else end + len(m.group(1)) + 2
                    blank(i + 1, j - 1)
                    i = j
                    continue
            j = i + 1
            while j < n and src[j] != '"' and src[j] != "\n":
                if src[j] == "\\":
                    j += 1
                j += 1
            blank(i + 1, j)
            i = j + 1
            continue
        if c == "'":
            # разделитель разрядов 1'000'000, а не символьный литерал
            if i > 0 and src[i - 1].isalnum() and i + 2 < n and src[i + 1].isalnum() and src[i + 2] != "'":
                i += 1
                continue
            j = i + 1
            while j < n and src[j] != "'" and src[j] != "\n":
                if src[j] == "\\":
                    j += 1
                j += 1
            blank(i + 1, j)
            i = j + 1
            continue
        i += 1
    return "".join(res).split("\n")


_KEYWORDS = {"if", "for", "while", "switch", "catch", "sizeof", "return", "defined", "decltype", "alignof",
             "static_assert", "new", "delete", "throw", "else", "do", "case", "using", "typedef", "noexcept",
             "alignas", "typeid", "co_await", "co_return", "co_yield"}
_LOOP_HDR = re.compile(r"^\s*(?:else\s+)?(for|while)\s*\(")
_LAMBDA_TAIL = re.compile(r"(?:^|[^\w\])])\s*\[[^\[\]]*\]\s*(?:\([^{};]*\))?\s*"
                          r"(?:(?:mutable|noexcept|constexpr|consteval)\s*)*(?:->\s*[^{};]+)?\s*$")
_OP_NAME = r"operator\s*(?:__call|\[\]|<=>|new\s*\[\]|delete\s*\[\]|new|delete|[^\s\w()\[\]]{1,3}|\w+(?:\s*[\w*&]+)?)"
_NAME_TAIL = re.compile(r"((?:[A-Za-z_]\w*(?:<[^<>]*(?:<[^<>]*>[^<>]*)*>)?\s*::\s*)*"
                        r"(?:" + _OP_NAME + r"|~?[A-Za-z_]\w*))\s*(?:<[^()]*>)?\s*$")


class _Frame:
    __slots__ = ("kind", "block", "paren", "hdr", "hdr_line", "pending", "loop_checked", "parent_open", "text")

    def __init__(self, kind):
        self.kind = kind
        self.block = None
        self.paren = 0
        self.hdr = []
        self.hdr_line = 0
        self.pending = []
        self.loop_checked = False
        self.parent_open = False
        self.text = ""


def _func_name(h):
    """Имя функции из заголовка определения «T Class::name(args) const noexcept» или None."""
    h = re.sub(r"\[\[[^\]]*\]\]", " ", h)
    h = re.sub(r"__attribute__\s*\(\((?:[^()]|\([^()]*\))*\)\)|__declspec\s*\([^)]*\)|\balignas\s*\([^)]*\)", " ", h)
    h = h.replace("operator()", "operator__call")
    i = h.find("(")
    if i <= 0:
        return None
    pre = h[:i].rstrip()
    if "=" in pre and not re.search(r"operator\s*[=!<>+\-*/%&|^~]*=?\s*$", pre):
        return None
    m = _NAME_TAIL.search(pre)
    if not m:
        return None
    name = re.sub(r"\s+", "", m.group(1)).replace("operator__call", "operator()")
    base = name.split("::")[-1]
    if base in _KEYWORDS:
        return None
    return name


def _classify(hdr, in_fn):
    h = re.sub(r"\s+", " ", hdr).strip()
    if not h:
        return "plain", ""
    if re.match(r"(?:case\b|default\s*:)", h) or re.match(r"(?:public|private|protected)\s*:", h):
        return "plain", ""
    if h.endswith(("=", ",")):
        return "init", ""
    if re.match(r"(?:else\s+)?if\b|else\b|switch\b", h):
        return "cond", h
    if re.match(r"(?:try|catch)\b", h):
        return "try", h
    if re.match(r"(?:for|while)\b", h) or h == "do":
        return "loop", h
    if re.match(r"namespace\b", h) or re.match(r'extern\s*(?:"")?\s*$', h) or re.match(r'extern\s*""', h):
        return "ns", ""
    if re.match(r"(?:typedef\s+)?enum\b", h):
        return "plain", ""
    h2 = re.sub(r"^(?:template\s*<[^{};]*?>\s*)+", "", h)
    m = re.match(r"(?:typedef\s+)?(?:class|struct|union)\b\s*(?:alignas\s*\([^)]*\)\s*)?([\w:<>]*)", h2)
    if m and "(" not in h2.split(":")[0]:
        return "class", (m.group(1) or "(анонимный)")
    if _LAMBDA_TAIL.search(h):
        return "lambda", "lambda"
    if in_fn:
        return "init", ""
    name = _func_name(h2)
    if name:
        return "def", name
    return "init", ""


def _scan_blocks(code):
    """Возвращает (blocks, hdrs): блоки (функции/циклы/ветки/классы) с диапазонами строк и тексты заголовков."""
    blocks, hdrs, bstack = [], {}, []
    stack = [_Frame("top")]
    nlines = len(code)

    def new_block(kind, name, start, hdr=""):
        b = Block(len(blocks), kind, name[:80], start, start, len(bstack))
        blocks.append(b)
        bstack.append(b)
        hdrs[b.id] = hdr
        return b

    def peek(ln, col):
        i, c = ln - 1, col + 1
        while i < nlines:
            line = code[i]
            while c < len(line):
                if not line[c].isspace():
                    return line[c:c + 5]
                c += 1
            i, c = i + 1, 0
        return ""

    def in_fn():
        return any(fr.kind in ("def", "lambda") for fr in stack)

    def close_pending(fr, ln):
        while fr.pending:
            b = fr.pending.pop()
            b.end = ln
            if bstack and bstack[-1] is b:
                bstack.pop()

    for ln, line in enumerate(code, 1):
        for col, ch in enumerate(line):
            f = stack[-1]
            if ch == "{":
                hdr = "".join(f.hdr)
                kind, name = _classify(hdr, in_fn())
                fr = _Frame(kind)
                fr.parent_open = bool(hdr.strip()) and kind in ("lambda", "init")
                start = f.hdr_line or ln
                bk = {"def": "def", "lambda": "def", "class": "class", "cond": "if", "try": "try"}.get(kind)
                if kind == "loop":
                    bk = "for" if name.startswith("for") else "while"
                if bk:
                    fr.block = new_block(bk, name, ln if kind == "lambda" else start, hdr)
                stack.append(fr)
            elif ch == "}":
                if len(stack) == 1:
                    continue
                fr = stack.pop()
                f = stack[-1]
                close_pending(fr, ln)
                if fr.block is not None:
                    fr.block.end = ln
                    if bstack and bstack[-1] is fr.block:
                        bstack.pop()
                if fr.parent_open:
                    f.hdr.append(" X ")
                else:
                    f.hdr, f.hdr_line, f.loop_checked = [], 0, False
                    if f.pending and not re.match(r"(?:else|while)\b", peek(ln, col)):
                        close_pending(f, ln)
            elif ch == ";" and f.paren == 0:
                f.hdr, f.hdr_line, f.loop_checked = [], 0, False
                close_pending(f, ln)
            else:
                if ch in "([":
                    f.paren += 1
                elif ch in ")]":
                    f.paren = max(0, f.paren - 1)
                f.hdr.append(ch)
                if not f.hdr_line and not ch.isspace():
                    f.hdr_line = ln
                if ch == ")" and f.paren == 0 and not f.loop_checked:
                    h = "".join(f.hdr)
                    if _LOOP_HDR.match(h):
                        f.loop_checked = True
                        nx = peek(ln, col)
                        if nx and nx[0] not in "{;":      # цикл без фигурных скобок: тело — один оператор
                            kind = "for" if re.match(r"\s*(?:else\s+)?for", h) else "while"
                            f.pending.append(new_block(kind, h.strip(), f.hdr_line or ln, h))
                            f.hdr, f.hdr_line, f.loop_checked = [], 0, False   # тело — новый оператор (может быть вложенным циклом)
        stack[-1].hdr.append("\n")
    while len(stack) > 1:
        fr = stack.pop()
        close_pending(fr, nlines)
        if fr.block is not None:
            fr.block.end = nlines
    close_pending(stack[0], nlines)
    return blocks, hdrs


_HEAVY = (r"std::(?:string|wstring|u16string|u32string|vector|map|multimap|unordered_map|unordered_multimap|set|"
          r"multiset|unordered_set|list|deque|array|basic_string)\b|string\b|vector\b")


def _split_params(h, i):
    """Параметры функции из заголовка h, начиная с позиции открывающей скобки i."""
    depth, j, cur, out = 0, i, [], []
    while j < len(h):
        c = h[j]
        if c in "(<[{":
            depth += 1
            if depth > 1:
                cur.append(c)
        elif c in ")>]}":
            depth -= 1
            if depth == 0 and c == ")":
                break
            cur.append(c)
        elif c == "," and depth == 1:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        j += 1
    if cur:
        out.append("".join(cur))
    return [p.strip() for p in out if p.strip()]


def _byvalue_heavy(h):
    i = h.find("(")
    if i < 0:
        return []
    bad = []
    for p in _split_params(h, i):
        p = re.sub(r"\s*=.*$", "", p)
        if "&" in p or "*" in p:
            continue
        m = re.match(rf"(?:const\s+)?({_HEAVY})[^&*]*\s+(\w+)\s*$", p)
        if m:
            bad.append(p)
    return bad


def static_info(path):
    """StaticInfo для C/C++-файла: блоки, «запахи», глубина циклов."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            src = f.read()
    except OSError:
        return None
    src = src.replace("\r\n", "\n").replace("\r", "\n")
    lines = src.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    code = clean_source(src)[: len(lines)]
    try:
        blocks, hdrs = _scan_blocks(code)
    except RecursionError:
        blocks, hdrs = [], {}

    nl = len(lines)
    depth_arr = [0] * (nl + 2)
    for b in blocks:
        if b.kind in ("for", "while"):
            for ln in range(max(1, b.start), min(nl, b.end) + 1):
                depth_arr[ln] += 1
    loop_at = {ln: d for ln, d in enumerate(depth_arr) if d and 1 <= ln <= nl}

    smells: dict[int, list] = defaultdict(list)

    def smell(ln, code_, sev, msg, fix):
        if not any(s.code == code_ for s in smells[ln]):
            smells[ln].append(Smell(code_, sev, msg, fix))

    defs = [b for b in blocks if b.kind == "def"]

    def fn_of(ln):
        best = None
        for b in defs:
            if b.start <= ln <= b.end and (best is None or b.end - b.start < best.end - best.start):
                best = b
        return best

    for idx, text in enumerate(code, 1):
        t = text
        if not t.strip():
            continue
        L = loop_at.get(idx, 0)
        is_loop_hdr = bool(re.match(r"\s*(?:\}\s*)?(?:else\s+)?(?:for|while)\s*\(", t)) or bool(re.match(r"\s*do\b", t))
        if is_loop_hdr and L >= 2:
            smell(idx, "nested_loop", "warn" if L >= 3 else "info",
                  f"вложенный цикл, глубина {L}: сложность может расти как O(n^{L})",
                  "проверьте алгоритм: хеш-таблица/сортировка + два указателя вместо перебора, предвычисление, блочная обработка (кэш-локальность)")
        if re.search(r"\bstd::list\s*<", t):
            smell(idx, "std_list", "info", "std::list: узлы по отдельности в куче, плохая локальность кэша",
                  "в большинстве случаев быстрее std::vector / std::deque")
        if re.search(r"\bstd::vector\s*<\s*std::vector\s*<", t):
            smell(idx, "vec_vec", "info", "vector<vector<T>>: каждая строка — отдельная аллокация",
                  "один плоский vector<T> с индексацией i*w+j (быстрее и компактнее)")
        fr = re.search(r"\bfor\s*\(\s*(?:const\s+)?(auto|std::\w+(?:<.*?>)?|string|vector<.*?>)\s+(\w+)\s*:", t)
        if fr and not re.search(r"\bfor\s*\(\s*(?:const\s+)?[\w:<>,\s]+?\s*[&*]+\s*\w+\s*:", t):
            ty = fr.group(1)
            heavy = ty != "auto" and re.match(_HEAVY, ty)
            smell(idx, "range_copy", "warn" if heavy else "info",
                  f"range-for копирует каждый элемент ({ty} {fr.group(2)} : …)",
                  "перебирайте по ссылке: for (const auto& x : c) — копия нужна только для простых типов")
        if L >= 1:
            if re.search(r"\bstd::endl\b", t):
                smell(idx, "endl_loop", "warn", "std::endl в цикле: каждая итерация сбрасывает буфер (системный вызов write)",
                      "пишите '\\n', а сброс буфера делайте один раз после цикла")
            if re.search(r"\b(?:std::cout|std::cerr|printf|fprintf|puts|fputs|putchar)\b", t) and not is_loop_hdr:
                smell(idx, "io_loop", "warn", "вывод внутри цикла: форматирование и системные вызовы на каждой итерации",
                      "накапливайте в std::string/ostringstream и пишите пачкой; не используйте endl")
            if re.search(r"\bnew\s+[\w:<]|\bmalloc\s*\(|\bcalloc\s*\(|\bstd::make_(?:shared|unique)\b", t):
                smell(idx, "alloc_loop", "warn", "выделение памяти в цикле: аллокатор на каждой итерации",
                      "выделите буфер один раз до цикла, reserve(), пул/arena, либо выделяйте пачкой")
            if re.search(r"\bstd::regex\s+\w+\s*[({=]|\bstd::regex\s*\(", t):
                smell(idx, "regex_loop", "bad", "std::regex создаётся в цикле: компиляция шаблона на каждой итерации",
                      "постройте std::regex один раз вне цикла (std::regex очень медленный — для горячих путей рассмотрите RE2/hyperscan или ручной разбор)")
            if re.search(r"\bstd::(?:sort|stable_sort|nth_element|partial_sort)\s*\(", t):
                smell(idx, "sort_loop", "warn", "сортировка внутри цикла",
                      "отсортируйте один раз вне цикла или поддерживайте упорядоченную структуру (set/priority_queue)")
            if re.search(r"\bstd::(?:find|find_if|count|count_if)\s*\(", t) and not is_loop_hdr:
                smell(idx, "find_loop", "warn", "линейный поиск внутри цикла: O(n) на итерацию → O(n²)",
                      "std::unordered_set/unordered_map или отсортированный контейнер + binary_search")
            if re.search(r"\.(?:insert|erase)\s*\(\s*\w+(?:\.|->)begin\s*\(\s*\)", t):
                smell(idx, "front_edit", "warn", "вставка/удаление в начале vector/string: сдвиг всех элементов, O(n) на операцию",
                      "std::deque, обратный порядок хранения или обход с индексом")
            m = re.search(r"\b(\w+)\s*=\s*\1\s*\+", t)
            if m and not re.search(r"\b" + re.escape(m.group(1)) + r"\s*=\s*" + re.escape(m.group(1)) + r"\s*\+\s*\d+\s*[;)]", t):
                smell(idx, "str_concat", "warn", f"«{m.group(1)} = {m.group(1)} + …» копирует всё накопленное на каждой итерации (O(n²) для строк)",
                      "используйте += / append, заранее reserve()")
            if re.search(r"\.substr\s*\(", t):
                smell(idx, "substr", "info", "substr создаёт копию строки", "std::string_view — без копирования")
            if re.search(r"\bdynamic_cast\s*<", t):
                smell(idx, "dyn_cast", "warn", "dynamic_cast в цикле: проверка типа во время выполнения",
                      "храните тип отдельно (enum/variant), вынесите приведение из цикла")
            if re.search(r"\bthrow\b", t):
                smell(idx, "throw_loop", "info", "исключения как обычный поток управления дороги (микросекунды на throw)",
                      "коды возврата / std::expected для ожидаемых ошибок")
            if re.search(r"\b(?:std::lock_guard|std::unique_lock|std::scoped_lock)\b|\.lock\s*\(\s*\)", t):
                smell(idx, "lock_loop", "info", "захват мьютекса на каждой итерации",
                      "обрабатывайте пачками под одним захватом; локальные накопители + слияние в конце")
            if re.match(r"\s*std::(?:vector|string|ostringstream|stringstream)\b[^;(]*?\s\w+\s*(?:;|=|\(|\{)", t) \
                    and not re.search(r"&\s*\w+\s*(?:=|;)", t) and not is_loop_hdr:
                smell(idx, "ctor_loop", "warn", "контейнер/поток создаётся внутри цикла: аллокация на каждой итерации",
                      "вынесите объявление за цикл и вызывайте clear() (ёмкость сохранится)")
            if re.search(r"\bstd::pow\s*\([^,]+,\s*2(?:\.0*)?\s*\)|\bpow\s*\([^,]+,\s*2(?:\.0*)?\s*\)", t):
                smell(idx, "pow2", "info", "pow(x, 2) в цикле", "x * x — быстрее и точнее")
            m = re.search(r"\b(\w+)\s*\.\s*(?:push_back|emplace_back)\s*\(", t)
            if m and not is_loop_hdr:
                nm = m.group(1)
                fn = fn_of(idx)
                body = code[(fn.start if fn else 1) - 1:(fn.end if fn else len(code))]
                if not any(re.search(rf"\b{re.escape(nm)}\s*\.\s*(?:reserve|resize|assign)\s*\(", ln_) or
                           re.search(rf"\b{re.escape(nm)}\s*[({{]\s*\w+", ln_) for ln_ in body):
                    smell(idx, "no_reserve", "warn", f"{nm}.push_back в цикле без reserve(): многократные перевыделения и копирования",
                          f"перед циклом: {nm}.reserve(ожидаемый_размер)")
        if is_loop_hdr and re.search(r"\bstrlen\s*\(", t):
            smell(idx, "strlen_cond", "warn", "strlen() в условии цикла: O(n) на каждую итерацию → O(n²)",
                  "вычислите длину один раз до цикла")

    for b in blocks:
        h = hdrs.get(b.id, "")
        if b.kind == "def" and b.name != "lambda":
            for p in _byvalue_heavy(h):
                smell(b.start, "byvalue", "warn", f"параметр «{p}» передаётся по значению: копия на каждый вызов",
                      "const T& (или std::string_view / std::span), если копия не нужна; std::move для передачи владения")
            base = b.name.split("::")[-1].lstrip("~")
            if base and re.match(r"\w+$", base) and base != "main":
                sites = []
                for ln in range(b.start + 1, b.end + 1):
                    for m in re.finditer(rf"(?<![\w.>:]){re.escape(base)}\s*\(", code[ln - 1]):
                        sites.append(ln)
                if sites:
                    sev = "bad" if len(sites) >= 2 else "info"
                    for ln in sorted(set(sites)):
                        smell(ln, "recursion", sev,
                              "ветвящаяся рекурсия: возможен экспоненциальный рост числа вызовов" if sev == "bad" else "рекурсивный вызов",
                              "мемоизация (таблица/unordered_map), динамическое программирование или итеративный вариант")

    exec_lines = EXEC_LINES.get(os.path.realpath(path))
    if exec_lines is None:
        exec_lines = {i for i, t in enumerate(code, 1)
                      if t.strip() and t.strip() not in ("{", "}", "};") and not re.match(r"\s*(?:namespace|class|struct|public|private|protected|template|using|typedef)\b", t)}
    return StaticInfo(path, lines, set(exec_lines), blocks, dict(smells), loop_at)


# ════════════════════════════════════════════════════════════════════════════
#  Сборка
# ════════════════════════════════════════════════════════════════════════════
class BuildError(Exception):
    pass


def _tool(name, hint):
    p = shutil.which(name)
    if not p:
        raise BuildError(f"не найден «{name}»: {hint}")
    return p


def _sh(cmd, cwd=None, what="команда"):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        msg = (p.stderr or p.stdout or "").strip()
        raise BuildError(f"{what} завершилась с ошибкой (код {p.returncode}):\n  $ {' '.join(shlex.quote(c) for c in cmd)}\n{msg[-4000:]}")
    return p


def build_profiler_lib(workdir, with_alloc):
    cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        raise BuildError("не найден C-компилятор (gcc/clang) для сборки библиотеки-профайлера")
    out = os.path.join(workdir, "libxray_prof.so")
    cmd = [cc, "-O2", "-fPIC", "-shared", "-o", out, os.path.join(HERE, "xray_prof.c"), "-ldl", "-lpthread"]
    if with_alloc:
        cmd.insert(1, "-DXRAY_ALLOC")
    _sh(cmd, what="сборка библиотеки-профайлера")
    return out


def build_target(o, sources, workdir):
    """Возвращает (exe_профиль, exe_покрытие | None)."""
    is_c = all(ext_of(s) == ".c" for s in sources)
    cxx = os.environ.get("CC" if is_c else "CXX") or ("gcc" if is_c else "g++")
    if not shutil.which(cxx):
        raise BuildError(f"не найден компилятор «{cxx}» (задайте переменную {'CC' if is_c else 'CXX'})")
    user = shlex.split(o.cxxflags or "")
    exe = os.path.join(workdir, "app_prof")
    _sh([cxx, "-g", "-O2", *user, *sources, "-o", exe, "-pthread", "-lm"], what="сборка программы")
    cov = None
    if not o.no_coverage:
        cdir = os.path.join(workdir, "cov")
        os.makedirs(cdir, exist_ok=True)
        threaded = False
        for s in sources:
            try:
                with open(s, encoding="utf-8", errors="replace") as f:
                    if re.search(r"std::thread|pthread_create|std::async|#pragma\s+omp|std::jthread", f.read()):
                        threaded = True
            except OSError:
                pass
        base = [x for x in user if not x.startswith("-O")]
        cov = os.path.join(cdir, "app_cov")
        extra = ["-fprofile-update=prefer-atomic"] if threaded else []
        _sh([cxx, "-g", *base, "--coverage", "-O0", *extra, *shlex.split(o.cov_flags or ""), *sources, "-o", cov,
             "-pthread", "-lm"], what="сборка программы с покрытием", cwd=cdir)
    return exe, cov


# ════════════════════════════════════════════════════════════════════════════
#  Запуск и наблюдение «снаружи» (/proc)
# ════════════════════════════════════════════════════════════════════════════
_CLK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
_PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


def _proc_sample(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            s = f.read()
        rest = s[s.rindex(")") + 2:].split()
        cpu = (int(rest[11]) + int(rest[12])) / _CLK
        threads = int(rest[17])
        with open(f"/proc/{pid}/statm") as f:
            rss = int(f.read().split()[1]) * _PAGE
        rch = wch = 0
        try:
            with open(f"/proc/{pid}/io") as f:
                for ln in f:
                    if ln.startswith("rchar:"):
                        rch = int(ln.split()[1])
                    elif ln.startswith("wchar:"):
                        wch = int(ln.split()[1])
        except OSError:
            pass
        return cpu, rss, rch, wch, threads
    except (OSError, ValueError, IndexError):
        return None


def run_observed(cmd, env, stdin_path, quiet, timeout=None):
    """Запускает процесс и параллельно снимает его ресурсы из /proc. Возвращает dict с итогами."""
    stdin = open(stdin_path, "rb") if stdin_path else None
    out = subprocess.DEVNULL if quiet else None
    tl = {"t": [], "cpu": [], "rss": [], "io_r": [], "io_w": [], "threads": [], "py_mem": []}
    t0, t0_ns = time.perf_counter(), time.time_ns()
    p = subprocess.Popen(cmd, env=env, stdin=stdin, stdout=out, stderr=out)
    hist: list = []
    status = ru = None
    peak_rss = 0
    try:
        while True:
            pid, status, ru = os.wait4(p.pid, os.WNOHANG)
            if pid:
                break
            now = time.perf_counter() - t0
            if timeout and now > timeout:
                p.kill()
            s = _proc_sample(p.pid)
            if s:
                cpu, rss, rch, wch, th = s
                # учёт CPU в /proc — «тиками» по 10 мс: считаем нагрузку по окну ≥ 60 мс, иначе график «пилит»
                hist.append((now, cpu))
                ref = hist[0]
                for h_ in hist:
                    if now - h_[0] >= 0.06:
                        ref = h_
                    else:
                        break
                while len(hist) > 2 and now - hist[1][0] >= 0.06:
                    hist.pop(0)
                pct = max(0.0, (cpu - ref[1]) / max(now - ref[0], 1e-6) * 100) if now > ref[0] else 0.0
                tl["t"].append(now)
                tl["cpu"].append(pct)
                tl["rss"].append(rss)
                tl["io_r"].append(rch)
                tl["io_w"].append(wch)
                tl["threads"].append(th)
                tl["py_mem"].append(0)
                peak_rss = max(peak_rss, rss)
            time.sleep(0.01 if now < 1.0 else 0.025)
    except BaseException:
        try:
            p.kill()
            os.wait4(p.pid, 0)
        except OSError:
            pass
        raise
    finally:
        if stdin:
            stdin.close()
    wall = time.perf_counter() - t0
    p.returncode = os.waitstatus_to_exitcode(status)
    peak_rss = max(peak_rss, ru.ru_maxrss * 1024)
    return {"code": p.returncode, "wall": wall, "t0_ns": t0_ns, "timeline": tl, "peak_rss": peak_rss,
            "cpu_s": ru.ru_utime + ru.ru_stime}


# ════════════════════════════════════════════════════════════════════════════
#  Разбор дампа профайлера и символизация
# ════════════════════════════════════════════════════════════════════════════
def parse_dump(path):
    d = {"hdr": None, "recs": [], "sites": [], "G": None}
    try:
        f = open(path, encoding="ascii", errors="replace")
    except OSError:
        return None
    with f:
        for line in f:
            tag = line[:1]
            p = line.split()
            if tag == "H" and len(p) >= 11:
                d["hdr"] = {"t_ctor": int(p[1]), "t_main0": int(p[2]), "t_main1": int(p[3]), "t_dtor": int(p[4]),
                            "base": int(p[5], 16), "lo": int(p[6], 16), "hi": int(p[7], 16),
                            "interval_us": int(p[8]), "n": int(p[9]), "dropped": int(p[10])}
            elif tag == "S" and len(p) >= 6:
                depth = int(p[5])
                d["recs"].append((int(p[1]), int(p[2]), int(p[3]), int(p[4]), [int(x, 16) for x in p[6:6 + depth]]))
            elif tag == "G" and len(p) >= 4:
                d["G"] = (int(p[1]), int(p[2]), int(p[3]))
            elif tag == "A" and len(p) >= 5:
                depth = int(p[4])
                d["sites"].append((int(p[1]), int(p[2]), int(p[3]), [int(x, 16) for x in p[5:5 + depth]]))
    return d if d["hdr"] else None


_LOC_RE = re.compile(r"^(.*):(\d+|\?)(?: \(discriminator \d+\))?$")


def symbolize(exe, offsets, tool=None):
    """offset → список (функция, файл, строка), от самого вложенного inline-кадра к внешнему."""
    if not offsets:
        return {}
    addr2line = tool or _tool("addr2line", "установите binutils (нужен addr2line)")
    inp = "\n".join(f"0x{o:x}" for o in sorted(offsets)) + "\n"
    p = subprocess.run([addr2line, "-e", exe, "-a", "-f", "-C", "-i"], input=inp, capture_output=True, text=True)
    res: dict[int, list] = {}
    cur = None
    pending_fn = None
    for line in p.stdout.splitlines():
        if re.match(r"^0x[0-9a-fA-F]+$", line):
            cur = int(line, 16)
            res[cur] = []
            pending_fn = None
        elif cur is not None:
            if pending_fn is None:
                pending_fn = line
            else:
                m = _LOC_RE.match(line)
                if m and m.group(2) != "?" and not m.group(1).startswith("?"):
                    res[cur].append((pending_fn, m.group(1), int(m.group(2))))
                pending_fn = None
    return res


def _norm(path, root):
    if not path:
        return None
    if not os.path.isabs(path):
        for cand in (os.path.join(root, path), os.path.join(os.getcwd(), path)):
            if os.path.exists(cand):
                return os.path.realpath(cand)
        return None
    return os.path.realpath(path)


# ════════════════════════════════════════════════════════════════════════════
#  gcov
# ════════════════════════════════════════════════════════════════════════════
def run_gcov(covdir, gcov_tool=None):
    gcda = glob.glob(os.path.join(covdir, "*.gcda"))
    if not gcda:
        return None
    gcov = gcov_tool or _tool("gcov", "gcov входит в состав GCC")
    p = subprocess.run([gcov, "--json-format", "--stdout", *[os.path.basename(g) for g in gcda]],
                       cwd=covdir, capture_output=True, text=True)
    dec = json.JSONDecoder()
    s, i, docs = p.stdout, 0, []
    while i < len(s):
        while i < len(s) and s[i] in " \r\n\t":
            i += 1
        if i >= len(s):
            break
        try:
            obj, j = dec.raw_decode(s, i)
        except ValueError:
            break
        docs.append(obj)
        i = j
    return docs


def collect_coverage(docs, root, flt, pathmap=None):
    """Объединяет данные gcov по файлам проекта: строки (счётчики) и функции."""
    lines = defaultdict(lambda: defaultdict(int))     # file → line → count
    seen = defaultdict(set)                           # file → все строки с кодом
    funcs = []                                        # (file, name, start, end, count)
    for doc in docs:
        cwd = doc.get("current_working_directory") or root
        for fl in doc.get("files", []):
            path = fl.get("file", "")
            if pathmap:
                path, cwd = pathmap(path), pathmap(cwd)
            if not os.path.isabs(path):
                path = os.path.join(cwd, path)
            path = os.path.realpath(path)
            if not flt(path):
                continue
            for ln in fl.get("lines", []):
                n = ln["line_number"]
                lines[path][n] += int(ln.get("count", 0))
                seen[path].add(n)
            for fn in fl.get("functions", []):
                funcs.append((path, fn.get("demangled_name") or fn.get("name"), fn["start_line"],
                              fn["end_line"], int(fn.get("execution_count", 0))))
    return lines, seen, funcs


# ════════════════════════════════════════════════════════════════════════════
#  Оркестрация: от исходников до «raw» для общего analyze()
# ════════════════════════════════════════════════════════════════════════════
def resolve_sources(o):
    srcs = [os.path.abspath(o.script)]
    for pat in (o.src or []):
        hits = sorted(glob.glob(pat)) or [pat]
        for h in hits:
            h = os.path.abspath(h)
            if h not in srcs:
                srcs.append(h)
    for s in srcs:
        if not os.path.isfile(s):
            raise BuildError(f"файл не найден: {s}")
    return srcs


def default_root(sources):
    dirs = [os.path.dirname(s) for s in sources]
    return os.path.commonpath(dirs) if len(dirs) > 1 else dirs[0]


def _structural_lines(path):
    """Строки из одних скобок/знаков препинания («}», «});»): gcov приписывает им код очистки на пути
    исключения, и они выглядели бы как «не выполнялось», хотя это не так."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            code = clean_source(f.read().replace("\r\n", "\n").replace("\r", "\n"))
    except OSError:
        return set()
    return {i for i, t in enumerate(code, 1) if t.strip() and re.fullmatch(r"[\s{}();,]*", t)}


def _compiler_version(cxx):
    try:
        p = subprocess.run([cxx, "--version"], capture_output=True, text=True)
        return (p.stdout or "").splitlines()[0].strip()
    except OSError:
        return cxx


def profile_cpp(o, flt, sources):
    """Строит, запускает, собирает данные. Возвращает raw для analyze()."""
    import xray_cpp_win
    if xray_cpp_win.is_windows_target():
        return xray_cpp_win.profile_cpp_win(o, flt, sources)
    if not sys.platform.startswith("linux"):
        raise BuildError("поддержка C/C++ работает только в Linux и Windows")
    workdir = tempfile.mkdtemp(prefix="xray_cpp_")
    try:
        return _profile_cpp(o, flt, sources, workdir)
    finally:
        if getattr(o, "keep_build", False):
            print(f"[xray] артефакты сборки оставлены: {workdir}", flush=True)
        else:
            shutil.rmtree(workdir, ignore_errors=True)


def coverage_from_docs(docs, root, flt, pathmap=None):
    """Данные gcov → (покрытые строки, счётчики строк, счётчики вызовов функций по блокам, исполняемые строки)."""
    covered, hits_lines, funcs_out, exec_by_file = set(), {}, {}, {}
    lines, seen, funcs = collect_coverage(docs, root, flt, pathmap)
    for path, per in lines.items():
        exec_by_file[path] = set(seen[path])
        for ln, cnt in per.items():
            if cnt > 0:
                covered.add((path, ln))
                hits_lines[(path, ln)] = (cnt, 0.0, 0.0, 0.0, None, 0)
    # функции → блоки «def» из статики (по вложенности диапазонов)
    infos = {}
    for path, name, s0, e0, cnt in funcs:
        st = infos.get(path)
        if st is None:
            st = infos[path] = static_info(path)
        if not st:
            continue
        best = None
        for b in st.blocks:
            if b.kind == "def" and b.start <= s0 <= b.end and (best is None or b.end - b.start < best.end - best.start):
                best = b
        if best is None:
            continue
        key = (path, best.name, best.start)
        cur = funcs_out.get(key, (0, 0.0, 0.0, None))
        funcs_out[key] = (cur[0] + cnt, 0.0, 0.0, None)
    return covered, hits_lines, funcs_out, exec_by_file


def finalize_coverage(stacks, covered, exec_by_file, cov_ok):
    """Без покрытия «исполняемые» строки — только те, что видели сэмплы; скобочные строки не считаем «невыполненными»."""
    sampled = {k for (_ph, st) in stacks for k in st[:1]}
    for path in {p for p, _ in sampled}:
        exec_by_file.setdefault(path, set())
    for (p, ln) in sampled:
        exec_by_file[p].add(ln)
    if not cov_ok:
        covered |= sampled
    for path, ls in exec_by_file.items():
        drop = _structural_lines(path) - {ln for (p, ln) in covered if p == path}
        EXEC_LINES[os.path.realpath(path)] = ls - drop
    return covered


def _profile_cpp(o, flt, sources, workdir):
    root = flt.root.rstrip(os.sep)
    is_c = all(ext_of(s) == ".c" for s in sources)
    cxx = os.environ.get("CC" if is_c else "CXX") or ("gcc" if is_c else "g++")
    started = time.strftime("%Y-%m-%dT%H:%M:%S")

    print("[xray] сборка библиотеки-профайлера и программы …", flush=True)
    lib = build_profiler_lib(workdir, bool(o.memory))
    if o.binary:
        exe, cov_exe = os.path.abspath(o.binary), None
        if not os.path.isfile(exe):
            raise BuildError(f"исполняемый файл не найден: {o.binary}")
    else:
        exe, cov_exe = build_target(o, sources, workdir)

    dump = os.path.join(workdir, "xray.out")
    env = dict(os.environ)
    env.pop("XRAY_ACTIVE", None)
    env["LD_PRELOAD"] = lib + (":" + env["LD_PRELOAD"] if env.get("LD_PRELOAD") else "")
    env["XRAY_OUT"] = dump
    env["XRAY_INTERVAL_US"] = str(int(max(o.interval, 0.2) * 1000))
    if o.memory:
        env["XRAY_ALLOC_SAMPLE"] = str(int(o.alloc_sample))
    cmd = [exe, *o.args]
    print(f"[xray] проход 1/2: профиль (CPU-сэмплирование, ожидания{', память' if o.memory else ''}) …", flush=True)
    r1 = run_observed(cmd, env, o.stdin, quiet=False)
    dmp = parse_dump(dump)

    status, detail = "ok", ""
    if r1["code"] < 0:
        try:
            detail = signal.Signals(-r1["code"]).name
        except ValueError:
            detail = f"сигнал {-r1['code']}"
        status = "exception"
    elif r1["code"] != 0:
        status, detail = "sysexit", str(r1["code"])
    if dmp is None:
        print("[xray] ! профайлер не оставил данных (статическая линковка? _exit()/SIGKILL?). "
              "Отчёт будет построен только по покрытию.", flush=True)

    stacks, mem_lines, alloc_lines = defaultdict(lambda: [0.0, 0.0, 0]), defaultdict(int), defaultdict(int)
    nrec = 0
    phase_mark = r1["wall"]
    shutdown_s = startup_s = 0.0
    interval_ms = o.interval
    peak_heap = 0
    wait_by_kind = defaultdict(float)
    if dmp:
        h = dmp["hdr"]
        base, lo, hi = h["base"], h["lo"], h["hi"]
        shutdown_s = max(0.0, (h["t_dtor"] - h["t_main1"]) / 1e9)
        startup_s = max(0.0, (h["t_main0"] - h["t_ctor"]) / 1e9)
        phase_mark = max(0.0, (h["t_main1"] - r1["t0_ns"]) / 1e9)
        interval_ms = h["interval_us"] / 1000.0
        # какие адреса нужно перевести в строки
        offs = set()

        def adj(i, kind):
            return 0 if (i == 0 and kind == 0) else 1

        for _, _, kind, _, pcs in dmp["recs"]:
            for i, pc in enumerate(pcs):
                if lo <= pc < hi:
                    offs.add(pc - base - adj(i, kind))
        for _, _, _, pcs in dmp["sites"]:
            for pc in pcs:
                if lo <= pc < hi:
                    offs.add(pc - base - 1)
        print(f"[xray] символизация: {len(offs)} адресов (addr2line) …", flush=True)
        sym = symbolize(exe, offs)
        pathcache = {}

        def project_frames(pcs, kind):
            out = []
            for i, pc in enumerate(pcs):
                if not (lo <= pc < hi):
                    continue
                for _fn, fpath, ln in sym.get(pc - base - adj(i, kind), ()):
                    key = pathcache.get(fpath)
                    if key is None:
                        key = pathcache[fpath] = _norm(fpath, root) or ""
                    if key and flt(key):
                        out.append((key, ln))
            return tuple(out)

        for t_ns, w_ns, kind, _tid, pcs in dmp["recs"]:
            nrec += 1
            fr = project_frames(pcs, kind)
            if not fr:
                continue
            phase = "startup" if t_ns < h["t_main0"] else ("run" if t_ns <= h["t_main1"] else "shutdown")
            ent = stacks[(phase, fr)]
            if kind == 0:
                ent[0] += w_ns / 1e9
            else:
                ent[1] += w_ns / 1e9
                wait_by_kind[kind] += w_ns / 1e9
            ent[2] += 1
        for alloc, peak, live, pcs in dmp["sites"]:
            fr = project_frames([pc for pc in pcs], 1)
            if fr:
                mem_lines[fr[0]] += peak
                alloc_lines[fr[0]] += alloc
        if dmp["G"]:
            peak_heap = dmp["G"][0]

    # ── проход 2: покрытие ──────────────────────────────────────────────────
    covered, hits_lines, funcs_out = set(), {}, {}
    exec_by_file = {}
    cov_ok = False
    if cov_exe:
        print("[xray] проход 2/2: покрытие и счётчики выполнений (gcov, вывод программы скрыт) …", flush=True)
        cenv = dict(os.environ)
        cenv.pop("LD_PRELOAD", None)
        r2 = run_observed([cov_exe, *o.args], cenv, o.stdin, quiet=True)
        docs = run_gcov(os.path.dirname(cov_exe))
        if docs:
            cov_ok = True
            covered, hits_lines, funcs_out, exec_by_file = coverage_from_docs(docs, root, flt)
            if r2["code"] != r1["code"]:
                print(f"[xray] ! код возврата в проходе покрытия ({r2['code']}) отличается от профильного ({r1['code']}): "
                      f"программа недетерминирована — счётчики могут не совпадать с профилем.", flush=True)
        else:
            print("[xray] ! gcov не вернул данных (программа упала до завершения?). Покрытие недоступно.", flush=True)

    covered = finalize_coverage(stacks, covered, exec_by_file, cov_ok)

    exact = {"lines": hits_lines, "funcs": funcs_out, "ovh_line": 0.0, "ovh_call": 0.0,
             "trunc_lines": set(), "trunc_funcs": set(), "auto": False, "budget": 0,
             "hits_only": True} if cov_ok else None

    return {
        "stacks": dict(stacks), "covered": covered, "exact": exact, "mem_lines": dict(mem_lines),
        "alloc_lines": dict(alloc_lines), "traced_peak": peak_heap, "timeline": r1["timeline"],
        "gc": {"count": 0, "total_s": 0.0, "max_s": 0.0}, "samples": nrec,
        "meta": {
            "started": started, "run_s": max(0.0, r1["wall"] - shutdown_s), "shutdown_s": shutdown_s,
            "wall_s": r1["wall"], "proc_cpu_s": r1["cpu_s"], "peak_rss": r1["peak_rss"], "status": status,
            "detail": detail, "cpu_split": "thread", "sampler_cpu_s": 0.0, "sampler_errors": 0,
            "phase_mark": phase_mark, "lang": "cpp", "compiler": _compiler_version(cxx),
            "coverage": cov_ok, "startup_s": startup_s, "wait_by_kind": {WAIT_KIND.get(k, str(k)): v for k, v in wait_by_kind.items()},
            "dropped": (dmp or {}).get("hdr", {}).get("dropped", 0) if dmp else 0,
            "interval_ms": interval_ms,
        },
    }
