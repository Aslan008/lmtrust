# -*- coding: utf-8 -*-
"""
xray для C/C++ под Windows (x64).

Отличия от Linux-версии (см. xray_cpp.py), остальное — тот же отчёт:
  • профайлер — внешний процесс xray_win_sampler.exe (без внедрения в вашу программу): приостанавливает потоки,
    снимает стеки (StackWalk64), по счётчику тактов потока отличает «считает» от «ждёт», вид ожидания определяет
    по верхней функции стека (Sleep / WaitFor* / SRW / ReadFile …). Точность ожидания — до периода сэмплирования;
  • символы: PDB (MSVC, через dbghelp внутри сэмплера) или DWARF (MinGW/clang-gnu, через addr2line);
  • покрытие и счётчики выполнений: gcov — только для MinGW (g++). У MSVC счётчиков нет, «исполняемыми» считаются
    строки, которые увидели сэмплы;
  • фазы «до main / после main» и профиль памяти (--memory) на Windows пока не поддерживаются.

Сборка: g++ (MinGW-w64/MSYS2) или cl (MSVC, запускайте из «Developer Command Prompt»). Компилятор берётся из CXX/CC
или ищется в PATH. Для проверки на Linux: XRAY_WIN_RUNNER=wine64 и CXX=x86_64-w64-mingw32-g++ (кросс-сборка + Wine).
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict

import xray_cpp as X
from xray_cpp import BuildError

HERE = os.path.dirname(os.path.abspath(__file__))
IS_WIN = sys.platform == "win32"
RUNNER = os.environ.get("XRAY_WIN_RUNNER", "")        # тест на Linux: путь к wine64

WAIT_KIND_WIN = {1: "sleep", 2: "блокировка/синхронизация", 6: "ввод-вывод"}
CRASH = {0xC0000005: "ACCESS_VIOLATION", 0xC00000FD: "STACK_OVERFLOW", 0xC0000094: "INT_DIVIDE_BY_ZERO",
         0xC000001D: "ILLEGAL_INSTRUCTION", 0xC0000409: "STACK_BUFFER_OVERRUN / abort()", 0xC0000374: "HEAP_CORRUPTION",
         0xC0000096: "PRIVILEGED_INSTRUCTION", 0x80000003: "BREAKPOINT", 0xC000013A: "CTRL_C"}


def is_windows_target():
    return IS_WIN or bool(RUNNER)


# ── пути ──────────────────────────────────────────────────────────────────
def to_win(p):
    if IS_WIN:
        return p
    return "Z:" + p.replace("/", "\\")


def from_win(p):
    if IS_WIN or not p:
        return p
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    if not m:
        return p.replace("\\", "/")
    rest = m.group(2).replace("\\", "/")
    if m.group(1).upper() == "Z":
        return "/" + rest
    prefix = os.environ.get("WINEPREFIX", os.path.expanduser("~/.wine"))
    return os.path.join(prefix, "drive_" + m.group(1).lower(), rest)


# ── компилятор ──────────────────────────────────────────────────────────────
def _is_msvc(cxx):
    return re.sub(r"\.exe$", "", os.path.basename(cxx).lower()) == "cl"


def _find_compiler(sources):
    is_c = all(X.ext_of(s) == ".c" for s in sources) if sources else False
    env = os.environ.get("CC" if is_c else "CXX")
    if env:
        return env
    for cand in (("gcc", "cl", "clang") if is_c else ("g++", "cl", "clang++")):
        if shutil.which(cand):
            return cand
    raise BuildError("не найден компилятор: установите MinGW-w64/MSYS2 (g++) или запустите из «Developer Command Prompt» "
                     "Visual Studio (cl), либо задайте переменную CXX")


def _gcov_for(cxx):
    if os.environ.get("GCOV"):
        return os.environ["GCOV"]
    name = re.sub(r"\.exe$", "", os.path.basename(cxx))
    m = re.match(r"^(.*?)-?(?:g\+\+|gcc|c\+\+|cc)(-[\w.]+)?$", name)
    prefix, suffix = (m.group(1), m.group(2) or "") if m else ("", "")
    base = (prefix + "-" if prefix else "") + "gcov"
    for cand in (base + suffix, base, "gcov"):
        w = shutil.which(cand)
        if w:
            return w
    return None


def _compiler_version(cxx):
    try:
        if _is_msvc(cxx):
            p = subprocess.run([cxx], capture_output=True, text=True)
            return ((p.stderr or p.stdout).splitlines() or [cxx])[0].strip()
        p = subprocess.run([cxx, "--version"], capture_output=True, text=True)
        return (p.stdout.splitlines() or [cxx])[0].strip()
    except OSError:
        return cxx


def _build_sampler(workdir, cxx):
    sampler = os.path.join(workdir, "xray_win_sampler.exe")
    src = os.path.join(HERE, "xray_win_sampler.c")
    if _is_msvc(cxx):
        X._sh(["cl", "/nologo", "/O2", src, f"/Fe:{sampler}", f"/Fo:{workdir}\\", "/link", "dbghelp.lib", "psapi.lib", "winmm.lib"],
              what="сборка сэмплера (cl)", cwd=workdir)
    else:
        cc = os.environ.get("CC") or re.sub(r"g\+\+|c\+\+", "gcc", cxx)
        if not shutil.which(cc):
            cc = cxx
        X._sh([cc, "-O2", "-Wall", "-o", sampler, src, "-ldbghelp", "-lpsapi", "-lwinmm"], what="сборка сэмплера")
    return sampler


def _build(o, sources, workdir, cxx):
    """Возвращает (app.exe, cov_exe|None, gcov|None)."""
    user = shlex.split(o.cxxflags or "")
    msvc = _is_msvc(cxx)
    exe = os.path.join(workdir, "app_prof.exe")
    cov = gcov = None
    if msvc:
        X._sh(["cl", "/nologo", "/O2", "/Zi", "/EHsc", *user, *sources, f"/Fe:{exe}", f"/Fd:{workdir}\\app_prof.pdb",
               f"/Fo:{workdir}\\", "/link", "/DEBUG", "/INCREMENTAL:NO"], what="сборка программы (cl)", cwd=workdir)
        if not o.no_coverage:
            print("[xray] ! MSVC: счётчики выполнений (gcov) недоступны — «исполняемыми» считаются строки, пойманные сэмплером. "
                  "Для счётчиков соберите программу MinGW-g++.", flush=True)
    else:
        X._sh([cxx, "-g", "-O2", *user, *sources, "-o", exe, "-static", "-pthread"], what="сборка программы")
        if not o.no_coverage:
            gcov = _gcov_for(cxx)
            if not gcov:
                print("[xray] ! не найден gcov — покрытие пропущено.", flush=True)
            else:
                cdir = os.path.join(workdir, "cov")
                os.makedirs(cdir, exist_ok=True)
                base = [x for x in user if not x.startswith("-O")]
                cov = os.path.join(cdir, "app_cov.exe")
                X._sh([cxx, "-g", *base, "--coverage", "-O0", "-fprofile-update=prefer-atomic", *shlex.split(o.cov_flags or ""),
                       *sources, "-o", cov, "-static", "-pthread"], what="сборка программы с покрытием", cwd=cdir)
    return exe, cov, gcov


# ── запуск ──────────────────────────────────────────────────────────────────
def _run_sampler(sampler, exe, args, out, interval_us, stdin_path, runner_cmd):
    cmdline = subprocess.list2cmdline([to_win(exe), *args])
    cmd = [*runner_cmd, sampler, to_win(out), str(int(interval_us)), cmdline]
    stdin = open(stdin_path, "rb") if stdin_path else None
    try:
        t0 = time.perf_counter()
        env = dict(os.environ)
        if RUNNER:
            env.setdefault("WINEDEBUG", "-all")
        p = subprocess.run(cmd, stdin=stdin, env=env)
        return p.returncode, time.perf_counter() - t0
    finally:
        if stdin:
            stdin.close()


def _pe_image_base(path):
    try:
        with open(path, "rb") as f:
            d = f.read(4096)
        e = int.from_bytes(d[0x3C:0x40], "little")
        opt = e + 24
        if d[opt:opt + 2] == b"\x0b\x02":
            return int.from_bytes(d[opt + 24:opt + 32], "little")
        return int.from_bytes(d[opt + 28:opt + 32], "little")
    except (OSError, ValueError):
        return None


def _parse(path):
    d = {"H": None, "S": [], "T": [], "M": [], "Y": {}}
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return None
    with f:
        for line in f:
            tag = line[:1]
            if tag == "H":
                p = line.split()
                d["H"] = {"t0": int(p[1]), "t1": int(p[2]), "interval_us": int(p[3]), "n": int(p[4]), "exit": int(p[5]),
                          "wall": float(p[6]) / 1000.0, "cpu": float(p[7]) / 1000.0, "peak_ws": int(p[8]),
                          "dropped": int(p[9]) if len(p) > 9 else 0}
            elif tag == "S":
                p = line.split()
                depth = int(p[5])
                d["S"].append((int(p[1]), int(p[2]), int(p[3]), int(p[4]), [int(x, 16) for x in p[6:6 + depth]]))
            elif tag == "T":
                p = line.split()
                d["T"].append((float(p[1]) / 1000.0, float(p[2]) / 1000.0, int(p[3]), int(p[4]), int(p[5]), int(p[6])))
            elif tag == "M":
                p = line.rstrip("\n").split("\t")
                if len(p) >= 4:
                    d["M"].append((int(p[1], 16), int(p[2]), p[3]))
            elif tag == "Y":
                p = line.rstrip("\n").split("\t")
                if len(p) >= 5:
                    d["Y"][int(p[1], 16)] = (p[4], p[3], int(p[2]))
    return d if d["H"] else None


def profile_cpp_win(o, flt, sources):
    workdir = tempfile.mkdtemp(prefix="xray_win_")
    try:
        return _profile(o, flt, sources, workdir)
    finally:
        if getattr(o, "keep_build", False):
            print(f"[xray] артефакты сборки оставлены: {workdir}", flush=True)
        else:
            shutil.rmtree(workdir, ignore_errors=True)


def _profile(o, flt, sources, workdir):
    import bisect
    root = flt.root.rstrip(os.sep)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    runner_cmd = shlex.split(RUNNER) if RUNNER else []
    cov_exe = gcov = None
    if o.binary:
        exe = os.path.abspath(o.binary)
        if not os.path.isfile(exe):
            raise BuildError(f"исполняемый файл не найден: {o.binary}")
        cxx = os.environ.get("CXX") or _find_compiler([])
        print("[xray] сборка сэмплера …", flush=True)
        sampler = _build_sampler(workdir, cxx)
    else:
        cxx = _find_compiler(sources)
        print(f"[xray] сборка сэмплера и программы ({os.path.basename(cxx)}) …", flush=True)
        sampler = _build_sampler(workdir, cxx)
        exe, cov_exe, gcov = _build(o, sources, workdir, cxx)
    if o.memory:
        print("[xray] ! профиль памяти по строкам на Windows пока не поддерживается — показан только пик рабочего набора.",
              flush=True)

    dump = os.path.join(workdir, "xray_win.out")
    interval_us = int(max(o.interval, 5.0) * 1000)       # приостановка потоков дорогая: не чаще 5 мс
    print(f"[xray] проход 1: профиль (внешний сэмплер, период {interval_us / 1000:g} мс) …", flush=True)
    rc, _ = _run_sampler(sampler, exe, o.args, dump, interval_us, o.stdin, runner_cmd)
    if rc != 0:
        raise BuildError(f"сэмплер завершился с кодом {rc} (программа не запустилась или нет доступа к процессу)")
    d = _parse(dump)
    if d is None:
        raise BuildError("сэмплер не оставил данных")
    H = d["H"]
    code = H["exit"]
    status, detail = "ok", ""
    if code in CRASH or (code & 0xF0000000) == 0xC0000000:
        status, detail = "exception", CRASH.get(code, f"0x{code:08X}")
    elif code != 0:
        status, detail = "sysexit", str(code if code < 0x80000000 else code - (1 << 32))

    # ── символы: PDB (Y-строки сэмплера) → иначе DWARF через addr2line ──
    mods = sorted(d["M"])
    bases = [m[0] for m in mods]

    def module_of(pc):
        i = bisect.bisect_right(bases, pc) - 1
        return mods[i] if i >= 0 and pc < mods[i][0] + mods[i][1] else None

    chains = {}                                   # q → [(func, file, line), …] от внутреннего кадра к внешнему
    for q, (fn, fpath, ln) in d["Y"].items():
        if fpath and ln > 0:
            chains[q] = [(fn, fpath, ln)]
    need = defaultdict(set)                       # путь модуля → {(q, VMA)}
    syscache = {}
    for _t, _w, _k, _tid, pcs in d["S"]:
        for i, pc in enumerate(pcs):
            q = pc - (0 if i == 0 else 1)
            if q in chains:
                continue
            m = module_of(q)
            if not m:
                continue
            if m[2] not in syscache:
                low = m[2].lower().replace("/", "\\")
                mp = from_win(m[2])
                syscache[m[2]] = None if ("\\windows\\" in low or not os.path.isfile(mp)) else mp
            mp = syscache[m[2]]
            if mp:
                ib = _pe_image_base(mp)
                if ib is not None:
                    need[mp].add((q, q - m[0] + ib))
    for mp, items in need.items():
        try:
            res = X.symbolize(mp, {vma for _, vma in items}, tool=os.environ.get("ADDR2LINE"))
        except BuildError:
            res = {}
        for q, vma in items:
            if res.get(vma):
                chains[q] = res[vma]
    pathcache = {}

    def project_frames(pcs):
        out = []
        for i, pc in enumerate(pcs):
            for _fn, fpath, ln in chains.get(pc - (0 if i == 0 else 1), ()):
                key = pathcache.get(fpath)
                if key is None:
                    key = pathcache[fpath] = X._norm(from_win(fpath), root) or ""
                if key and flt(key):
                    out.append((key, ln))
        return tuple(out)

    stacks = defaultdict(lambda: [0.0, 0.0, 0])
    wait_by_kind = defaultdict(float)
    for _t, w_ns, kind, _tid, pcs in d["S"]:
        fr = project_frames(pcs)
        if not fr:
            continue
        ent = stacks[("run", fr)]
        if kind == 0:
            ent[0] += w_ns / 1e9
        else:
            ent[1] += w_ns / 1e9
            wait_by_kind[kind] += w_ns / 1e9
        ent[2] += 1

    # ── временной ряд (загрузка CPU по окну ≥ 60 мс) ──
    tl = {"t": [], "cpu": [], "rss": [], "io_r": [], "io_w": [], "threads": [], "py_mem": []}
    hist = []
    for t, cpu_s, rss, rb, wb, th in d["T"]:
        hist.append((t, cpu_s))
        ref = hist[0]
        for h_ in hist:
            if t - h_[0] >= 0.06:
                ref = h_
            else:
                break
        while len(hist) > 2 and t - hist[1][0] >= 0.06:
            hist.pop(0)
        pct = max(0.0, (cpu_s - ref[1]) / max(t - ref[0], 1e-6) * 100) if t > ref[0] else 0.0
        tl["t"].append(t); tl["cpu"].append(pct); tl["rss"].append(rss); tl["io_r"].append(rb)
        tl["io_w"].append(wb); tl["threads"].append(th); tl["py_mem"].append(0)

    # ── покрытие (gcov, только MinGW) ──
    covered, hits_lines, funcs_out, exec_by_file, cov_ok = set(), {}, {}, {}, False
    if cov_exe and gcov:
        print("[xray] проход 2: покрытие и счётчики выполнений (gcov, вывод программы скрыт) …", flush=True)
        env = dict(os.environ)
        if RUNNER:
            env.setdefault("WINEDEBUG", "-all")
        stdin = open(o.stdin, "rb") if o.stdin else None
        try:
            subprocess.run([*runner_cmd, cov_exe, *o.args], stdin=stdin, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, env=env, cwd=os.path.dirname(cov_exe))
        finally:
            if stdin:
                stdin.close()
        docs = X.run_gcov(os.path.dirname(cov_exe), gcov)
        if docs:
            cov_ok = True
            covered, hits_lines, funcs_out, exec_by_file = X.coverage_from_docs(docs, root, flt, pathmap=from_win)
        else:
            print("[xray] ! gcov не вернул данных (программа упала до завершения?). Покрытие недоступно.", flush=True)
    covered = X.finalize_coverage(stacks, covered, exec_by_file, cov_ok)
    exact = {"lines": hits_lines, "funcs": funcs_out, "ovh_line": 0.0, "ovh_call": 0.0, "trunc_lines": set(),
             "trunc_funcs": set(), "auto": False, "budget": 0, "hits_only": True} if cov_ok else None

    wall = H["wall"]
    return {
        "stacks": dict(stacks), "covered": covered, "exact": exact, "mem_lines": {}, "alloc_lines": {},
        "traced_peak": 0, "timeline": tl, "gc": {"count": 0, "total_s": 0.0, "max_s": 0.0}, "samples": len(d["S"]),
        "meta": {
            "started": started, "run_s": wall, "shutdown_s": 0.0, "wall_s": wall, "proc_cpu_s": H["cpu"],
            "peak_rss": max([H["peak_ws"]] + tl["rss"]), "status": status, "detail": detail, "cpu_split": "thread", "sampler_cpu_s": 0.0,
            "sampler_errors": 0, "phase_mark": wall, "lang": "cpp", "target_os": "windows",
            "compiler": _compiler_version(cxx), "coverage": cov_ok, "startup_s": 0.0,
            "wait_by_kind": {WAIT_KIND_WIN.get(k, str(k)): v for k, v in wait_by_kind.items()},
            "dropped": H.get("dropped", 0), "interval_ms": H["interval_us"] / 1000.0,
        },
    }
