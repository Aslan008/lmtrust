#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xray — «рентген» исходного кода Python.

Запускает вашу программу под наблюдением и показывает, какие строки и блоки кода
работают хорошо (зелёный), с замечаниями (жёлтый) и с серьёзными претензиями (красный).
Серым отмечен код, который в этом прогоне не выполнялся.

Что измеряется
  * СЭМПЛЕР (всегда, параллельный поток): время CPU и время ожидания (I/O, sleep,
    блокировки) на каждой строке; фазы жизненного цикла: импорт / работа / завершение.
  * ПОКРЫТИЕ (всегда, почти бесплатно): какие строки реально выполнялись.
  * ТОЧНЫЙ РЕЖИМ (--exact): число вызовов каждой строки, задержка на вызов
    (среднее / p95 / максимум), статистика по функциям. Накладные расходы
    калибруются и вычитаются.
  * ПАМЯТЬ (--memory): сколько байт удерживает каждая строка (tracemalloc).
  * РЕСУРСЫ процесса во времени: CPU, RSS, ввод-вывод, потоки, паузы GC.
  * СТАТИКА (AST): блоки кода и «запахи» (строки в цикле, поиск по списку в цикле,
    рекурсия без кэша и т.п.). Влияют на вердикт только там, где код реально горячий.
  * СРАВНЕНИЕ с прошлым прогоном (--baseline): регрессии по строкам.

Использование
    python xray.py demo_app.py
    python xray.py --exact --memory demo_app.py arg1 arg2
    python xray.py --baseline xray_report.json demo_app.py

Результат: <out>.html (интерактивный отчёт) и <out>.json (данные, база для --baseline).
Требуется Python 3.12+ (sys.monitoring). Внешних зависимостей нет (psutil — по желанию).
"""
from __future__ import annotations

import argparse
import ast
import atexit
import datetime as _dt
import gc
import json
import math
import os
import platform
import runpy
import sys
import threading
import time
import tracemalloc
import traceback
import types
from collections import defaultdict
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from xray_report import render_html, fmt_t, fmt_b  # noqa: E402
from xray_types import Smell, Block, StaticInfo  # noqa: E402
import xray_cpp  # noqa: E402

VERSION = "0.1.0"
perf = time.perf_counter
SEV = {"ok": 1, "warn": 2, "bad": 3}
HB = 26  # число корзин гистограммы задержек (степени двойки в микросекундах)


# ════════════════════════════════════════════════════════════════════════════
#  Какие файлы считаем «целевыми»
# ════════════════════════════════════════════════════════════════════════════
class TargetFilter:
    """Целевой код = .py-файлы (и C/C++-файлы в режиме C++) внутри корня проекта
    (не стандартная библиотека, не site-packages, не сам xray)."""

    SKIP = ("site-packages", "dist-packages", os.sep + ".venv" + os.sep,
            os.sep + "venv" + os.sep, os.sep + "__pycache__" + os.sep)

    def __init__(self, root, exclude):
        self.root = os.path.normcase(os.path.abspath(root)).rstrip(os.sep) + os.sep
        self.exclude = {os.path.normcase(os.path.abspath(p)) for p in exclude}
        self.cache: dict[str, bool] = {}

    def force(self, filename):
        self.cache[filename] = True

    def __call__(self, filename):
        r = self.cache.get(filename)
        if r is None:
            r = self._compute(filename)
            self.cache[filename] = r
        return r

    def _compute(self, fn):
        if not fn or fn.startswith("<"):
            return False
        p = os.path.normcase(os.path.abspath(fn))
        if not (p.endswith(".py") or xray_cpp.is_cpp_file(p)) or p in self.exclude:
            return False
        if not p.startswith(self.root):
            return False
        return not any(part in p for part in self.SKIP)


# ════════════════════════════════════════════════════════════════════════════
#  Часы CPU по потокам (отличить «считает» от «ждёт»)
# ════════════════════════════════════════════════════════════════════════════
_WIN_CYCLE_FREQ = None


def _win_reader(native_id):
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenThread(0x0800, False, native_id)  # THREAD_QUERY_LIMITED_INFORMATION
    if not h:
        h = k32.OpenThread(0x0040, False, native_id)  # THREAD_QUERY_INFORMATION
    if not h:
        raise OSError("OpenThread failed")

    cyc = ctypes.c_uint64()
    if k32.QueryThreadCycleTime(h, ctypes.byref(cyc)):
        global _WIN_CYCLE_FREQ
        if _WIN_CYCLE_FREQ is None:
            c0 = ctypes.c_uint64()
            k32.QueryThreadCycleTime(k32.GetCurrentThread(), ctypes.byref(c0))
            t0 = perf()
            while perf() - t0 < 0.02:
                pass
            t1 = perf()
            c1 = ctypes.c_uint64()
            k32.QueryThreadCycleTime(k32.GetCurrentThread(), ctypes.byref(c1))
            diff = c1.value - c0.value
            dur = t1 - t0
            _WIN_CYCLE_FREQ = (diff / dur) if dur > 0 and diff > 0 else 2.5e9
        freq = _WIN_CYCLE_FREQ

        def read_cyc():
            if not k32.QueryThreadCycleTime(h, ctypes.byref(cyc)):
                raise OSError("QueryThreadCycleTime failed")
            return cyc.value / freq
        return read_cyc

    from ctypes import wintypes
    ct, et, kt, ut = (wintypes.FILETIME() for _ in range(4))

    def read():
        if not k32.GetThreadTimes(h, ctypes.byref(ct), ctypes.byref(et),
                                  ctypes.byref(kt), ctypes.byref(ut)):
            raise OSError("GetThreadTimes failed")
        k = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
        u = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
        return (k + u) / 1e7
    return read


def make_cpu_reader(ident, native_id):
    """Возвращает функцию «накопленное CPU-время потока, с» или None."""
    if hasattr(time, "pthread_getcpuclockid"):
        try:
            cid = time.pthread_getcpuclockid(ident)
            time.clock_gettime(cid)
            return lambda: time.clock_gettime(cid)
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            return _win_reader(native_id)
        except Exception:
            pass
    return None


class ResourceProbe:
    """RSS и ввод-вывод процесса (psutil, если есть; иначе /proc)."""

    def __init__(self):
        try:
            import psutil
            self.proc = psutil.Process()
        except Exception:
            self.proc = None
        try:
            self.page = os.sysconf("SC_PAGE_SIZE")
        except Exception:
            self.page = 4096
        self.peak_rss = 0

    def rss(self):
        v = 0
        if self.proc is not None:
            try:
                v = self.proc.memory_info().rss
            except Exception:
                v = 0
        if not v:
            try:
                with open("/proc/self/statm") as f:
                    v = int(f.read().split()[1]) * self.page
            except Exception:
                v = 0
        if not v:
            try:
                import resource
                v = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
            except Exception:
                v = 0
        self.peak_rss = max(self.peak_rss, v)
        return v

    def io(self):
        if self.proc is not None:
            try:
                c = self.proc.io_counters()
                r = getattr(c, "read_chars", None)
                w = getattr(c, "write_chars", None)
                if r is None:
                    r, w = c.read_bytes, c.write_bytes
                return r, w
            except Exception:
                pass
        try:
            d = {}
            with open("/proc/self/io") as f:
                for line in f:
                    k, v = line.split(":")
                    d[k] = int(v)
            return d["rchar"], d["wchar"]
        except Exception:
            return 0, 0


class GCWatch:
    """Паузы сборщика мусора."""

    def __init__(self):
        self.t0 = None
        self.count = 0
        self.total = 0.0
        self.max = 0.0

    def __call__(self, phase, info):
        if phase == "start":
            self.t0 = perf()
        elif self.t0 is not None:
            d = perf() - self.t0
            self.t0 = None
            self.count += 1
            self.total += d
            if d > self.max:
                self.max = d

    def summary(self):
        return {"count": self.count, "total_s": self.total, "max_s": self.max}


# ════════════════════════════════════════════════════════════════════════════
#  sys.monitoring: покрытие и точный трассировщик
# ════════════════════════════════════════════════════════════════════════════
def acquire_tool(name):
    mon = sys.monitoring
    for tid in (3, 4, 5, 1, 2):
        try:
            mon.use_tool_id(tid, name)
            return tid
        except ValueError:
            continue
    raise RuntimeError("не нашлось свободного идентификатора sys.monitoring")


class Coverage:
    """Какие строки выполнялись. Каждое событие срабатывает один раз на строку
    и сразу отключается — накладные расходы после прогрева ≈ 0."""

    def __init__(self, flt, covered):
        self.flt = flt
        self.covered = covered

    def install(self):
        mon = sys.monitoring
        self.tid = acquire_tool("xray-coverage")
        mon.register_callback(self.tid, mon.events.LINE, self.on_line)
        mon.set_events(self.tid, mon.events.LINE)

    def on_line(self, code, line):
        fn = code.co_filename
        ok = self.flt.cache.get(fn)
        if ok is None:
            ok = self.flt(fn)
        if ok:
            self.covered.add((fn, line))
        return sys.monitoring.DISABLE

    def uninstall(self):
        mon = sys.monitoring
        mon.set_events(self.tid, 0)
        mon.register_callback(self.tid, mon.events.LINE, None)
        mon.free_tool_id(self.tid)


_frexp = math.frexp


def _bucket(seconds):
    # = int(мкс).bit_length(), но без временных int (они дороги под tracemalloc)
    b = _frexp(seconds * 1e6)[1]
    if b < 0:
        return 0
    return b if b < HB else HB - 1


def hist_quantile(hist, q, cap):
    total = sum(hist)
    if not total:
        return 0.0
    acc = 0
    for b, c in enumerate(hist):
        acc += c
        if acc >= total * q:
            return min((1 << b) * 1e-6, cap)
    return cap


# Кадр — обычный список (создаётся и читается быстрее объекта). Раскладка:
#   0 code    1 файл    2 ключ функции    3 текущая строка (0 — ещё нет)
#   4 t начала строки   5 время вызванных функций проекта   6 их число
#   7 t входа в функцию   8 записи строк этого кода {строка: rec}   9 запись функции
#   10 бюджет кода — общий для всех кадров этого кода список [осталось событий]
class _TD:
    """Данные одного потока (у каждого потока свои — без гонок)."""
    __slots__ = ("stack", "recs", "funcs")

    def __init__(self):
        self.stack = []
        self.recs = {}    # id(code) -> (файл, {строка: [hits, self, incl, max, hist, child_calls]}, id(code))
        self.funcs = {}   # (файл, qualname, firstlineno) -> [calls, incl, max, hist]


class ExactTracer:
    """Точная трассировка строк и вызовов на sys.monitoring.

    Время строки = от её начала до начала следующей строки того же кадра.
    «Собственное» время = это время минус время вызванных функций проекта; вызовы
    библиотек (json, re, sleep, …) остаются в строке, которая их вызвала — это и есть
    её настоящая цена.

    События LINE/RETURN/YIELD/RESUME включаются ЛОКАЛЬНО, только для кода проекта, при первом
    входе в него: код библиотек не вызывает наших колбэков вообще.

    budget — бюджет на каждый код (функцию): после стольких событий LINE наблюдение за этим кодом
    выключается (set_local_events(…, 0)) и он дальше работает на полной скорости. Так накладные
    расходы ограничены сверху и не растут с длиной программы. budget=None — без ограничений.

    Горячий путь (on_line) написан без вложенных вызовов и без создания объектов
    на каждое событие: именно он определяет, во сколько раз замедляется программа."""

    def __init__(self, flt, budget=None):
        self.flt = flt
        self.tds: dict[int, _TD] = {}
        self.tl = threading.local()         # td текущего потока без аллокаций (get_ident() создаёт int)
        self.cinfo: dict[int, tuple] = {}   # id(code) -> (code, ключ функции, бюджет, id); code держим, чтобы id не переиспользовался
        self.exhausted: set[int] = set()    # id(code), у которых бюджет исчерпан
        self.budget = float(budget) if budget else float("inf")
        self._reg_lock = threading.Lock()
        self.ovh_line = 0.0
        self.ovh_call = 0.0

    def install(self):
        mon = sys.monitoring
        E = mon.events
        self.tid = acquire_tool("xray-exact")
        self.local = E.LINE | E.PY_RETURN | E.PY_YIELD | E.PY_RESUME   # PY_UNWIND локальным быть не может
        for ev, cb in ((E.PY_START, self.on_start), (E.PY_RESUME, self.on_resume),
                       (E.PY_RETURN, self.on_return), (E.PY_YIELD, self.on_yield),
                       (E.PY_UNWIND, self.on_unwind), (E.LINE, self.on_line)):
            mon.register_callback(self.tid, ev, cb)
        mon.set_events(self.tid, E.PY_START | E.PY_UNWIND)   # глобально — только это

    def uninstall(self):
        mon = sys.monitoring
        for info in list(self.cinfo.values()):
            try:
                mon.set_local_events(self.tid, info[0], 0)
            except Exception:
                pass
        mon.set_events(self.tid, 0)
        for name in ("PY_START", "PY_RESUME", "PY_RETURN", "PY_YIELD", "PY_UNWIND", "LINE"):
            mon.register_callback(self.tid, getattr(mon.events, name), None)
        mon.free_tool_id(self.tid)

    # ── вспомогательное (медленный путь) ───────────────────────────────────
    def _td(self):
        td = _TD()
        self.tds[threading.get_ident()] = td   # реестр для сбора результатов (редкий путь)
        self.tl.td = td
        return td

    def _register(self, code, fn):
        """Первый вход в код проекта: заводим запись и включаем для него локальные события."""
        with self._reg_lock:
            info = self.cinfo.get(id(code))
            if info is not None:
                return info
            info = (code, (fn, code.co_qualname, code.co_firstlineno), [self.budget], id(code))
            self.cinfo[id(code)] = info
            sys.monitoring.set_local_events(self.tid, code, self.local)
            return info

    def _push(self, code, info, now, count_call):
        try:
            td = self.tl.td
        except AttributeError:
            td = self._td()
        fkey = info[1]
        cid = info[3]
        r = td.recs.get(cid)
        if r is None:
            r = td.recs[cid] = (fkey[0], {}, cid)
        frec = td.funcs.get(fkey)
        if frec is None:
            frec = td.funcs[fkey] = [0.0, 0.0, 0.0, [0.0] * HB]
        if count_call:
            frec[0] += 1.0
        td.stack.append([code, fkey[0], fkey, 0, now, 0.0, 0.0, now, r[1], frec, info[2]])

    def _resync(self, td, code, now):
        """Потеряли синхронизацию (генератор возобновлён без события, наблюдение включилось посреди
        вызова): ищем кадр в стеке или считаем, что старт пропустили."""
        st = td.stack
        for i in range(len(st) - 1, -1, -1):
            if st[i][0] is code:
                del st[i + 1:]
                return st[i]
        info = self.cinfo.get(id(code))
        if info is None:
            return None
        self._push(code, info, now, False)
        return st[-1]

    def _exhaust(self, code):
        """Бюджет кода исчерпан: наблюдение за ним выключается, его кадры из стека убираем."""
        self.exhausted.add(id(code))
        try:
            sys.monitoring.set_local_events(self.tid, code, 0)
        except Exception:
            pass
        try:
            st = self.tl.td.stack
            st[:] = [f for f in st if f[0] is not code]
        except AttributeError:
            pass

    @staticmethod
    def _finish_line(fr, now):
        total = now - fr[4]
        selft = total - fr[5]
        if selft < 0.0:
            selft = 0.0
        recs = fr[8]
        ln = fr[3]
        rec = recs.get(ln)
        if rec is None:
            rec = recs[ln] = [0.0, 0.0, 0.0, 0.0, [0.0] * HB, 0.0]
        rec[0] += 1.0
        rec[1] += selft
        rec[2] += total
        if total > rec[3]:
            rec[3] = total
        rec[4][_bucket(total)] += 1.0
        rec[5] += fr[6]
        fr[6] = 0.0

    def _leave(self, code, now):
        try:
            td = self.tl.td
        except AttributeError:
            return
        st = td.stack
        if not st:
            return
        if st[-1][0] is not code:
            idx = None
            for i in range(len(st) - 1, -1, -1):
                if st[i][0] is code:
                    idx = i
                    break
            if idx is None:
                return
            del st[idx + 1:]
        fr = st.pop()
        if fr[3]:
            self._finish_line(fr, now)
        total = now - fr[7]
        f = fr[9]
        f[1] += total
        if total > f[2]:
            f[2] = total
        f[3][_bucket(total)] += 1.0
        if st:
            parent = st[-1]
            parent[5] += total
            parent[6] += 1.0
        bud = fr[10]
        bud[0] -= 1.0
        if bud[0] < 0.0:
            self._exhaust(code)

    # ── события ────────────────────────────────────────────────────────────
    def on_start(self, code, offset):
        info = self.cinfo.get(id(code))
        if info is None:
            fn = code.co_filename
            ok = self.flt.cache.get(fn)
            if ok is None:
                ok = self.flt(fn)
            if not ok:
                return sys.monitoring.DISABLE      # код библиотеки: больше не беспокоить
            info = self._register(code, fn)
        bud = info[2]
        bud[0] -= 1.0                              # бюджет списывается за событие ЛЮБОГО типа: у однострочного
        if bud[0] < 0.0:                           # генератора строки почти не «срабатывают», зато YIELD/RESUME — миллионы
            self._exhaust(code)
            return sys.monitoring.DISABLE          # бюджет исчерпан: больше не беспокоить
        self._push(code, info, perf(), True)

    def on_resume(self, code, offset):
        info = self.cinfo.get(id(code))
        if info is None:
            return
        bud = info[2]
        bud[0] -= 1.0
        if bud[0] < 0.0:
            self._exhaust(code)
            return
        self._push(code, info, perf(), False)

    def on_line(self, code, line, _perf=perf, _frexp=_frexp, _hb=HB):
        now = _perf()
        try:
            td = self.tl.td
        except AttributeError:
            td = self._td()
        st = td.stack
        if st and st[-1][0] is code:
            fr = st[-1]
        else:
            fr = self._resync(td, code, now)
            if fr is None:
                return
        bud = fr[10]
        bud[0] -= 1.0
        if bud[0] < 0.0:
            self._exhaust(code)
            return
        ln = fr[3]
        if ln:   # закрываем предыдущую строку кадра (то же, что _finish_line, но без вызова)
            total = now - fr[4]
            selft = total - fr[5]
            if selft < 0.0:
                selft = 0.0
            recs = fr[8]
            rec = recs.get(ln)
            if rec is None:
                rec = recs[ln] = [0.0, 0.0, 0.0, 0.0, [0.0] * _hb, 0.0]
            rec[0] += 1.0
            rec[1] += selft
            rec[2] += total
            if total > rec[3]:
                rec[3] = total
            b = _frexp(total * 1e6)[1]
            if b < 0:
                b = 0
            rec[4][b if b < _hb else _hb - 1] += 1.0
            rec[5] += fr[6]
            fr[6] = 0.0
        fr[3] = line
        fr[4] = now
        fr[5] = 0.0

    def on_return(self, code, offset, retval):
        self._leave(code, perf())

    def on_yield(self, code, offset, retval):
        self._leave(code, perf())

    def on_unwind(self, code, offset, exc):
        # глобальное событие (для любого кода): реагируем только если это кадр, который мы ведём
        try:
            st = self.tl.td.stack
        except AttributeError:
            return
        if st and st[-1][0] is code:
            self._leave(code, perf())

    # ── сбор результатов ───────────────────────────────────────────────────
    def _merged(self):
        lines, funcs = {}, {}
        trunc_lines, trunc_funcs = set(), set()
        for td in self.tds.values():
            for fn, recs, cid in td.recs.values():
                cut = cid in self.exhausted
                for ln, r in recs.items():
                    k = (fn, ln)
                    if cut:
                        trunc_lines.add(k)
                    m = lines.get(k)
                    if m is None:
                        lines[k] = [r[0], r[1], r[2], r[3], list(r[4]), r[5]]
                    else:
                        m[0] += r[0]; m[1] += r[1]; m[2] += r[2]
                        m[3] = max(m[3], r[3]); m[5] += r[5]
                        for i, c in enumerate(r[4]):
                            m[4][i] += c
            for k, r in td.funcs.items():
                m = funcs.get(k)
                if m is None:
                    funcs[k] = [r[0], r[1], r[2], list(r[3])]
                else:
                    m[0] += r[0]; m[1] += r[1]; m[2] = max(m[2], r[2])
                    for i, c in enumerate(r[3]):
                        m[3][i] += c
        for cid in self.exhausted:
            info = self.cinfo.get(cid)
            if info:
                trunc_funcs.add(info[1])
        for m in lines.values():          # счётчики копились во float — отдаём целыми
            m[0] = int(m[0]); m[5] = int(m[5]); m[4] = [int(c) for c in m[4]]
        for m in funcs.values():
            m[0] = int(m[0]); m[3] = [int(c) for c in m[3]]
        return lines, funcs, trunc_lines, trunc_funcs

    # ── калибровка накладных расходов ──────────────────────────────────────
    def calibrate(self):
        fname = "<xray-calibration>"
        self.flt.force(fname)
        saved, self.budget = self.budget, float("inf")      # калибровка — без бюджета
        src = ("def _cal_callee():\n    pass\n"
               "def _cal(n):\n    for _i in range(n):\n        a = 1\n        _cal_callee()\n"
               "_cal(30000)\n")
        exec(compile(src, fname, "exec"), {})
        self.budget = saved
        lines, _, _, _ = self._merged()
        a, c = lines.get((fname, 5)), lines.get((fname, 6))
        if a and c and a[0] and c[0]:
            self.ovh_line = a[1] / a[0]
            self.ovh_call = max(0.0, c[1] / c[0] - self.ovh_line)
        self.tds = {}
        self.tl = threading.local()
        self.exhausted = set()

    def collect(self):
        lines, funcs, tl_, tf_ = self._merged()
        return {"lines": lines, "funcs": funcs, "trunc_lines": tl_, "trunc_funcs": tf_,
                "ovh_line": self.ovh_line, "ovh_call": self.ovh_call,
                "auto": self.budget != float("inf"), "budget": 0 if self.budget == float("inf") else int(self.budget)}


# ════════════════════════════════════════════════════════════════════════════
#  Сэмплер — наблюдатель, работающий параллельно с программой
# ════════════════════════════════════════════════════════════════════════════
class RunState:
    phase = "run"


class Sampler(threading.Thread):
    """Параллельный поток-наблюдатель.

    Каждые `interval` секунд снимает стек КАЖДОГО потока программы и по часам CPU
    потока определяет, считал ли он (CPU) или ждал (I/O, sleep, блокировка).
    Время интервала записывается на строку, которая сейчас выполняется
    (самая верхняя строка проекта в стеке), а также засчитывается как «включающее»
    для всех строк проекта, присутствующих в стеке."""

    def __init__(self, flt, interval, state, probe, trace_mem, mem_every, main_ident):
        super().__init__(name="xray-sampler", daemon=True)
        self.flt = flt
        self.interval = interval
        self.state = state
        self.probe = probe
        self.trace_mem = trace_mem
        self.mem_every = mem_every
        self.main_ident = main_ident
        self.stacks: dict = {}
        self.timeline = {k: [] for k in ("t", "cpu", "rss", "io_r", "io_w", "threads", "py_mem")}
        self.mem_lines: dict = {}
        self.samples = 0
        self.errors = 0
        self.cpu_mode = "thread"
        self.own_cpu = 0.0
        self.stall_s = 0.0           # время, когда поток был готов к работе, но ОС не дала CPU (перегрузка машины)
        self.t0 = perf()
        self._halt = threading.Event()
        self.mem_lock = threading.Lock()

    def stop(self):
        self._halt.set()

    # ── память по строкам ──────────────────────────────────────────────────
    def snapshot_lines(self):
        if not tracemalloc.is_tracing():
            return
        with self.mem_lock:
            snap = tracemalloc.take_snapshot()
            per = defaultdict(int)
            for st in snap.statistics("traceback"):
                for fr in reversed(st.traceback):  # от самого внутреннего кадра
                    if self.flt(fr.filename):
                        per[(fr.filename, fr.lineno)] += st.size
                        break
            for k, v in per.items():
                if v > self.mem_lines.get(k, 0):
                    self.mem_lines[k] = v

    # ── основной цикл ──────────────────────────────────────────────────────
    def run(self):
        me = threading.get_ident()
        readers: dict[int, list] = {}
        interval = self.interval
        flt_cache = self.flt.cache
        last = perf()
        last_pt = time.process_time()
        next_res = last
        next_mem = last + self.mem_every

        def rebase():
            for rd in readers.values():
                try:
                    rd[1] = rd[0]()
                except Exception:
                    pass

        while not self._halt.is_set():
            time.sleep(interval)
            try:
                now = perf()
                dt = now - last
                last = now
                frames = sys._current_frames()
                # потоки, которых уже нет
                for gone in [i for i in readers if i not in frames]:
                    fd_ = readers.pop(gone)[2:]
                    if fd_ and fd_[0] is not None:
                        try:
                            os.close(fd_[0])
                        except OSError:
                            pass
                for ident, frame in frames.items():
                    if ident == me:
                        continue
                    rd = readers.get(ident)
                    if rd is None:
                        native = ident
                        for t in threading.enumerate():
                            if t.ident == ident:
                                native = t.native_id
                                break
                        reader = make_cpu_reader(ident, native)
                        if reader is None and ident == self.main_ident:
                            reader = lambda: time.process_time() - time.thread_time()
                            self.cpu_mode = "approx"
                        if reader is None:
                            self.cpu_mode = "approx"
                            readers[ident] = [None, 0.0, None]
                            continue
                        fd_ = None
                        if _LINUX:
                            try:
                                fd_ = os.open(f"/proc/self/task/{native}/stat", os.O_RDONLY | os.O_CLOEXEC)
                            except OSError:
                                fd_ = None
                        try:
                            readers[ident] = [reader, reader(), fd_]
                        except Exception:
                            pass
                        continue  # первый раз только запоминаем базу
                    if rd[0] is None:
                        dcpu = dt
                    else:
                        try:
                            c = rd[0]()
                        except Exception:
                            if rd[2] is not None:
                                try:
                                    os.close(rd[2])
                                except OSError:
                                    pass
                            del readers[ident]
                            continue
                        dcpu = c - rd[1]
                        rd[1] = c
                        if dcpu < 0.0:
                            dcpu = 0.0
                        elif dcpu > dt:
                            dcpu = dt
                        # поток готов к работе (R), но CPU не получил — его вытеснили, а не он ждёт: считаем это нагрузкой
                        # (на свободной машине эта работа выполнилась бы), а долю такого времени показываем отдельно
                        if rd[2] is not None and dcpu < 0.7 * dt:
                            try:
                                b = os.pread(rd[2], 160, 0)
                                k = b.rfind(b")")
                                if k >= 0 and b[k + 2:k + 3] == b"R":
                                    self.stall_s += dt - dcpu
                                    dcpu = dt
                            except OSError:
                                pass
                    stack = []
                    startup = False
                    f = frame
                    depth = 0
                    while f is not None and depth < 400:
                        co = f.f_code
                        fn = co.co_filename
                        ok = flt_cache.get(fn)
                        if ok is None:
                            ok = self.flt(fn)
                        if ok:
                            stack.append((fn, f.f_lineno or co.co_firstlineno))
                        elif not startup and fn.startswith("<frozen importlib"):
                            startup = True
                        f = f.f_back
                        depth += 1
                    if not stack:
                        continue
                    phase = "shutdown" if self.state.phase == "shutdown" else ("startup" if startup else "run")
                    key = (phase, tuple(stack))
                    acc = self.stacks.get(key)
                    if acc is None:
                        self.stacks[key] = [dcpu, dt - dcpu, 1]
                    else:
                        acc[0] += dcpu
                        acc[1] += dt - dcpu
                        acc[2] += 1
                    self.samples += 1

                # ресурсы процесса ~10 раз в секунду
                if now >= next_res:
                    pt = time.process_time()
                    dw = max(now - self.t0 - (self.timeline["t"][-1] if self.timeline["t"] else 0.0), 1e-6)
                    tl = self.timeline
                    tl["t"].append(now - self.t0)
                    tl["cpu"].append(100.0 * (pt - last_pt) / dw)
                    last_pt = pt
                    tl["rss"].append(self.probe.rss())
                    r, w = self.probe.io()
                    tl["io_r"].append(r)
                    tl["io_w"].append(w)
                    tl["threads"].append(threading.active_count() - 1)
                    tl["py_mem"].append(tracemalloc.get_traced_memory()[0] if tracemalloc.is_tracing() else 0)
                    next_res = now + 0.1

                # снимок памяти по строкам (с адаптивной редкостью — он дорогой)
                if self.trace_mem and now >= next_mem:
                    a = perf()
                    self.snapshot_lines()
                    dur = perf() - a
                    next_mem = perf() + max(self.mem_every, dur * 15)
                    last = perf()   # время снимка не приписываем программе
                    rebase()
            except Exception:
                self.errors += 1
        try:
            self.own_cpu = time.thread_time()
        except Exception:
            pass


# ════════════════════════════════════════════════════════════════════════════
#  Статический анализ (AST): блоки и «запахи»
# ════════════════════════════════════════════════════════════════════════════
CACHE_DECOS = {"lru_cache", "cache", "cached_property", "memoize", "memoized"}


def _dotted(n):
    parts = []
    while isinstance(n, ast.Attribute):
        parts.append(n.attr)
        n = n.value
    if isinstance(n, ast.Name):
        parts.append(n.id)
        return ".".join(reversed(parts))
    return None


def _is_str_node(n):
    return isinstance(n, ast.JoinedStr) or (isinstance(n, ast.Constant) and isinstance(n.value, str))


class StaticAnalyzer(ast.NodeVisitor):
    def __init__(self, src_lines):
        self.src = src_lines
        self.blocks: list[Block] = []
        self.bstack: list[Block] = []
        self.smells: dict[int, list[Smell]] = defaultdict(list)
        self.loop_at: dict[int, int] = {}
        self.loop = 0
        self.fn = [{"name": None, "cached": False, "str": set(), "list": set(), "rec": []}]

    # ── вспомогательные ───────────────────────────────────────────────────
    def _hdr(self, node):
        i = node.lineno - 1
        return self.src[i].strip()[:70] if 0 <= i < len(self.src) else ""

    def _block(self, node, kind, name, start=None):
        b = Block(len(self.blocks), kind, name, start or node.lineno,
                  getattr(node, "end_lineno", None) or node.lineno, len(self.bstack))
        self.blocks.append(b)
        self.bstack.append(b)
        return b

    def _smell(self, line, code, sev, msg, fix):
        if not any(s.code == code for s in self.smells[line]):
            self.smells[line].append(Smell(code, sev, msg, fix))

    def _mark_loop(self, node):
        end = getattr(node, "end_lineno", node.lineno)
        for ln in range(node.lineno, end + 1):
            if self.loop > self.loop_at.get(ln, 0):
                self.loop_at[ln] = self.loop

    def _lists(self):
        s = set(self.fn[0]["list"])
        s |= self.fn[-1]["list"]
        return s

    def _strs(self):
        return self.fn[0]["str"] | self.fn[-1]["str"]

    def _is_list_like(self, n):
        if isinstance(n, ast.Name):
            return n.id in self._lists()
        if isinstance(n, ast.ListComp):
            return True
        return isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "list"

    # ── блоки ─────────────────────────────────────────────────────────────
    def visit_FunctionDef(self, node):
        first = min([node.lineno] + [d.lineno for d in node.decorator_list])
        self._block(node, "def", node.name, start=first)
        cached = False
        for d in node.decorator_list:
            t = d.func if isinstance(d, ast.Call) else d
            nm = (_dotted(t) or "").split(".")[-1]
            if nm in CACHE_DECOS:
                cached = True
        ctx = {"name": node.name, "cached": cached, "str": set(), "list": set(), "rec": []}
        a = node.args
        for arg in a.posonlyargs + a.args + a.kwonlyargs:
            ann = arg.annotation
            base = ann.value if isinstance(ann, ast.Subscript) else ann
            nm = base.id if isinstance(base, ast.Name) else None
            if nm in ("list", "List"):
                ctx["list"].add(arg.arg)
            elif nm == "str":
                ctx["str"].add(arg.arg)
        self.fn.append(ctx)
        saved, self.loop = self.loop, 0
        self.generic_visit(node)
        self.loop = saved
        self.fn.pop()
        self.bstack.pop()
        if ctx["rec"] and not cached:
            sev = "bad" if len(ctx["rec"]) >= 2 else "info"
            for ln in ctx["rec"]:
                self._smell(ln, "recursion", sev,
                            "ветвящаяся рекурсия без кэша: возможен экспоненциальный рост числа вызовов"
                            if sev == "bad" else "рекурсивный вызов",
                            "добавьте @functools.lru_cache / мемоизацию или перейдите к итеративному варианту")

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self._block(node, "class", node.name)
        self.generic_visit(node)
        self.bstack.pop()

    def _plain(self, node, kind):
        self._block(node, kind, self._hdr(node))
        self.generic_visit(node)
        self.bstack.pop()

    def visit_If(self, node):
        self._plain(node, "if")

    def visit_Try(self, node):
        self._plain(node, "try")

    visit_TryStar = visit_Try

    def visit_With(self, node):
        self._plain(node, "with")

    visit_AsyncWith = visit_With

    def visit_Match(self, node):
        self._plain(node, "match")

    # ── циклы ─────────────────────────────────────────────────────────────
    def _enter_loop(self, node):
        self.loop += 1
        self._mark_loop(node)
        if self.loop >= 2:
            sev = "warn" if self.loop >= 3 else "info"
            self._smell(node.lineno, "nested_loop", sev,
                        f"вложенный цикл, глубина {self.loop}: сложность может расти как O(n^{self.loop})",
                        "проверьте алгоритм: set/dict вместо перебора, предвычисление, сортировка + два указателя, NumPy")

    def visit_For(self, node, kind="for"):
        self._block(node, kind, self._hdr(node))
        self.visit(node.iter)                      # вычисляется один раз, вне цикла
        if isinstance(node.iter, ast.Call) and isinstance(node.iter.func, ast.Name) \
                and node.iter.func.id == "range" and node.iter.args \
                and isinstance(node.iter.args[0], ast.Call) \
                and isinstance(node.iter.args[0].func, ast.Name) and node.iter.args[0].func.id == "len":
            self._smell(node.lineno, "range_len", "info", "range(len(x)) вместо перебора элементов",
                        "используйте for item in x или enumerate(x)")
        self._enter_loop(node)
        self.visit(node.target)
        for s in node.body:
            self.visit(s)
        self.loop -= 1
        for s in node.orelse:
            self.visit(s)
        self.bstack.pop()

    def visit_AsyncFor(self, node):
        self.visit_For(node)

    def visit_While(self, node):
        self._block(node, "while", self._hdr(node))
        self._enter_loop(node)
        self.visit(node.test)
        for s in node.body:
            self.visit(s)
        self.loop -= 1
        for s in node.orelse:
            self.visit(s)
        self.bstack.pop()

    def _comp(self, node, elts):
        gens = node.generators
        self.visit(gens[0].iter)
        self.loop += 1
        self._mark_loop(node)
        if self.loop >= 2:
            self._smell(node.lineno, "nested_loop", "info",
                        f"вложенный перебор (генератор/comprehension), глубина {self.loop}",
                        "проверьте алгоритмическую сложность")
        self.visit(gens[0].target)
        for c in gens[0].ifs:
            self.visit(c)
        for g in gens[1:]:
            self.visit(g.iter); self.visit(g.target)
            for c in g.ifs:
                self.visit(c)
        for e in elts:
            self.visit(e)
        self.loop -= 1

    def visit_ListComp(self, n): self._comp(n, [n.elt])
    def visit_SetComp(self, n): self._comp(n, [n.elt])
    def visit_GeneratorExp(self, n): self._comp(n, [n.elt])
    def visit_DictComp(self, n): self._comp(n, [n.key, n.value])

    # ── присваивания ──────────────────────────────────────────────────────
    def _track(self, name, value, ctx):
        ctx["str"].discard(name)
        ctx["list"].discard(name)
        if _is_str_node(value):
            ctx["str"].add(name)
        elif isinstance(value, (ast.List, ast.ListComp)) or (
                isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "list"):
            ctx["list"].add(name)

    def visit_Assign(self, node):
        ctx = self.fn[-1]
        for t in node.targets:
            if isinstance(t, ast.Name):
                v = node.value
                if self.loop > 0 and isinstance(v, ast.BinOp) and isinstance(v.op, ast.Add) \
                        and isinstance(v.left, ast.Name) and v.left.id == t.id:
                    if t.id in self._strs() or _is_str_node(v.right):
                        self._smell(node.lineno, "str_concat", "warn",
                                    "конкатенация строки в цикле (может копировать всю строку на каждой итерации; CPython оптимизирует не всегда)",
                                    "собирайте части в список и делайте ''.join(parts) после цикла")
                    elif isinstance(v.right, ast.List):
                        self._smell(node.lineno, "list_concat", "warn",
                                    "x = x + [...] в цикле копирует список целиком на каждой итерации",
                                    "используйте x.append(...) или x.extend(...)")
                self._track(t.id, v, ctx)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if isinstance(node.target, ast.Name):
            ann = node.annotation
            base = ann.value if isinstance(ann, ast.Subscript) else ann
            nm = base.id if isinstance(base, ast.Name) else None
            ctx = self.fn[-1]
            if nm in ("list", "List"):
                ctx["list"].add(node.target.id)
            elif nm == "str":
                ctx["str"].add(node.target.id)
            elif node.value is not None:
                self._track(node.target.id, node.value, ctx)
        self.generic_visit(node)

    def visit_AugAssign(self, node):
        if self.loop > 0 and isinstance(node.op, ast.Add):
            is_str = _is_str_node(node.value) or (
                isinstance(node.target, ast.Name) and node.target.id in self._strs())
            if is_str:
                self._smell(node.lineno, "str_concat", "warn",
                            "конкатенация строки в цикле (может копировать всю строку на каждой итерации; CPython оптимизирует не всегда)",
                            "собирайте части в список и делайте ''.join(parts) после цикла")
        self.generic_visit(node)

    # ── сравнения и вызовы ────────────────────────────────────────────────
    def visit_Compare(self, node):
        if self.loop > 0:
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, (ast.In, ast.NotIn)) and self._is_list_like(comp):
                    self._smell(node.lineno, "list_in", "warn",
                                "проверка `in` по списку внутри цикла: O(n) на каждую итерацию",
                                "храните данные в set или dict — проверка станет O(1)")
        self.generic_visit(node)

    def visit_Call(self, node):
        name = _dotted(node.func) or ""
        attr = node.func.attr if isinstance(node.func, ast.Attribute) else None
        ln = node.lineno
        L = self.loop
        cur = self.fn[-1]
        if cur["name"]:
            if (isinstance(node.func, ast.Name) and node.func.id == cur["name"]) or (
                    attr == cur["name"] and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in ("self", "cls")):
                cur["rec"].append(ln)
        if name in ("time.sleep", "sleep", "asyncio.sleep"):
            self._smell(ln, "sleep", "info", "явная пауза (sleep) блокирует выполнение",
                        "если это ожидание ресурса — используйте события/очереди/опрос с обратной связью вместо фиксированной паузы")
        if L > 0:
            if name == "sorted" or attr == "sort":
                self._smell(ln, "sort_in_loop", "warn", "сортировка внутри цикла: O(n log n) на каждой итерации",
                            "отсортируйте один раз вне цикла или используйте heapq/bisect")
            if name == "re.compile":
                self._smell(ln, "recompile", "warn", "re.compile внутри цикла", "вынесите компиляцию регулярки за цикл")
            if name == "open":
                self._smell(ln, "open_in_loop", "warn", "открытие файла внутри цикла", "откройте файл один раз вне цикла")
            if name.endswith("deepcopy"):
                self._smell(ln, "deepcopy", "warn", "deepcopy внутри цикла — очень дорогая операция",
                            "копируйте только изменяемые части или используйте неизменяемые структуры")
            if attr == "insert" and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == 0:
                self._smell(ln, "insert0", "warn", "вставка в начало списка: O(n) на каждую вставку",
                            "используйте collections.deque.appendleft")
            if attr == "pop" and len(node.args) == 1 and isinstance(node.args[0], ast.Constant) and node.args[0].value == 0:
                self._smell(ln, "pop0", "warn", "pop(0) у списка: O(n)", "используйте collections.deque.popleft")
            if attr in ("index", "count", "remove") and isinstance(node.func.value, ast.Name) \
                    and node.func.value.id in self._lists():
                self._smell(ln, "list_scan", "warn", f"list.{attr}() внутри цикла: линейный проход на каждой итерации",
                            "используйте dict/set для индексации")
            if name.split(".")[0] in ("requests", "httpx", "aiohttp") or name.endswith("urlopen"):
                self._smell(ln, "net_in_loop", "warn", "сетевой запрос внутри цикла",
                            "батчинг, сессия с keep-alive, кэш или параллельные запросы")
            if name.startswith("subprocess."):
                self._smell(ln, "proc_in_loop", "warn", "запуск процесса внутри цикла", "батчинг или одна долгоживущая подпрограмма")
            if name == "print":
                self._smell(ln, "print_in_loop", "info", "print в цикле (вывод в консоль медленный)",
                            "накопите вывод и напишите разом либо используйте logging с буфером")
        if name in ("sum", "any", "all", "min", "max") and node.args and isinstance(node.args[0], ast.ListComp):
            self._smell(ln, "listcomp_arg", "info", f"{name}([...]) строит лишний список в памяти",
                        "передайте генератор без квадратных скобок")
        self.generic_visit(node)


def _collect_exec_lines(code, out):
    for _, _, ln in code.co_lines():
        if ln:
            out.add(ln)
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            _collect_exec_lines(c, out)


def static_analyze(path):
    if xray_cpp.is_cpp_file(path):
        return xray_cpp.static_info(path)
    try:
        import tokenize
        with tokenize.open(path) as f:
            src = f.read()
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None
    lines = src.splitlines()
    exec_lines: set[int] = set()
    blocks, smells, loop_at = [], {}, {}
    try:
        tree = ast.parse(src, path)
        an = StaticAnalyzer(lines)
        an.visit(tree)
        blocks, smells, loop_at = an.blocks, an.smells, an.loop_at
        _collect_exec_lines(compile(src, path, "exec"), exec_lines)
    except (SyntaxError, ValueError, RecursionError):
        pass
    return StaticInfo(path, lines, exec_lines, blocks, smells, loop_at)


# ════════════════════════════════════════════════════════════════════════════
#  Запуск программы под наблюдением
# ════════════════════════════════════════════════════════════════════════════
def profile_run(script, args, flt, o):
    interval = max(o.interval, 0.2) / 1000.0
    gcw = GCWatch()
    gc.callbacks.append(gcw)
    probe = ResourceProbe()
    state = RunState()
    covered: set = set()
    tracer = cov = None

    if o.memory:
        tracemalloc.start(max(1, o.mem_frames))
    if o.exact or o.auto:
        tracer = ExactTracer(flt, budget=o.auto_budget if not o.exact else None)
        tracer.install()
        tracer.calibrate()
    if not o.exact:      # в --auto трассировка усекается бюджетом → покрытие считаем отдельно и дёшево
        cov = Coverage(flt, covered)
        cov.install()

    sampler = Sampler(flt, interval, state, probe, o.memory, o.mem_every, threading.main_thread().ident)
    old_switch = sys.getswitchinterval()
    sys.setswitchinterval(0.0005)   # чтобы сэмплер быстрее получал GIL
    old_argv, old_path = sys.argv, list(sys.path)
    sys.argv = [script] + list(args)
    sys.path.insert(0, os.path.dirname(script))

    status, detail = "ok", ""
    cpu0 = time.process_time()
    started = _dt.datetime.now().isoformat(timespec="seconds")
    t0 = perf()
    sampler.t0 = t0
    sampler.start()
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as e:
        status, detail = "sysexit", str(e.code)
    except BaseException:
        status = "exception"
        detail = traceback.format_exc().strip().splitlines()[-1]
        traceback.print_exc()
    for t in threading.enumerate():   # дожидаемся рабочих потоков программы
        if t is not threading.main_thread() and t is not sampler and not t.daemon:
            t.join()
    t1 = perf()
    if o.memory:
        sampler.snapshot_lines()      # что удерживается к концу работы
    state.phase = "shutdown"
    try:
        atexit._run_exitfuncs()       # обработчики завершения — тоже под наблюдением
    except BaseException:
        traceback.print_exc()
    t2 = perf()
    cpu1 = time.process_time()
    sampler.stop()
    sampler.join(timeout=2)

    exact = None
    if tracer:
        tracer.uninstall()
        exact = tracer.collect()
    if cov:
        cov.uninstall()
    traced_peak = 0
    if o.memory and tracemalloc.is_tracing():
        traced_peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    gc.callbacks.remove(gcw)
    sys.setswitchinterval(old_switch)
    sys.argv, sys.path[:] = old_argv, old_path

    return {
        "stacks": sampler.stacks, "covered": covered, "exact": exact,
        "mem_lines": sampler.mem_lines, "traced_peak": traced_peak,
        "timeline": sampler.timeline, "gc": gcw.summary(), "samples": sampler.samples,
        "meta": {
            "started": started, "run_s": t1 - t0, "shutdown_s": t2 - t1, "wall_s": t2 - t0,
            "proc_cpu_s": cpu1 - cpu0, "peak_rss": probe.peak_rss, "status": status, "detail": detail,
            "cpu_split": sampler.cpu_mode, "sampler_cpu_s": sampler.own_cpu, "stall_s": sampler.stall_s,
            "sampler_errors": sampler.errors, "phase_mark": t1 - t0,
        },
    }


# ════════════════════════════════════════════════════════════════════════════
#  Анализ: от сырых измерений к вердиктам
# ════════════════════════════════════════════════════════════════════════════
def _new_rec():
    return {"cpu": 0.0, "wait": 0.0, "n": 0, "incl": 0.0, "ph": {"startup": 0.0, "run": 0.0, "shutdown": 0.0},
            "hits": 0, "ex_self": 0.0, "ex_incl": 0.0, "ex_max": 0.0, "ex_hist": None, "ex_calls": 0,
            "cost_cpu": 0.0, "cost_wait": 0.0}


def _load_baseline(path):
    try:
        with open(path, encoding="utf-8") as f:
            rep = json.load(f)
    except (OSError, ValueError):
        return None
    base = {}
    for fl in rep.get("files", []):
        seen = defaultdict(int)
        for ln in fl.get("lines", []):
            if "cost_ms" not in ln:
                continue
            t = ln["text"].strip()
            seen[t] += 1
            base[(fl["name"], t, seen[t])] = ln["cost_ms"]
    return base


_LINUX = sys.platform.startswith("linux")
MIN_SAMPLES_RED = 8        # меньше — красный вердикт по сэмплам не выставляем


def analyze(raw, o, flt):
    y_thr, r_thr, min_ms = o.yellow / 100.0, o.red / 100.0, o.min_ms
    exact = raw["exact"]
    cpp = raw["meta"].get("lang") == "cpp"
    auto = bool(exact and exact.get("auto"))
    hits_only = bool(exact and exact.get("hits_only"))     # C++: счётчики из gcov, времени на вызов нет
    use_exact_cost = bool(exact) and not auto and not hits_only   # в --auto и C++ стоимость берём из сэмплера
    mode = "cpp" if cpp else ("auto" if auto else ("exact" if exact else "sample"))
    mem_label = "кучи (malloc)" if cpp else "Python-памяти"
    alloc_lines = raw.get("alloc_lines", {})
    alloc_total = sum(alloc_lines.values())
    ex_trunc = exact["trunc_lines"] if exact else set()
    ex_trunc_funcs = exact["trunc_funcs"] if exact else set()
    statics: dict = {}

    def S(fn):
        if fn not in statics:
            statics[fn] = static_analyze(fn)
        return statics[fn]

    data = defaultdict(lambda: defaultdict(_new_rec))
    block_incl = defaultdict(float)
    phase_total = {"startup": 0.0, "run": 0.0, "shutdown": 0.0}

    # 1. сэмплы → строки и блоки
    for (phase, stack), (cpu, wait, n) in raw["stacks"].items():
        t = cpu + wait
        fn0, ln0 = stack[0]
        r = data[fn0][ln0]
        r["cpu"] += cpu
        r["wait"] += wait
        r["n"] += n
        r["ph"][phase] += t
        seen = set(stack)
        bset = defaultdict(set)
        for fn, ln in seen:
            data[fn][ln]["incl"] += t
            st = S(fn)
            if st:
                for bid in st.line_blocks.get(ln, ()):
                    bset[fn].add(bid)
        for fn, ids in bset.items():
            for bid in ids:
                block_incl[(fn, bid)] += t
        phase_total[phase] += t

    # 2. точные данные
    ex_funcs = {}
    ovh_line = ovh_call = 0.0
    if exact:
        ovh_line, ovh_call = exact["ovh_line"], exact["ovh_call"]
        for (fn, ln), (hits, selft, incl, mx, hist, ncalls) in exact["lines"].items():
            d = data[fn][ln]
            d.update(hits=hits, ex_self=selft, ex_incl=incl, ex_max=mx, ex_hist=hist, ex_calls=ncalls)
        ex_funcs = exact["funcs"]

    # 3. стоимость строки
    total_cost = 0.0
    for fn, dd in data.items():
        for ln, d in dd.items():
            if use_exact_cost and d["hits"]:
                adj = max(0.0, d["ex_self"] - d["hits"] * ovh_line - d["ex_calls"] * ovh_call)
                sampled = d["cpu"] + d["wait"]
                wf = d["wait"] / sampled if sampled > 0 else 0.0
                d["cost_wait"] = adj * wf
                d["cost_cpu"] = adj - adj * wf
            elif not use_exact_cost:
                d["cost_cpu"], d["cost_wait"] = d["cpu"], d["wait"]
            total_cost += d["cost_cpu"] + d["cost_wait"]

    files = set(data) | {fn for fn, _ in raw["covered"]} | {fn for fn, _ in raw["mem_lines"]}
    if exact:
        files |= {fn for fn, _ in exact["lines"]}
    files = sorted(f for f in files if flt(f) and S(f))

    baseline = _load_baseline(o.baseline) if o.baseline else None
    traced_peak = raw["traced_peak"]
    out_files, hotspots = [], []
    verdict_total = {"ok": 0, "warn": 0, "bad": 0, "unrun": 0}
    mem_by_line = raw["mem_lines"]

    for fn in files:
        st = S(fn)
        dd = data.get(fn, {})
        name = os.path.relpath(fn, flt.root.rstrip(os.sep)) if fn.startswith(flt.root.rstrip(os.sep)) else os.path.basename(fn)
        text_seen = defaultdict(int)
        lines_out = []
        file_cost = 0.0
        for idx, text in enumerate(st.lines, start=1):
            norm = text.strip()
            text_seen[norm] += 1
            executable = idx in st.exec_lines
            d = dd.get(idx)
            executed = bool(((fn, idx) in raw["covered"]) or (d and (d["hits"] or d["n"])) or
                            (exact and (fn, idx) in exact["lines"]))
            smells = st.smells.get(idx, [])
            if not executable and not executed:
                lines_out.append({"n": idx, "text": text, "v": "skip"})
                continue
            if not executed:
                item = {"n": idx, "text": text, "v": "unrun"}
                if smells:
                    item["hints"] = [f"в непройденном коде: {s.msg}" for s in smells if s.sev != "info"]
                lines_out.append(item)
                verdict_total["unrun"] += 1
                continue

            d = d or _new_rec()
            cpu_s, wait_s = d["cost_cpu"], d["cost_wait"]
            cost = cpu_s + wait_s
            share = cost / total_cost if total_cost > 0 else 0.0
            file_cost += cost
            reasons, hints, advice = [], [], []

            # R1: горячая точка CPU
            if cpu_s * 1e3 >= min_ms and total_cost > 0:
                cs = cpu_s / total_cost
                if cs >= r_thr:
                    reasons.append((3, f"Горячая точка CPU: {cs*100:.1f}% общего времени ({fmt_t(cpu_s)})"))
                elif cs >= y_thr:
                    reasons.append((2, f"Заметная нагрузка CPU: {cs*100:.1f}% общего времени ({fmt_t(cpu_s)})"))
            # R3: ожидание / блокировка. Ожидание завершения других потоков/задач (join/wait/result)
            # — следствие их работы, а не дефект самой строки: не выше «жёлтого»; смотрите их строки.
            sync_wait = any(tok in norm for tok in (".join(", ".wait(", ".result(") + (
                ("pthread_join(", "pthread_cond_wait(", "sem_wait(", ".get()", "wait_for(", "wait_until(") if cpp else ()))
            if wait_s * 1e3 >= min_ms and total_cost > 0:
                ws = wait_s / total_cost
                if sync_wait and ws >= y_thr:
                    reasons.append((2, f"Ожидание других потоков/задач: {ws*100:.1f}% общего времени ({fmt_t(wait_s)}) — "
                                       f"нагрузка в потоках-исполнителях, ищите её в их строках"))
                elif ws >= r_thr:
                    reasons.append((3, f"Доминирующее ожидание: {ws*100:.1f}% общего времени ({fmt_t(wait_s)} в блокировке/I/O/sleep)"))
                elif ws >= y_thr:
                    reasons.append((2, f"Ожидание: {ws*100:.1f}% общего времени ({fmt_t(wait_s)} в блокировке/I/O/sleep)"))
            # R0: статистическая достоверность. Стоимость из сэмплов имеет шум ≈ 1/√n: красным строку делают
            # только если за ней стоит достаточно сэмплов; иначе — не выше жёлтого и с пометкой.
            if not use_exact_cost and 0 < d["n"] < MIN_SAMPLES_RED and any(
                    r[0] == 3 and r[1].startswith("Горячая точка CPU") for r in reasons):
                noise = 100.0 / math.sqrt(d["n"])
                reasons = [((2, r[1] + f" (всего {d['n']} сэмплов, погрешность ≈±{noise:.0f}% — для красного мало; "
                                       f"повторите на большей нагрузке или с --runs)") if (r[0] == 3 and r[1].startswith("Горячая точка CPU")) else r)
                           for r in reasons]
            # R2: статические «запахи» — только если строка реально стоит времени
            significant = cost * 1e3 >= max(min_ms * 0.5, 1.0)
            for s in smells:
                if s.sev == "info":
                    continue
                if significant:
                    sev = 3 if (s.sev == "bad" and share >= y_thr / 2) else 2
                    reasons.append((sev, f"{s.msg} — и строка действительно дорогая ({share*100:.1f}% времени)"))
                else:
                    hints.append(f"Паттерн «{s.msg}» есть, но на этом прогоне стоит < {max(min_ms*0.5,1.0):.0f} мс; "
                                 f"на больших данных может стать узким местом")
                advice.append(s.fix)
            # R4: хвост задержек (точный режим). Сравниваем p99 с медианой по гистограмме, а не
            # смотрим на единичный максимум: одиночный выброс (пауза GC, снимок памяти, вытеснение
            # потока ОС) — это шум, а не свойство строки. Хвост виден, когда ≥ 1% вызовов медленные.
            hits = d["hits"]
            avg_incl = d["ex_incl"] / hits if hits else 0.0
            p95 = hist_quantile(d["ex_hist"], 0.95, d["ex_max"]) if d["ex_hist"] else 0.0
            p50 = p99 = 0.0
            if d["ex_hist"] and hits >= 20:
                p50 = max(hist_quantile(d["ex_hist"], 0.50, d["ex_max"]), 1e-6)
                p99 = hist_quantile(d["ex_hist"], 0.99, d["ex_max"])
                ratio = p99 / p50
                if p99 >= 0.005 and ratio >= 8:
                    msg = (f"Хвост задержек: p99 {fmt_t(p99)} при медиане {fmt_t(p50)} (×{ratio:.0f}), "
                           f"максимум {fmt_t(d['ex_max'])}")
                    reasons.append((3 if (p99 >= 0.05 and ratio >= 20) else 2, msg))
            # R9: «неразрешимо дешёвая, но очень частая» строка. Точный режим не различает стоимость
            # ниже собственного шума (~оверхед события); без этого самая горячая строка цикла
            # из дешёвых операций получила бы стоимость 0 и зелёный цвет — это было бы ложью.
            if use_exact_cost and hits >= 100_000 and d["ex_self"] / hits < 2.0 * max(ovh_line, 1e-7) \
                    and not any(r[0] >= 2 for r in reasons):
                reasons.append((2, f"Очень частая строка: {hits:,} выполнений".replace(",", " ") +
                                f"; стоимость одного ниже разрешения точного режима (≈{ovh_line*1e6:.1f} мкс) — "
                                f"суммарную CPU-нагрузку смотрите в режиме сэмплирования"))
                advice.append("Горячий цикл из очень дешёвых операций: векторизация (NumPy), встроенные функции "
                              "(sum/map/any), вынос инвариантов из цикла, меньше итераций.")
            # R7: память
            mem = mem_by_line.get((fn, idx), 0)
            if mem >= 4 << 20 and traced_peak:
                ms_ = mem / traced_peak
                if ms_ >= 0.25:
                    reasons.append((3, f"Удерживает {fmt_b(mem)} памяти — {ms_*100:.0f}% пика {mem_label}"))
                elif ms_ >= 0.08:
                    reasons.append((2, f"Удерживает {fmt_b(mem)} памяти — {ms_*100:.0f}% пика {mem_label}"))
            # R10 (C++): интенсивные аллокации — «оборот» памяти, а не удержание
            if cpp and alloc_total:
                al = alloc_lines.get((fn, idx), 0)
                if al >= 16 << 20 and al / alloc_total >= 0.3:
                    reasons.append((2, f"Интенсивные аллокации: ≈{fmt_b(al)} за прогон ({al/alloc_total*100:.0f}% всех) — "
                                       f"аллокатор и копирование на этой строке"))
                    advice.append("Уменьшите оборот памяти: reserve(), переиспользование буферов, пул/arena, "
                                  "std::string_view / std::span вместо копий, std::move.")
            # R8: регрессия относительно baseline
            delta = None
            if baseline is not None:
                old = baseline.get((name, norm, text_seen[norm]))
                if old is not None:
                    now_ms = cost * 1e3
                    delta = now_ms - old
                    if old > 0 and now_ms >= old * 3 and delta >= min_ms:
                        reasons.append((3, f"Регрессия: {fmt_t(old/1e3)} → {fmt_t(cost)} (×{now_ms/old:.1f})"))
                    elif old > 0 and now_ms >= old * 1.5 and delta >= min_ms:
                        reasons.append((2, f"Замедление: {fmt_t(old/1e3)} → {fmt_t(cost)} (×{now_ms/old:.1f})"))
                    elif old > 0 and now_ms <= old * 0.67 and -delta >= min_ms:
                        hints.append(f"Ускорение: {fmt_t(old/1e3)} → {fmt_t(cost)}")

            # общие советы
            hot_cpu = any(r[0] >= 2 and r[1].startswith(("Горяч", "Заметная нагрузка")) for r in reasons)
            hot_wait = any(r[0] >= 2 and ("ожидани" in r[1].lower()) for r in reasons)
            if hot_wait:
                advice.append("Основное время — ожидание (I/O, sleep, блокировка): выполняйте параллельно (потоки/асинхронно), "
                              "батчьте запросы, кэшируйте результат, уберите лишние паузы; для мьютексов — уменьшите "
                              "критическую секцию или шардируйте блокировку." if cpp else
                              "Основное время — ожидание (I/O, sleep, блокировка): выполняйте параллельно (потоки/asyncio), "
                              "батчьте запросы, кэшируйте результат, уберите лишние паузы.")
            if hot_cpu:
                depth = st.loop_at.get(idx, 0)
                if cpp:
                    if depth >= 2:
                        advice.append(f"Горячая строка во вложенном цикле (глубина {depth}): снижайте сложность алгоритма, "
                                      "улучшайте кэш-локальность (порядок обхода, плоские массивы, блочная обработка), "
                                      "проверьте векторизацию (-O3, -march=native, restrict).")
                    else:
                        advice.append("Горячая строка: вынесите инварианты из цикла, уберите лишние копии и аллокации, "
                                      "проверьте структуры данных, -O3/-march=native и векторизацию (-fopt-info-vec).")
                elif depth >= 2:
                    advice.append(f"Горячая строка во вложенном цикле (глубина {depth}): снижайте сложность алгоритма — "
                                  "структуры данных, предвычисление, векторизация (NumPy).")
                else:
                    advice.append("Горячая строка: вынесите инварианты из цикла, кэшируйте повторяющиеся вычисления "
                                  "(functools.lru_cache), проверьте структуры данных.")
            if any("памяти" in r[1] for r in reasons):
                advice.append("Освобождайте ненужные данные раньше, обрабатывайте потоком, reserve() вместо роста, компактные "
                              "структуры (меньше полей/выравнивания), arena/pool-аллокаторы." if cpp else
                              "Освобождайте ссылки на ненужные данные, обрабатывайте потоком/генераторами, "
                              "используйте компактные типы (array, numpy, __slots__).")
            if any("задержк" in r[1] for r in reasons):
                advice.append("Редкие медленные вызовы: проверьте сеть/диск/блокировки/GC, добавьте таймауты и кэш, "
                              "следите за p99, а не только за средним.")

            sev = max([r[0] for r in reasons], default=1)
            verdict = {1: "ok", 2: "warn", 3: "bad"}[sev]
            verdict_total[verdict] += 1
            reasons.sort(key=lambda r: -r[0])
            item = {
                "n": idx, "text": text, "v": verdict,
                "cost_ms": cost * 1e3, "cpu_ms": cpu_s * 1e3, "wait_ms": wait_s * 1e3, "share": share,
                "incl": d["incl"] / sum(phase_total.values()) if sum(phase_total.values()) else 0.0,
                "samples": d["n"], "ph": {k: v * 1e3 for k, v in d["ph"].items()},
                "hits": hits, "avg_us": (cost / hits * 1e6 if (hits_only and hits) else avg_incl * 1e6),
                "p95_us": p95 * 1e6, "max_us": d["ex_max"] * 1e6,
                "mem": mem, "loop": st.loop_at.get(idx, 0), "delta_ms": delta, "trunc": (fn, idx) in ex_trunc,
                "reasons": [[a, b] for a, b in reasons], "hints": hints,
                "advice": list(dict.fromkeys(advice)),
                "smells": [{"code": s.code, "sev": s.sev, "msg": s.msg, "fix": s.fix} for s in smells],
            }
            lines_out.append(item)
            if cost > 0:
                hotspots.append({"file": name, "n": idx, "text": norm, "v": verdict, "cost_ms": cost * 1e3,
                                 "share": share, "cpu_ms": cpu_s * 1e3, "wait_ms": wait_s * 1e3, "hits": hits,
                                 "reason": reasons[0][1] if reasons else "", "gain2x": share / 2})

        # блоки
        by_n = {l["n"]: l for l in lines_out}
        blocks_out = []
        for b in st.blocks:
            cpu_b = wait_b = 0.0
            counts = {"ok": 0, "warn": 0, "bad": 0, "unrun": 0}
            worst = 0
            for ln in range(b.start, b.end + 1):
                l = by_n.get(ln)
                if not l or l["v"] == "skip":
                    continue
                counts[l["v"]] += 1
                if l["v"] in SEV:
                    worst = max(worst, SEV[l["v"]])
                    cpu_b += l["cpu_ms"]
                    wait_b += l["wait_ms"]
            executed_lines = counts["ok"] + counts["warn"] + counts["bad"]
            v = {0: "unrun", 1: "ok", 2: "warn", 3: "bad"}[worst] if executed_lines else "unrun"
            tot = cpu_b + wait_b
            blk = {"id": b.id, "kind": b.kind, "name": b.name, "start": b.start, "end": b.end, "depth": b.depth,
                   "self_ms": tot, "cpu_ms": cpu_b, "wait_ms": wait_b,
                   "self_pct": 100 * (tot / 1e3) / total_cost if total_cost else 0.0,
                   "incl_pct": 100 * block_incl.get((fn, b.id), 0.0) / sum(phase_total.values())
                   if sum(phase_total.values()) else 0.0,
                   "eff": (cpu_b / tot) if tot > 0 else None, "counts": counts, "v": v}
            blocks_out.append(blk)
        # статистика функций (точный режим)
        for blk in blocks_out:
            if blk["kind"] != "def":
                continue
            for (ffn, qn, first), (calls, incl, mx, hist) in ex_funcs.items():
                if ffn == fn and first == blk["start"]:
                    if hist is None:      # C++: только число вызовов
                        blk.update(calls=calls, trunc=False, p95_us=None, max_us=None,
                                   avg_us=(blk["self_ms"] * 1e3 / calls) if calls else None)   # оценка: своё время / вызовы
                        break
                    blk.update(calls=calls, trunc=(ffn, qn, first) in ex_trunc_funcs, avg_us=(incl / calls * 1e6) if calls else 0.0,
                               p95_us=hist_quantile(hist, 0.95, mx) * 1e6, max_us=mx * 1e6)
                    break

        file_counts = {"ok": 0, "warn": 0, "bad": 0, "unrun": 0}
        for l in lines_out:
            if l["v"] in file_counts:
                file_counts[l["v"]] += 1
        out_files.append({"path": fn, "name": name, "cost_ms": file_cost * 1e3,
                          "cost_pct": 100 * file_cost / total_cost if total_cost else 0.0,
                          "counts": file_counts, "lines": lines_out, "blocks": blocks_out})

    out_files.sort(key=lambda f: -f["cost_ms"])
    hotspots.sort(key=lambda h: (-SEV[h["v"]], -h["cost_ms"]))
    hotspots = hotspots[:20]

    # функции для отдельной таблицы
    functions = []
    for fi, fl in enumerate(out_files):
        for b in fl["blocks"]:
            if b["kind"] == "def" and b["v"] != "unrun":
                functions.append({"file": fl["name"], "fi": fi, "name": b["name"], "line": b["start"], "v": b["v"],
                                  "self_pct": b["self_pct"], "incl_pct": b["incl_pct"], "eff": b["eff"],
                                  "calls": b.get("calls"), "trunc": b.get("trunc", False), "avg_us": b.get("avg_us"),
                                  "p95_us": b.get("p95_us"), "max_us": b.get("max_us")})
    functions.sort(key=lambda f: -f["self_pct"])

    # временной ряд: кумулятивный ввод-вывод → скорость
    tl = raw["timeline"]
    io_r, io_w = [0.0], [0.0]
    for i in range(1, len(tl["t"])):
        dt = max(tl["t"][i] - tl["t"][i - 1], 1e-6)
        io_r.append(max(0.0, (tl["io_r"][i] - tl["io_r"][i - 1]) / dt))
        io_w.append(max(0.0, (tl["io_w"][i] - tl["io_w"][i - 1]) / dt))
    timeline = {"t": tl["t"], "cpu": tl["cpu"], "rss": tl["rss"], "io_r": io_r, "io_w": io_w,
                "threads": tl["threads"], "py_mem": tl["py_mem"]}

    meta = raw["meta"]
    est_ovh = 0.0
    if exact:
        est_ovh = sum(r[0] for r in exact["lines"].values()) * ovh_line + \
                  sum(r[5] for r in exact["lines"].values()) * ovh_call
    cpu_sum = sum(l.get("cpu_ms", 0) for f in out_files for l in f["lines"]) / 1e3
    wait_sum = sum(l.get("wait_ms", 0) for f in out_files for l in f["lines"]) / 1e3
    return {
        "meta": {
            "script": o.script_abs, "root": flt.root.rstrip(os.sep), "python": platform.python_version(),
            "lang": "cpp" if cpp else "python", "compiler": raw["meta"].get("compiler", ""),
            "target_os": raw["meta"].get("target_os", "linux" if cpp else ""),
            "platform": platform.platform(), "mode": mode, "memory": bool(o.memory),
            "auto_budget": (exact or {}).get("budget", 0), "interval_ms": o.interval, "thresholds": {"yellow": o.yellow, "red": o.red, "min_ms": o.min_ms},
            "baseline": bool(baseline), "version": VERSION, **meta,
            "overhead": {"ovh_line_us": ovh_line * 1e6, "ovh_call_us": ovh_call * 1e6, "estimated_s": est_ovh},
        },
        "totals": {"cost_s": total_cost, "cpu_s": cpu_sum, "wait_s": wait_sum, "phase_s": phase_total,
                   "verdicts": verdict_total, "gc": raw["gc"], "samples": raw["samples"],
                   "traced_peak": traced_peak},
        "timeline": timeline, "files": out_files, "hotspots": hotspots, "functions": functions,
    }


# ════════════════════════════════════════════════════════════════════════════
#  Вывод в терминал
# ════════════════════════════════════════════════════════════════════════════
def print_summary(rep, html_path, json_path):
    tty = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    col = {"ok": "\033[32m", "warn": "\033[33m", "bad": "\033[31m", "unrun": "\033[90m"} if tty else {}
    reset = "\033[0m" if tty else ""
    mark = {"ok": "ЗЕЛЁНЫЙ ", "warn": "ЖЁЛТЫЙ  ", "bad": "КРАСНЫЙ "}
    m, t = rep["meta"], rep["totals"]
    print("\n" + "═" * 78)
    lang = m.get("compiler") or "C/C++" if m.get("lang") == "cpp" else f"Python {m['python']}"
    print(f" XRAY  {os.path.basename(m['script'])}   режим: {m['mode']}"
          f"{' + память' if m['memory'] else ''}   {lang}")
    print("═" * 78)
    ph = t["phase_s"]
    print(f" Время: {fmt_t(m['wall_s'])}  (работа {fmt_t(m['run_s'])}, завершение {fmt_t(m['shutdown_s'])})   "
          f"CPU процесса: {fmt_t(m['proc_cpu_s'])}")
    print(f" Нагрузка по сэмплам: {'до main' if m.get('lang') == 'cpp' else 'импорт'} {fmt_t(ph['startup'])} · "
          f"работа {fmt_t(ph['run'])} · завершение {fmt_t(ph['shutdown'])}")
    tot = t["cpu_s"] + t["wait_s"]
    if tot > 0:
        tail = (f"куча (пик по malloc-сэмплам) {fmt_b(t['traced_peak'])}" if t["traced_peak"] else "") if m.get("lang") == "cpp" else \
            f"GC: {t['gc']['count']} сборок, макс. пауза {fmt_t(t['gc']['max_s'])}"
        print(f" В коде проекта: CPU {t['cpu_s']/tot*100:.0f}% · ожидание {t['wait_s']/tot*100:.0f}%   "
              f"пик RSS {fmt_b(m['peak_rss'])}   {tail}")
    v = t["verdicts"]
    print(f" Строки: {col.get('ok','')}зелёных {v['ok']}{reset} · {col.get('warn','')}жёлтых {v['warn']}{reset} · "
          f"{col.get('bad','')}красных {v['bad']}{reset} · {col.get('unrun','')}не выполнялось {v['unrun']}{reset}")
    if m["mode"] == "cpp":
        print(f" C/C++{' (Windows)' if m.get('target_os') == 'windows' else ''}: CPU-сэмплирование {m['interval_ms']:g} мс (вес = реальное CPU-время); "
              f"{'счётчики и покрытие — gcov' if m.get('coverage') else 'покрытие НЕ собрано (счётчиков выполнений нет)'}")
        if m.get("wait_by_kind"):
            print(" Ожидание по видам: " + ", ".join(f"{k} {fmt_t(v)}" for k, v in sorted(m["wait_by_kind"].items(), key=lambda kv: -kv[1])))
    if m["mode"] == "auto":
        print(f" Адаптивный режим: точные счётчики/задержки собраны на первых {m.get('auto_budget', 0)} событиях каждой функции "
              f"(далее — полная скорость); у усечённых строк число выполнений — нижняя оценка («≥»)")
    if m["mode"] == "exact":
        o = m["overhead"]
        print(f" Точный режим: накладные ≈ {o['ovh_line_us']:.2f} мкс/строку, {o['ovh_call_us']:.2f} мкс/вызов "
              f"(вычтены; оценка замедления ≈ {fmt_t(o['estimated_s'])})")
    if m.get("stall_s", 0) > 0.05 * max(m["wall_s"], 1e-9) and m.get("stall_s", 0) > 0.05:
        print(f" ! Машина перегружена: потоки программы были готовы работать, но ждали CPU {fmt_t(m['stall_s'])} "
              f"({m['stall_s'] / m['wall_s'] * 100:.0f}% времени). Это время засчитано как CPU; абсолютные числа завышены.")
    if m["cpu_split"] != "thread":
        print(" ! На этой ОС нет часов CPU по потокам: разделение CPU/ожидание приблизительное.")
    print("─" * 78)
    print(" Топ проблемных мест:")
    for h in rep["hotspots"][:10]:
        if h["v"] == "ok" and h["cost_ms"] < 1:
            continue
        c = col.get(h["v"], "")
        print(f"  {c}{mark[h['v']]}{reset} {h['file']}:{h['n']:<4} {h['share']*100:5.1f}%  "
              f"cpu {fmt_t(h['cpu_ms']/1e3):>9}  ждёт {fmt_t(h['wait_ms']/1e3):>9}   {h['text'][:46]}")
        if h["reason"]:
            print(f"           ↳ {h['reason']}")
    print("─" * 78)
    print(f" Отчёт: {html_path}\n Данные: {json_path}\n")


# ════════════════════════════════════════════════════════════════════════════
#  CLI
# ════════════════════════════════════════════════════════════════════════════
def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(
        prog="xray", description="«Рентген» кода Python и C/C++: зелёный / жёлтый / красный по строкам и блокам.",
        epilog="Примеры: python xray.py --exact --memory app.py --flag   |   python xray.py --memory app.cpp --src util.cpp")
    ap.add_argument("script", help="запускаемый .py-файл или исходник C/C++ (.cpp/.cc/.c …)")
    ap.add_argument("args", nargs=argparse.REMAINDER, help="аргументы программы")
    ap.add_argument("-o", "--out", default="xray_report", help="база имени результата (по умолчанию xray_report)")
    ap.add_argument("--exact", action="store_true", help="точный режим: вызовы, задержки (p95/max), статистика функций")
    ap.add_argument("--auto", action="store_true",
                    help="адаптивный режим: точная трассировка с бюджетом событий на функцию (--auto-budget), "
                         "дальше код идёт на полной скорости; стоимость строк — из сэмплера")
    ap.add_argument("--auto-budget", type=int, default=20000,
                    help="--auto: сколько событий строк трассировать на каждую функцию (по умолчанию 20000)")
    ap.add_argument("--memory", action="store_true", help="память по строкам (tracemalloc, замедляет программу)")
    ap.add_argument("--interval", type=float, default=None,
                    help="период сэмплера, мс (по умолчанию: Python 2, C/C++ Linux 1, C/C++ Windows 5)")
    ap.add_argument("--mem-frames", type=int, default=1,
                    help="глубина стека tracemalloc (по умолчанию 1: ×3–4 к времени на аллокационно-тяжёлом коде; "
                         "8 даёт точнее атрибуцию из библиотек, но ×10 и больше)")
    ap.add_argument("--mem-every", type=float, default=0.5, help="период снимков памяти, с (по умолчанию 0.5)")
    ap.add_argument("--root", help="корень проекта (по умолчанию — папка скрипта)")
    ap.add_argument("--baseline", help="JSON прошлого прогона для поиска регрессий")
    ap.add_argument("--yellow", type=float, default=2.0, help="порог жёлтого, %% общего времени (2)")
    ap.add_argument("--red", type=float, default=10.0, help="порог красного, %% общего времени (10)")
    ap.add_argument("--min-ms", type=float, default=5.0, help="меньше этого (мс) строка не бывает проблемной (5)")
    cg = ap.add_argument_group("C/C++ (Linux: GCC/Clang; Windows: MinGW g++ или MSVC cl)")
    cg.add_argument("--src", action="append", metavar="FILE", help="дополнительный исходник (можно несколько раз, допустимы маски)")
    cg.add_argument("--cxxflags", default="", help='флаги компилятора, например "-O3 -std=c++20 -Iinclude" (по умолчанию -O2 -g)')
    cg.add_argument("--cov-flags", default="", help="доп. флаги сборки для прохода покрытия (по умолчанию он собирается с -O0)")
    cg.add_argument("--no-coverage", action="store_true", help="пропустить проход покрытия (быстрее, но нет серых строк и счётчиков выполнений)")
    cg.add_argument("--binary", help="готовый исполняемый файл (собран с -g, динамически): без сборки и без покрытия")
    cg.add_argument("--stdin", help="файл, подаваемый на stdin программы (в обоих проходах)")
    cg.add_argument("--alloc-sample", type=int, default=131072, help="--memory для C++: брать стек на каждые N байт аллокаций (131072; меньше — точнее для мелких утечек, но дороже)")
    cg.add_argument("--keep-build", action="store_true", help="не удалять временную папку со сборкой")
    o = ap.parse_args(argv)

    if o.args and o.args[0] == "--":     # «xray … app -- аргументы»
        o.args = o.args[1:]
    script = os.path.abspath(o.script)
    cpp_mode = xray_cpp.is_cpp_source(script) or bool(o.binary)
    if o.interval is None:
        o.interval = 1.0 if cpp_mode else 2.0
    if not cpp_mode and sys.version_info < (3, 12):
        sys.exit("xray требует Python 3.12+ (sys.monitoring).")
    if not os.path.isfile(script) and not (cpp_mode and os.path.isdir(script)):
        sys.exit(f"Файл не найден: {o.script}")
    o.script_abs = script

    if cpp_mode:
        try:
            sources = xray_cpp.resolve_sources(o) if os.path.isfile(script) else []
            root = os.path.realpath(o.root) if o.root else (
                xray_cpp.default_root(sources) if sources else os.path.realpath(script if os.path.isdir(script) else os.path.dirname(script)))
            flt = TargetFilter(root, exclude=[__file__, os.path.join(HERE, "xray_report.py")])
            print(f"[xray] C/C++: {', '.join(os.path.basename(x) for x in sources) or o.binary}, корень проекта {root}"
                  f"{' + память (malloc)' if o.memory else ''}", flush=True)
            raw = xray_cpp.profile_cpp(o, flt, sources)
        except xray_cpp.BuildError as e:
            print(f"[xray] ошибка: {e}", file=sys.stderr)
            return 2
        print("[xray] анализирую …", flush=True)
        rep = analyze(raw, o, flt)
        html_path, json_path = o.out + ".html", o.out + ".json"
        with open(json_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(rep, ensure_ascii=False, separators=(",", ":")))
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(render_html(rep))
        print_summary(rep, os.path.abspath(html_path), os.path.abspath(json_path))
        return 0 if rep["meta"]["status"] in ("ok", "sysexit") else 1

    root = os.path.abspath(o.root) if o.root else os.path.dirname(script)
    flt = TargetFilter(root, exclude=[__file__, os.path.join(HERE, "xray_report.py")])

    print(f"[xray] запуск {os.path.basename(script)} в режиме "
          f"{'точном' if o.exact else ('адаптивном' if o.auto else 'сэмплирования')}{' + память' if o.memory else ''} …", flush=True)
    raw = profile_run(script, o.args, flt, o)
    print("[xray] программа завершена, анализирую …", flush=True)
    rep = analyze(raw, o, flt)

    html_path, json_path = o.out + ".html", o.out + ".json"
    with open(json_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(rep, ensure_ascii=False, separators=(",", ":")))
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(render_html(rep))
    print_summary(rep, os.path.abspath(html_path), os.path.abspath(json_path))
    return 0 if rep["meta"]["status"] in ("ok", "sysexit") else 1


if __name__ == "__main__":
    sys.exit(main())
