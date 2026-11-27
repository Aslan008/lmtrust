# -*- coding: utf-8 -*-
"""Генерация интерактивного HTML-отчёта xray (один самодостаточный файл, без внешних ресурсов)."""
from __future__ import annotations

import html
import io
import json
import keyword
import re
import tokenize
from collections import defaultdict


# ── форматирование ──────────────────────────────────────────────────────────
def fmt_t(s):
    """Секунды → «1.24 с» / «12.3 мс» / «85 мкс»."""
    if s >= 1:
        return f"{s:.2f} с"
    if s >= 1e-3:
        return f"{s * 1e3:.1f} мс"
    return f"{s * 1e6:.0f} мкс"


def fmt_b(n):
    n = float(n)
    for unit in ("Б", "КиБ", "МиБ", "ГиБ"):
        if n < 1024 or unit == "ГиБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024


esc = html.escape
VNAME = {"ok": "зелёный", "warn": "жёлтый", "bad": "красный", "unrun": "не выполнялось", "skip": ""}


# ── подсветка синтаксиса ────────────────────────────────────────────────────
_CPP_KW = frozenset("""alignas alignof and and_eq asm auto bitand bitor bool break case catch char char8_t char16_t char32_t
class compl concept const consteval constexpr constinit const_cast continue co_await co_return co_yield decltype default
delete do double dynamic_cast else enum explicit export extern false final float for friend goto if inline int long
mutable namespace new noexcept not not_eq nullptr operator or or_eq override private protected public register
reinterpret_cast requires return short signed sizeof static static_assert static_cast struct switch template this
thread_local throw true try typedef typeid typename union unsigned using virtual void volatile wchar_t while xor xor_eq
size_t ssize_t int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t uint64_t uintptr_t""".split())
_CPP_TOKEN = re.compile(r'''
 (?P<c>//[^\n]*|/\*.*?\*/)
 |(?P<p>^[ \t]*\#[^\n]*)
 |(?P<s>R"[^(\s]*\(.*?\)[^"\s]*"|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')
 |(?P<n>\b(?:0[xX][0-9a-fA-F']+|\d[\d']*\.?\d*(?:[eE][+-]?\d+)?)[uUlLfF]*\b)
 |(?P<w>[A-Za-z_]\w*)
''', re.X | re.S | re.M)


def _render_marks(texts, marks):
    out = []
    for text, ms in zip(texts, marks):
        ms.sort()
        parts, pos = [], 0
        for a, b, cls in ms:
            if a < pos:
                continue
            parts.append(esc(text[pos:a]))
            parts.append(f'<span class="t{cls}">{esc(text[a:b])}</span>')
            pos = b
        parts.append(esc(text[pos:]))
        out.append("".join(parts) or " ")
    return out


def highlight_cpp(texts):
    """Подсветка C/C++: комментарии (в т.ч. многострочные), строки, числа, ключевые слова, директивы."""
    marks = [[] for _ in texts]
    src = "\n".join(texts)
    starts, pos = [], 0
    for t in texts:
        starts.append(pos)
        pos += len(t) + 1
    import bisect
    prev = None
    for m in _CPP_TOKEN.finditer(src):
        kind, tok = m.lastgroup, m.group()
        cls = None
        if kind == "c":
            cls = "c"
        elif kind == "p":
            cls = "f"
        elif kind == "s":
            cls = "s"
        elif kind == "n":
            cls = "n"
        elif kind == "w":
            if tok in _CPP_KW:
                cls = "k"
            elif prev in ("class", "struct", "namespace", "enum", "union"):
                cls = "f"
        prev = tok if kind == "w" else prev if kind in ("c", "p") else None
        if not cls:
            continue
        a, b = m.start(), m.end()
        l0 = bisect.bisect_right(starts, a) - 1
        l1 = bisect.bisect_right(starts, max(a, b - 1)) - 1
        for li in range(l0, l1 + 1):
            ls = starts[li]
            ca = max(a, ls) - ls
            cb = min(b, ls + len(texts[li])) - ls
            if cb > ca:
                marks[li].append((ca, cb, cls))
    return _render_marks(texts, marks)


def highlight(texts, lang="python"):
    """Простая подсветка Python на модуле tokenize → список HTML-строк."""
    if lang == "cpp":
        return highlight_cpp(texts)
    marks = [[] for _ in texts]
    src = "\n".join(texts) + "\n"
    try:
        prev = None
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            tt, s, (sr, sc), (er, ec), _ = tok
            name = tokenize.tok_name.get(tt, "")
            cls = None
            if tt == tokenize.COMMENT:
                cls = "c"
            elif tt == tokenize.STRING or name.startswith("FSTRING"):
                cls = "s"
            elif tt == tokenize.NUMBER:
                cls = "n"
            elif tt == tokenize.NAME:
                if keyword.iskeyword(s):
                    cls = "k"
                elif prev in ("def", "class"):
                    cls = "f"
            prev = s if tt == tokenize.NAME else None
            if cls:
                for r in range(sr, er + 1):
                    if r - 1 >= len(texts):
                        break
                    a = sc if r == sr else 0
                    b = ec if r == er else len(texts[r - 1])
                    if b > a:
                        marks[r - 1].append((a, b, cls))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return _render_marks(texts, marks)


# ── мини-графики (SVG) ──────────────────────────────────────────────────────
def chart(title, t, series, fmt, mark_x=None, note=""):
    """series: [(подпись, значения, цвет)]. Возвращает SVG-строку."""
    W, H, PL, PR, PT, PB = 380, 120, 8, 8, 24, 18
    if len(t) < 2:
        return f'<div class="chart"><div class="ct">{esc(title)}</div><div class="mut">нет данных (программа слишком короткая)</div></div>'
    tmax = t[-1] or 1e-9
    ymax = max((max(v) for _, v, _ in series if v), default=0) or 1.0
    ymax *= 1.1
    x = lambda ti: PL + (W - PL - PR) * ti / tmax
    y = lambda v: PT + (H - PT - PB) * (1 - v / ymax)
    svg = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{esc(title)}">']
    for frac in (0, .5, 1):
        yy = PT + (H - PT - PB) * (1 - frac)
        svg.append(f'<line x1="{PL}" x2="{W-PR}" y1="{yy:.1f}" y2="{yy:.1f}" class="grid"/>')
    for label, vals, color in series:
        pts = " ".join(f"{x(ti):.1f},{y(v):.1f}" for ti, v in zip(t, vals))
        area = f"{PL},{y(0):.1f} {pts} {x(t[-1]):.1f},{y(0):.1f}"
        svg.append(f'<polygon points="{area}" fill="{color}" opacity=".16"/>')
        svg.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.6" stroke-linejoin="round"/>')
    if mark_x is not None and 0 < mark_x < tmax:
        mx = x(mark_x)
        svg.append(f'<line x1="{mx:.1f}" x2="{mx:.1f}" y1="{PT}" y2="{H-PB}" class="mark"/>'
                   f'<text x="{mx+3:.1f}" y="{PT+9}" class="lbl">завершение</text>')
    svg.append(f'<text x="{PL}" y="{H-4}" class="lbl">0 с</text>'
               f'<text x="{W-PR}" y="{H-4}" class="lbl" text-anchor="end">{tmax:.1f} с</text>')
    svg.append(f'<text x="{W-PR}" y="{PT-8}" class="lbl" text-anchor="end">макс {esc(fmt(ymax/1.1))}</text>')
    svg.append("</svg>")
    legend = "".join(f'<span class="lg"><i style="background:{c}"></i>{esc(l)}</span>' for l, _, c in series if len(series) > 1)
    return (f'<div class="chart"><div class="ct">{esc(title)} {legend}</div>{"".join(svg)}'
            f'{f"<div class=mut>{esc(note)}</div>" if note else ""}</div>')


# ── основной рендер ─────────────────────────────────────────────────────────
def render_html(rep):
    m, t, files = rep["meta"], rep["totals"], rep["files"]
    tl = rep["timeline"]
    cpp = m.get("lang") == "cpp"
    lang = "cpp" if cpp else "python"

    gmax = max([l.get("cost_ms", 0.0) for f in files for l in f["lines"]] + [1e-9])
    file_idx = {f["name"]: i for i, f in enumerate(files)}

    # --- код ---
    file_html, jfiles = [], []
    for fi, fl in enumerate(files):
        texts = [l["text"].expandtabs(4) for l in fl["lines"]]
        hl = highlight(texts, lang)
        starts = defaultdict(list)
        for b in fl["blocks"]:
            starts[b["start"]].append(b)
        rows = []
        jl = {}
        for l, code in zip(fl["lines"], hl):
            v, n = l["v"], l["n"]
            heat = meta = ""
            if v in ("ok", "warn", "bad"):
                cw = min(100.0, l["cpu_ms"] / gmax * 100)
                ww = min(100.0 - cw, l["wait_ms"] / gmax * 100)
                if cw + ww > 0:
                    heat = f'<span class="heat"><i class="c" style="width:{cw:.1f}%"></i><i class="w" style="width:{ww:.1f}%"></i></span>'
                if l["cost_ms"] > 0 and l["share"] >= 0.0005:
                    meta += f'<span class="sh">{l["share"]*100:.1f}%</span>'
                if l["hits"]:
                    meta += f'<span class="hits" title="{"нижняя оценка: трассировка этой функции остановлена по бюджету" if l.get("trunc") else "число выполнений"}">{"≥" if l.get("trunc") else ""}×{l["hits"]:,}</span>'.replace(",", " ")
                jl[str(n)] = {k: val for k, val in l.items() if k not in ("text", "n")}
            elif v == "unrun":
                jl[str(n)] = {k: val for k, val in l.items() if k not in ("text", "n")}
            chips = "".join(
                f'<span class="chip v-{b["v"]}" data-f="{fi}" data-b="{b["id"]}" '
                f'title="{esc(b["kind"])} «{esc(b["name"])}» · строки {b["start"]}–{b["end"]} · '
                f'свой вклад {b["self_pct"]:.1f}% · {VNAME[b["v"]]}">'
                f'{esc(b["kind"])} {b["self_pct"]:.1f}%</span>' for b in starts.get(n, []) if b["v"] != "unrun" and b["kind"] in ("def", "for", "while"))
            rows.append(f'<div class="ln v-{v}" data-f="{fi}" data-n="{n}">'
                        f'<span class="num">{n}</span>{heat or "<span class=heat></span>"}'
                        f'<span class="code">{code}</span><span class="meta">{chips}{meta}</span></div>')
        file_html.append(f'<div class="file" id="file{fi}" {"" if fi == 0 else "hidden"}>{"".join(rows)}</div>')
        jfiles.append({"name": fl["name"], "lines": jl, "blocks": fl["blocks"]})

    tabs = "".join(
        f'<button class="tab{" on" if i == 0 else ""}" data-file="{i}">{esc(f["name"])}'
        f'<span class="tcnt"><i class="v-bad">{f["counts"]["bad"]}</i><i class="v-warn">{f["counts"]["warn"]}</i>'
        f'<i class="v-ok">{f["counts"]["ok"]}</i></span></button>' for i, f in enumerate(files))

    # --- горячие точки ---
    hs = []
    for h in rep["hotspots"]:
        fi = file_idx.get(h["file"], 0)
        hs.append(f'<tr class="row" data-jump="{fi}:{h["n"]}"><td><i class="dot v-{h["v"]}"></i></td>'
                  f'<td class="loc">{esc(h["file"])}:{h["n"]}</td><td class="r">{h["share"]*100:.1f}%</td>'
                  f'<td class="r">{esc(fmt_t(h["cpu_ms"]/1e3))}</td><td class="r">{esc(fmt_t(h["wait_ms"]/1e3))}</td></tr>'
                  f'<tr class="sub" data-jump="{fi}:{h["n"]}"><td></td><td colspan="4"><code>{esc(h["text"][:80])}</code>'
                  f'{f"<div class=why>{esc(h["reason"])}</div>" if h["reason"] else ""}'
                  f'<div class="gain">если ускорить в 2× → −{h["gain2x"]*100:.1f}% общего времени</div></td></tr>')
    hot_html = (f'<table class="tbl"><thead><tr><th></th><th>Строка</th><th class="r">Доля</th><th class="r">CPU</th>'
                f'<th class="r">Ждёт</th></tr></thead><tbody>{"".join(hs)}</tbody></table>') if hs else \
        '<p class="mut">Измеримой нагрузки не найдено — программа слишком короткая или всё выполнилось мгновенно.</p>'

    # --- блоки ---
    allb = []
    for fi, fl in enumerate(files):
        for b in fl["blocks"]:
            if b["v"] != "unrun":
                allb.append((fi, fl["name"], b))
    allb.sort(key=lambda x: (-{"bad": 3, "warn": 2, "ok": 1}[x[2]["v"]], -x[2]["self_pct"]))
    br = []
    for fi, fname, b in allb[:60]:
        c = b["counts"]
        eff = f'{b["eff"]*100:.0f}%' if b["eff"] is not None else "—"
        br.append(f'<tr class="row" data-block="{fi}:{b["id"]}"><td><i class="dot v-{b["v"]}"></i></td>'
                  f'<td><b>{esc(b["kind"])}</b> {esc(b["name"][:38])}<div class="mut">{esc(fname)}:{b["start"]}–{b["end"]}</div></td>'
                  f'<td class="r">{b["self_pct"]:.1f}%</td><td class="r">{b["incl_pct"]:.1f}%</td><td class="r">{eff}</td>'
                  f'<td class="r"><span class="v-bad">{c["bad"]}</span>/<span class="v-warn">{c["warn"]}</span>/<span class="v-ok">{c["ok"]}</span></td></tr>')
    blocks_html = ('<table class="tbl"><thead><tr><th></th><th>Блок</th><th class="r" title="Время в строках блока (без вызовов других функций проекта)">Свои</th>'
                   '<th class="r" title="Доля сэмплов, где блок есть в стеке (включая вызванные функции)">Вкл.</th>'
                   '<th class="r" title="Доля времени, когда блок реально считал, а не ждал">CPU-эфф.</th>'
                   '<th class="r" title="красных / жёлтых / зелёных строк">К/Ж/З</th></tr></thead>'
                   f'<tbody>{"".join(br)}</tbody></table>')

    # --- функции ---
    exact = m["mode"] in ("exact", "auto", "cpp")
    fr = []
    for f in rep["functions"][:40]:
        calls = (("≥" if f.get("trunc") else "") + f"{f['calls']:,}".replace(",", " ")) if f.get("calls") is not None else "—"
        avg = fmt_t(f["avg_us"] / 1e6) if f.get("avg_us") is not None else "—"
        p95 = fmt_t(f["p95_us"] / 1e6) if f.get("p95_us") is not None else "—"
        mx = fmt_t(f["max_us"] / 1e6) if f.get("max_us") is not None else "—"
        fr.append(f'<tr class="row" data-jump="{f["fi"]}:{f["line"]}"><td><i class="dot v-{f["v"]}"></i></td>'
                  f'<td>{esc(f["name"])}<div class="mut">{esc(f["file"])}:{f["line"]}</div></td>'
                  f'<td class="r">{f["self_pct"]:.1f}%</td><td class="r">{calls}</td><td class="r">{avg}</td>'
                  f'<td class="r">{p95}</td><td class="r">{mx}</td></tr>')
    if cpp:
        fr = []
        for f in rep["functions"][:40]:
            c = f.get("calls")
            exact_calls = f"{c:,}".replace(",", "\u202f") if c is not None else ""
            calls = "—" if c is None else (f"{c / 1e6:.1f} млн" if c >= 1e6 else exact_calls)
            if f.get("avg_us") is None:
                per = "—"
            elif f["avg_us"] < 0.001:
                per = "&lt;1 нс"
            elif f["avg_us"] < 1:
                per = f"{f['avg_us'] * 1000:.0f} нс"
            else:
                per = fmt_t(f["avg_us"] / 1e6)
            fr.append(f'<tr class="row" data-jump="{f["fi"]}:{f["line"]}"><td><i class="dot v-{f["v"]}"></i></td>'
                      f'<td>{esc(f["name"])}<div class="mut">{esc(f["file"])}:{f["line"]}</div></td>'
                      f'<td class="r">{f["self_pct"]:.1f}%</td><td class="r">{f["incl_pct"]:.1f}%</td>'
                      f'<td class="r" title="{exact_calls}">{calls}</td><td class="r">{per}</td></tr>')
        funcs_html = ('' if m.get("coverage") else '<p class="mut">Число вызовов недоступно: покрытие не собиралось '
                      '(запуск с <code>--no-coverage</code> или <code>--binary</code>).</p>') + \
            ('<table class="tbl"><thead><tr><th></th><th>Функция</th><th class="r" title="Время в строках функции (без вызываемых функций проекта)">Свои</th>'
             '<th class="r" title="Доля сэмплов, где функция есть в стеке (вместе с вызванным)">Вкл.</th>'
             '<th class="r" title="Точное число вызовов (gcov)">Вызовов</th>'
             '<th class="r" title="Оценка: собственное время / число вызовов">≈ своё/вызов</th></tr></thead>'
             f'<tbody>{"".join(fr)}</tbody></table>')
    else:
        funcs_html = ('' if exact else '<p class="mut">Число вызовов и задержки на вызов появятся в точном режиме (<code>--exact</code>).</p>') + \
            ('<table class="tbl"><thead><tr><th></th><th>Функция</th><th class="r">Свои</th><th class="r">Вызовов</th>'
             '<th class="r" title="Среднее время вызова вместе с вложенными вызовами">Ср.</th><th class="r">≈p95</th><th class="r">Макс.</th></tr></thead>'
             f'<tbody>{"".join(fr)}</tbody></table>')

    # --- карточки ---
    ph = t["phase_s"]
    ph_sum = sum(ph.values()) or 1e-9
    cw = t["cpu_s"] + t["wait_s"]
    cpu_p = 100 * t["cpu_s"] / cw if cw else 0
    v = t["verdicts"]
    vtot = (v["ok"] + v["warn"] + v["bad"]) or 1
    gc = t["gc"]
    ovh = m["overhead"]

    gc_card = (f'<div class="card"><div class="k">Паузы сборщика мусора</div><div class="big">{gc["count"]} <span class="mut">сборок</span></div>'
               f'<div class="mut">всего {esc(fmt_t(gc["total_s"]))} · макс. пауза {esc(fmt_t(gc["max_s"]))}</div></div>')
    wbk = sorted((m.get("wait_by_kind") or {}).items(), key=lambda kv: -kv[1])
    wait_card = ('<div class="card"><div class="k">Ожидание по видам</div>'
                 f'<div class="big">{esc(fmt_t(sum(v for _, v in wbk)))}</div>'
                 + "".join(f'<div class="mut">{esc(k)}: {esc(fmt_t(v))}</div>' for k, v in wbk[:4])
                 + ('' if wbk else '<div class="mut">блокирующих вызовов не зафиксировано</div>') + '</div>')

    # --- карточки ---
    cards = f'''
<div class="card"><div class="k">Время работы</div><div class="big">{esc(fmt_t(m["wall_s"]))}</div>
  <div class="mut">работа {esc(fmt_t(m["run_s"]))} · завершение {esc(fmt_t(m["shutdown_s"]))}</div>
  <div class="mut">CPU процесса: {esc(fmt_t(m["proc_cpu_s"]))}</div></div>
<div class="card"><div class="k">CPU и ожидание (код проекта)</div><div class="big">{cpu_p:.0f}% <span class="mut">CPU</span></div>
  <div class="bar"><i style="width:{cpu_p:.1f}%;background:#58a6ff"></i><i style="width:{(100 - cpu_p) if cw else 0:.1f}%;background:#a371f7"></i></div>
  <div class="mut">считал {esc(fmt_t(t["cpu_s"]))} · ждал {esc(fmt_t(t["wait_s"]))}</div></div>
<div class="card"><div class="k">Память</div><div class="big">{esc(fmt_b(m["peak_rss"]))}</div>
  <div class="mut">пик RSS процесса</div>
  <div class="mut">{(("пик кучи (malloc, по сэмплам): " if cpp else "пик Python-объектов: ") + esc(fmt_b(t["traced_peak"]))) if t["traced_peak"] else "по строкам: запустите с --memory"}</div></div>
{wait_card if cpp else gc_card}
<div class="card"><div class="k">Вердикт по строкам</div>
  <div class="bar"><i style="width:{100*v["bad"]/vtot:.1f}%;background:var(--r)"></i><i style="width:{100*v["warn"]/vtot:.1f}%;background:var(--y)"></i><i style="width:{100*v["ok"]/vtot:.1f}%;background:var(--g)"></i></div>
  <div class="vc"><span class="v-bad">● красных {v["bad"]}</span><span class="v-warn">● жёлтых {v["warn"]}</span><span class="v-ok">● зелёных {v["ok"]}</span><span class="v-unrun">● не выполнялось {v["unrun"]}</span></div></div>
<div class="card"><div class="k">Как измерено</div>
  <div class="mut">режим: <b>{ {"exact": "точный + сэмплер", "cpp": ("CPU-сэмплер (внешний, Windows)" if m.get("target_os") == "windows" else "CPU-сэмплер (LD_PRELOAD)") + (" + gcov" if m.get("coverage") else ", без покрытия"), "auto": "адаптивный (бюджет " + str(m.get("auto_budget", 0)) + " событий/функцию)"}.get(m["mode"], "сэмплер") }</b>{" + память" if m["memory"] else ""} · период {m["interval_ms"]:g} мс</div>
  <div class="mut">сэмплов: {t["samples"]} · CPU сэмплера: {esc(fmt_t(m["sampler_cpu_s"]))}</div>
  {f'<div class="mut">накладные ≈ {ovh["ovh_line_us"]:.2f} мкс/строку — вычтены</div>' if m["mode"] == "exact" else ""}
  {'<div class="warnb">Нет часов CPU по потокам на этой ОС: разделение CPU/ожидание приблизительное.</div>' if m["cpu_split"] != "thread" else ""}</div>'''

    life = "".join(
        f'<div class="seg" style="flex:{max(ph[k]/ph_sum, 0.0001):.4f}" title="{label}: {esc(fmt_t(ph[k]))}"><b>{label}</b> {esc(fmt_t(ph[k]))} · {100*ph[k]/ph_sum:.0f}%</div>'
        for k, label in (("startup", "до main" if cpp else "импорт"), ("run", "работа"), ("shutdown", "завершение")))

    mark = m.get("phase_mark")
    charts = (
        chart("Нагрузка CPU процесса, %", tl["t"], [("CPU", tl["cpu"], "#58a6ff")], lambda x: f"{x:.0f}%", mark,
              "100% = одно полное ядро") +
        chart("Память RSS", tl["t"], [("RSS", tl["rss"], "#3fb950")] +
              ([("Python-объекты", tl["py_mem"], "#e3b341")] if (t["traced_peak"] and not cpp) else []), fmt_b, mark) +
        chart("Ввод-вывод процесса", tl["t"], [("чтение/с", tl["io_r"], "#58a6ff"), ("запись/с", tl["io_w"], "#f0883e")],
              lambda x: fmt_b(x) + "/с", mark))

    jdata = {"files": jfiles, "lang": lang}
    blob = json.dumps(jdata, ensure_ascii=False).replace("</", "<\\/")
    title = f'xray · {esc(m["script"].split("/")[-1].split(chr(92))[-1])}'
    status_note = ""
    if m["status"] == "exception":
        status_note = (f'<div class="warnb">Программа завершилась аварийно: {esc(m["detail"])}</div>' if cpp else
                       f'<div class="warnb">Программа завершилась с исключением: {esc(m["detail"])}</div>')
    elif cpp and m["status"] == "sysexit":
        status_note = f'<div class="warnb">Программа вернула ненулевой код: {esc(m["detail"])}</div>'
    base_note = '<span class="pill">сравнение с baseline включено</span>' if m.get("baseline") else ""

    return (PAGE.replace("%TITLE%", title)
            .replace("%META%", f'{esc(m["script"])} · {esc(m.get("compiler") or "C/C++") if cpp else "Python " + esc(m["python"])} · {esc(m["started"])} {base_note}')
            .replace("%METH%", (CPP_METH_WIN if m.get("target_os") == "windows" else CPP_METH) if cpp else PY_METH)
            .replace("%STATUS%", status_note).replace("%CARDS%", cards).replace("%LIFE%", life)
            .replace("%CHARTS%", charts).replace("%TABS%", tabs).replace("%FILES%", "".join(file_html))
            .replace("%HOT%", hot_html).replace("%BLOCKS%", blocks_html).replace("%FUNCS%", funcs_html)
            .replace("%DATA%", blob))


PY_METH = r'''
<li><b>Сэмплер</b> раз в несколько миллисекунд снимает стек каждого потока и по часам CPU потока различает «считает» и «ждёт». Это статистика: строки короче периода видны только в сумме. Если код долго держит GIL в одном вызове на C, сэмпл может сместиться на соседнюю строку — для точности включайте <code>--exact</code>.</li>
<li><b>Точный режим</b> считает каждое выполнение строки. Накладные расходы измеряются калибровкой и вычитаются, но на очень «лёгких» строках в горячих циклах остаётся погрешность; абсолютное время программы в этом режиме больше.</li>
<li><b>Цвет строки</b> задают пороги: доля общего времени (жёлтый/красный), абсолютный минимум в мс (мелочь никогда не бывает проблемой), ожидание, хвост задержек, память, регрессия к baseline. Статические «запахи» усиливают вердикт только там, где строка реально стоит времени.</li>
<li><b>Блок</b> красится по худшей строке внутри; «Свои» — время в строках блока без вызовов других функций проекта; «Вкл.» — доля сэмплов, где блок был в стеке.</li>
<li><b>Память по строкам</b> — сколько байт строка удерживала в момент снимка (tracemalloc). Короткоживущие временные объекты не видны.</li>
<li><b>Зелёный</b> означает «на этом прогоне и этих данных претензий нет». Другой объём данных может изменить картину.</li>
'''

CPP_METH = r'''
<li><b>CPU-сэмплирование</b> — отдельный поток-сэмплер просыпается через случайные интервалы (в среднем 1 мс), смотрит, какие потоки сейчас выполняются, и снимает их стеки сигналом; вес сэмпла — прошедшее время, а в конце вес каждого потока нормируется на его реальное CPU-время. Случайная фаза исключает «захват» периодической нагрузкой (так бывает при сэмплировании по тику ядра). Погрешность доли строки ≈ 1/√n по числу её сэмплов; на коротких прогонах (&lt; 1 с) мелкие строки шумят — строки с малым числом сэмплов не бывают красными. Счётчики выполнений (gcov) точны.</li>
<li><b>Ожидание</b> меряется точно (часы вокруг блокирующих вызовов: sleep, мьютексы, condvar, join, poll/select, read/write, fread/fwrite/fflush, сокеты) и приписывается строке вашего кода, откуда вызов сделан. Не видно ожидание через «голый» futex (std::future/std::async) и внутренний вывод printf/puts.</li>
<li><b>Оптимизированный код (-O2)</b>: компилятор переставляет и сливает инструкции, поэтому нагрузка «размазывается» между соседними строками цикла; у inline-функций стоимость приходит на строку-вызов в вашем коде (inline-кадры разворачиваются, кадры стандартной библиотеки не показываются). Для детальной картины смотрите блок (цикл/функцию), а не одну строку.</li>
<li><b>Счётчики и серые строки</b> — второй проход, сборка <code>-O0 --coverage</code> (вывод программы скрыт). Программа должна вести себя одинаково в обоих проходах.</li>
<li><b>Память (--memory)</b>: перехват malloc/calloc/realloc/free с сэмплированием по байтам; показан пик удерживаемой памяти по месту выделения (оценка). Память, выделенная не через malloc (mmap напрямую), не видна.</li>
<li><b>Цвет строки</b> задают пороги: доля общего времени (жёлтый/красный), абсолютный минимум в мс, ожидание, память, оборот аллокаций. Статические «запахи» (разбор текста, без компилятора) усиливают вердикт только там, где строка реально стоит времени.</li>
<li><b>Блок</b> красится по худшей строке внутри; «Свои» — время в строках блока без вызовов других функций проекта; «Вкл.» — доля сэмплов, где блок был в стеке.</li>
<li><b>Зелёный</b> означает «на этом прогоне и этих данных претензий нет». Другой объём данных может изменить картину.</li>
'''

CPP_METH_WIN = r'''
<li><b>Внешний сэмплер (Windows)</b> — отдельный процесс <code>xray_win_sampler.exe</code> периодически приостанавливает потоки вашей программы, снимает стек (StackWalk64) и по счётчику тактов потока решает, считает поток или ждёт. В вашу программу ничего не внедряется. Вес сэмпла — реально израсходованное потоком CPU-время между снимками. Каждая приостановка стоит десятки микросекунд, поэтому период не короче 5 мс, а прогон замедляется на единицы процентов; на коротких прогонах (&lt; 1 с) доли строк шумят.</li>
<li><b>Ожидание</b> определяется по верхней функции стека (Sleep, WaitForSingleObject/MultipleObjects, SRW-замки, критические секции, условные переменные, ReadFile/WriteFile…) и приписывается строке вашего кода, откуда вызов сделан. Точность — до периода сэмплирования; «ожидание в ядре через сторонний драйвер» может быть показано как CPU.</li>
<li><b>Символы</b>: PDB (MSVC, <code>/Zi</code>) или DWARF (MinGW <code>-g</code>). Inline-кадры разворачиваются только для DWARF; при оптимизации (/O2, -O2) нагрузка «размазывается» между соседними строками — смотрите на блок (цикл/функцию).</li>
<li><b>Счётчики и серые строки</b> — только для MinGW: второй проход, сборка <code>-O0 --coverage</code> + gcov (вывод программы скрыт). У MSVC счётчиков выполнений нет — «исполняемыми» считаются строки, которые увидел сэмплер, поэтому серых («не выполнялось») строк нет.</li>
<li><b>Не поддерживается на Windows</b>: фазы «до main / после main», профиль памяти по строкам (<code>--memory</code>) — показан только пик рабочего набора.</li>
<li><b>Цвет строки</b> задают пороги: доля общего времени (жёлтый/красный), абсолютный минимум в мс, ожидание. Статические «запахи» (разбор текста, без компилятора) усиливают вердикт только там, где строка реально стоит времени.</li>
<li><b>Блок</b> красится по худшей строке внутри; «Свои» — время в строках блока без вызовов других функций проекта; «Вкл.» — доля сэмплов, где блок был в стеке.</li>
<li><b>Зелёный</b> означает «на этом прогоне и этих данных претензий нет».</li>
'''

PAGE = r'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>%TITLE%</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--panel2:#1b222c;--line:#2a313c;--tx:#d6dde6;--mut:#8b96a3;
--g:#3fb950;--y:#e3b341;--r:#f85149;--gray:#6e7681;--acc:#58a6ff;
--gbg:rgba(63,185,80,.10);--ybg:rgba(227,179,65,.16);--rbg:rgba(248,81,73,.20)}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.5 -apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
code,.code,.num,.meta,.tbl code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace}
header{padding:20px 24px 8px}
h1{margin:0;font-size:22px;letter-spacing:.2px}h1 span{color:var(--mut);font-weight:400}
.sub0{color:var(--mut);font-size:12.5px;margin-top:4px;word-break:break-all}
.pill{background:#1f6feb33;color:var(--acc);border-radius:10px;padding:1px 8px;font-size:11.5px;margin-left:6px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(215px,1fr));gap:12px;padding:12px 24px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.k{color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.5px}
.big{font-size:26px;font-weight:650;margin:2px 0}
.mut{color:var(--mut);font-size:12.5px}
.bar{display:flex;height:9px;border-radius:5px;overflow:hidden;background:#222a35;margin:7px 0}
.bar i{display:block;height:100%}
.vc{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12.5px}
.warnb{background:#3d2f0a;color:#f2cc60;border-radius:6px;padding:6px 9px;margin:6px 24px 0;font-size:12.5px}
.card .warnb{margin:6px 0 0}
.life{display:flex;gap:3px;margin:4px 24px;font-size:12px}
.seg{background:var(--panel2);border:1px solid var(--line);border-radius:6px;padding:4px 8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:92px}
.seg b{color:var(--acc)}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;padding:12px 24px}
.chart{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.ct{font-size:12.5px;color:var(--mut);margin-bottom:2px;display:flex;gap:10px;flex-wrap:wrap}
.lg{display:inline-flex;align-items:center;gap:4px}.lg i{width:9px;height:9px;border-radius:2px;display:inline-block}
.chart svg{width:100%;height:auto;display:block}
.grid{stroke:#2a313c;stroke-width:1}.mark{stroke:#6e7681;stroke-dasharray:3 3}.lbl{fill:#8b96a3;font-size:9.5px}
main{display:grid;grid-template-columns:minmax(0,1fr) 400px;gap:14px;padding:6px 24px 40px;align-items:start}
@media(max-width:1150px){main{grid-template-columns:1fr}aside{position:static!important;max-height:none!important}}
.toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px}
.tab{background:var(--panel);color:var(--tx);border:1px solid var(--line);border-radius:8px;padding:5px 10px;cursor:pointer;font:inherit;font-size:13px}
.tab.on{border-color:var(--acc);background:#1f2a3a}
.tcnt{margin-left:8px;font-size:11.5px;display:inline-flex;gap:5px}.tcnt i{font-style:normal}
.tcnt .v-bad{color:var(--r)}.tcnt .v-warn{color:var(--y)}.tcnt .v-ok{color:var(--g)}
.toolbar label{color:var(--mut);font-size:12.5px;display:flex;gap:5px;align-items:center;cursor:pointer;margin-left:auto}
.legend{display:flex;gap:12px;font-size:12px;color:var(--mut);flex-wrap:wrap;margin:0 0 8px}
.legend i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:4px;vertical-align:-1px}
.codewrap{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:auto;max-height:78vh}
.ln{display:grid;grid-template-columns:44px 54px minmax(0,1fr) auto;align-items:center;border-left:3px solid transparent;
 font-size:12.5px;line-height:19px;white-space:pre;cursor:default}
.num{color:#6e7681;text-align:right;padding-right:10px;user-select:none}
.heat{display:flex;height:7px;margin:0 8px 0 2px;background:transparent;border-radius:2px;overflow:hidden}
.heat i{display:block;height:100%}.heat .c{background:#58a6ff}.heat .w{background:#a371f7}
.code{overflow:hidden;text-overflow:clip;padding-right:8px}
.meta{display:flex;gap:6px;align-items:center;padding:0 10px;font-size:11.5px;color:var(--mut)}
.sh{color:var(--tx)}.hits{color:var(--mut)}
.ln:hover{filter:brightness(1.22)}.ln.sel{outline:1px solid var(--acc);outline-offset:-1px}
.ln.v-ok{background:var(--gbg);border-left-color:var(--g)}
.ln.v-warn{background:var(--ybg);border-left-color:var(--y)}.ln.v-warn .num{color:var(--y)}
.ln.v-bad{background:var(--rbg);border-left-color:var(--r)}.ln.v-bad .num{color:var(--r)}
.ln.v-unrun{border-left-color:#3a424d}.ln.v-unrun .code{opacity:.5}
.ln.v-skip .code{opacity:.85}
.ln.inblk{box-shadow:inset 0 0 0 9999px rgba(88,166,255,.08)}
.ln.flash{animation:fl 1.4s}@keyframes fl{0%{box-shadow:inset 0 0 0 9999px rgba(88,166,255,.45)}100%{box-shadow:none}}
.only .ln.hide{display:none}
.chip{border-radius:9px;padding:0 7px;font-size:11px;cursor:pointer;border:1px solid transparent}
.chip.v-ok{background:#12301a;color:var(--g);border-color:#1f5a2e}
.chip.v-warn{background:#3a2e0b;color:var(--y);border-color:#6b5510}
.chip.v-bad{background:#401614;color:#ff8982;border-color:#7d2420}
.tk{color:#ff7b72}.ts{color:#a5d6ff}.tc{color:#8b949e}.tn{color:#79c0ff}.tf{color:#d2a8ff}
aside{position:sticky;top:12px;max-height:calc(100vh - 24px);overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:10px}
.atabs{display:flex;position:sticky;top:0;background:var(--panel);border-bottom:1px solid var(--line);z-index:2}
.atab{flex:1;background:none;border:0;color:var(--mut);padding:10px 4px;cursor:pointer;font:inherit;font-size:13px;border-bottom:2px solid transparent}
.atab.on{color:var(--tx);border-bottom-color:var(--acc)}
.panel{padding:10px 12px}.panel[hidden]{display:none}
.tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.tbl th{color:var(--mut);font-weight:500;text-align:left;padding:4px 4px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--panel)}
.tbl td{padding:5px 4px;vertical-align:top}.r{text-align:right!important;white-space:nowrap}
.tbl tr.row{cursor:pointer;border-top:1px solid #222a35}.tbl tr.row:hover,.tbl tr.sub:hover{background:var(--panel2)}
.tbl tr.sub{cursor:pointer}.tbl tr.sub td{padding-top:0;padding-bottom:8px}
.loc{font-family:ui-monospace,Menlo,Consolas,monospace}
.why{color:#f0a8a3;font-size:12px;margin-top:2px}.gain{color:var(--mut);font-size:11.5px}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-top:4px}
.dot.v-ok,.v-ok .dot{background:var(--g)}.dot.v-warn{background:var(--y)}.dot.v-bad{background:var(--r)}.dot.v-unrun{background:var(--gray)}
.v-bad{color:var(--r)}.v-warn{color:var(--y)}.v-ok{color:var(--g)}.v-unrun{color:var(--gray)}
.d h3{margin:2px 0 6px;font-size:15px}.d .vb{display:inline-block;border-radius:10px;padding:1px 10px;font-size:12px;margin-left:6px;font-weight:600}
.d .vb.ok{background:#12301a;color:var(--g)}.d .vb.warn{background:#3a2e0b;color:var(--y)}.d .vb.bad{background:#401614;color:#ff8982}.d .vb.unrun{background:#262c34;color:#9aa4af}
.d pre{margin:6px 0 10px;background:#0f141b;border:1px solid var(--line);border-radius:6px;padding:6px 8px;white-space:pre-wrap;word-break:break-word;font-size:12px}
.d h4{margin:12px 0 4px;font-size:12px;color:var(--mut);text-transform:uppercase;letter-spacing:.5px;font-weight:600}
.d ul{margin:0;padding-left:18px}.d li{margin:3px 0}
.kv{display:grid;grid-template-columns:auto 1fr;gap:3px 12px;font-size:12.5px}.kv div:nth-child(odd){color:var(--mut)}
.mini{display:flex;height:8px;border-radius:4px;overflow:hidden;background:#222a35;margin:3px 0}
.mini i{display:block}
details.meth{margin:10px 24px 40px;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 14px;color:var(--mut);font-size:13px}
details.meth summary{cursor:pointer;color:var(--tx)}details.meth li{margin:4px 0}
</style></head><body>
<header><h1>xray <span>· рентген кода</span></h1><div class="sub0">%META%</div></header>
%STATUS%
<section class="cards">%CARDS%</section>
<div class="life" title="Распределение нагрузки по фазам жизненного цикла (по сэмплам)">%LIFE%</div>
<section class="charts">%CHARTS%</section>
<main>
 <section>
  <div class="toolbar">%TABS%<label><input type="checkbox" id="onlyp"> только проблемные строки (± контекст)</label></div>
  <div class="legend"><span><i style="background:var(--g)"></i>зелёный — без претензий</span><span><i style="background:var(--y)"></i>жёлтый — есть замечания</span>
   <span><i style="background:var(--r)"></i>красный — серьёзные претензии</span><span><i style="background:#3a424d"></i>серый — не выполнялось</span>
   <span><i style="background:#58a6ff"></i>CPU</span><span><i style="background:#a371f7"></i>ожидание</span></div>
  <div class="codewrap" id="codewrap">%FILES%</div>
 </section>
 <aside>
  <div class="atabs"><button class="atab on" data-p="p0">Горячие точки</button><button class="atab" data-p="p1">Блоки</button>
   <button class="atab" data-p="p2">Функции</button><button class="atab" data-p="p3">Строка</button></div>
  <div class="panel" id="p0">%HOT%</div><div class="panel" id="p1" hidden>%BLOCKS%</div>
  <div class="panel" id="p2" hidden>%FUNCS%</div>
  <div class="panel d" id="p3" hidden><p class="mut">Наведите курсор на строку кода или кликните по ней — здесь появятся все метрики и советы.</p></div>
 </aside>
</main>
<details class="meth"><summary>Методика и ограничения (читать перед тем, как верить цифрам)</summary><ul>%METH%</ul></details>
<script type="application/json" id="xdata">%DATA%</script>
<script>
const D = JSON.parse(document.getElementById('xdata').textContent);
const $ = (s, r=document) => r.querySelector(s), $$ = (s, r=document) => [...r.querySelectorAll(s)];
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const ms = v => v >= 1000 ? (v/1000).toFixed(2)+' с' : v >= 1 ? v.toFixed(1)+' мс' : (v*1000).toFixed(0)+' мкс';
const us = v => ms(v/1000);
const bytes = n => n >= 1073741824 ? (n/1073741824).toFixed(1)+' ГиБ' : n >= 1048576 ? (n/1048576).toFixed(1)+' МиБ' : n >= 1024 ? (n/1024).toFixed(0)+' КиБ' : n+' Б';
const VN = {ok:'зелёный', warn:'жёлтый', bad:'красный', unrun:'не выполнялось'};
let curFile = 0, pinned = null;

function showFile(i){
  curFile = i;
  $$('.file').forEach(f => f.hidden = f.id !== 'file'+i);
  $$('.tab').forEach(t => t.classList.toggle('on', +t.dataset.file === i));
  applyFilter();
}
function showPanel(id){
  $$('.panel').forEach(p => p.hidden = p.id !== id);
  $$('.atab').forEach(t => t.classList.toggle('on', t.dataset.p === id));
}
function detail(f, n){
  const F = D.files[f], L = F.lines[n];
  const el = $(`#file${f} .ln[data-n="${n}"]`);
  const src = el ? $('.code', el).textContent : '';
  if(!L) return `<h3>Строка ${n}</h3><pre>${esc(src)}</pre><p class="mut">Нет исполняемого кода (пустая строка, комментарий или служебная часть).</p>`;
  let h = `<h3>${esc(F.name)}:${n}<span class="vb ${L.v}">${VN[L.v]}</span></h3><pre>${esc(src.trim())}</pre>`;
  if(L.v === 'unrun'){
    h += '<p class="mut">В этом прогоне строка не выполнялась. Цвета нет — данных нет, а не «всё хорошо».</p>';
    if(L.hints && L.hints.length) h += '<h4>Заметки</h4><ul>'+L.hints.map(x=>`<li>${esc(x)}</li>`).join('')+'</ul>';
    return h;
  }
  if(L.reasons.length) h += '<h4>Претензии</h4><ul>'+L.reasons.map(r=>`<li class="${r[0]>=3?'v-bad':'v-warn'}">${esc(r[1])}</li>`).join('')+'</ul>';
  else h += '<p class="v-ok">Претензий нет.</p>';
  const tot = L.cpu_ms + L.wait_ms, eff = tot > 0 ? (100*L.cpu_ms/tot).toFixed(0)+'%' : '—';
  h += '<h4>Нагрузка</h4><div class="kv">'
     + `<div>Доля общего времени</div><div>${(L.share*100).toFixed(2)}%</div>`
     + `<div>Время на строке</div><div>${ms(L.cost_ms)} (CPU ${ms(L.cpu_ms)} · ожидание ${ms(L.wait_ms)})</div>`
     + `<div>CPU-эффективность</div><div>${eff}</div>`
     + `<div>Присутствует в стеке</div><div>${(L.incl*100).toFixed(1)}% сэмплов (вместе с вызванным)</div>`
     + (L.loop ? `<div>Вложенность циклов</div><div>${L.loop}</div>` : '') + '</div>';
  const pt = L.ph.startup + L.ph.run + L.ph.shutdown;
  if(pt > 0){
    h += '<h4>Фазы жизненного цикла</h4><div class="mini"><i style="width:'+(100*L.ph.startup/pt)+'%;background:#d2a8ff"></i><i style="width:'+(100*L.ph.run/pt)+'%;background:#58a6ff"></i><i style="width:'+(100*L.ph.shutdown/pt)+'%;background:#f0883e"></i></div>'
       + `<div class="mut">${D.lang === 'cpp' ? 'до main' : 'импорт'} ${ms(L.ph.startup)} · работа ${ms(L.ph.run)} · завершение ${ms(L.ph.shutdown)}</div>`;
  }
  if(L.hits){
    if(D.lang === 'cpp'){
      h += '<h4>Выполнения (gcov, точный счёт)</h4><div class="kv">'
         + `<div>Выполнений</div><div>${L.hits.toLocaleString('ru')}</div>`
         + `<div>Стоимость на выполнение ≈</div><div>${L.cost_ms > 0 ? ((L.cost_ms*1e6/L.hits) >= 1000 ? us(L.cost_ms*1000/L.hits) : (L.cost_ms*1e6/L.hits).toFixed(1)+' нс') : '—'} <span class="mut">(сэмплы ÷ счётчик)</span></div></div>`;
    } else
    h += '<h4>Вызовы и задержки (' + (L.trunc ? 'первые события, бюджет исчерпан' : 'точный режим') + ')</h4><div class="kv">'
       + `<div>Выполнений</div><div>${L.trunc ? '≥ ' : ''}${L.hits.toLocaleString('ru')}</div>`
       + `<div>Среднее на выполнение</div><div>${us(L.avg_us)}</div>`
       + `<div>≈p95</div><div>${us(L.p95_us)}</div><div>Максимум</div><div>${us(L.max_us)}</div>`
       + `<div>Стоимость на выполнение</div><div>${us(L.cost_ms*1000/L.hits)}</div></div>`;
  }
  if(L.mem) h += `<h4>Память</h4><div class="kv"><div>Удерживает</div><div>${bytes(L.mem)}</div></div>`;
  if(L.delta_ms !== null && L.delta_ms !== undefined) h += `<h4>К прошлому прогону</h4><div class="kv"><div>Изменение</div><div>${L.delta_ms>=0?'+':''}${ms(Math.abs(L.delta_ms))}${L.delta_ms<0?' (быстрее)':''}</div></div>`;
  if(L.smells && L.smells.length) h += '<h4>Статический анализ</h4><ul>'+L.smells.map(s=>`<li>${esc(s.msg)}<div class="mut">→ ${esc(s.fix)}</div></li>`).join('')+'</ul>';
  if(L.hints && L.hints.length) h += '<h4>Заметки</h4><ul>'+L.hints.map(x=>`<li>${esc(x)}</li>`).join('')+'</ul>';
  if(L.advice && L.advice.length) h += '<h4>Что можно сделать</h4><ul>'+L.advice.map(x=>`<li>${esc(x)}</li>`).join('')+'</ul>';
  return h;
}
function show(el){
  $('#p3').innerHTML = detail(+el.dataset.f, el.dataset.n);
}
function jump(f, n){
  showFile(f);
  const el = $(`#file${f} .ln[data-n="${n}"]`);
  if(!el) return;
  if($('#onlyp').checked){ el.classList.remove('hide'); }
  el.scrollIntoView({block:'center', behavior:'smooth'});
  el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
  pinned = el; $$('.ln.sel').forEach(x=>x.classList.remove('sel')); el.classList.add('sel');
  show(el); showPanel('p3');
}
function selBlock(f, id){
  showFile(f);
  const b = D.files[f].blocks.find(x => x.id === id); if(!b) return;
  $$('.ln.inblk').forEach(x=>x.classList.remove('inblk'));
  $$(`#file${f} .ln`).forEach(x => { const n = +x.dataset.n; if(n>=b.start && n<=b.end){ x.classList.add('inblk'); x.classList.remove('hide'); } });
  const first = $(`#file${f} .ln[data-n="${b.start}"]`);
  if(first) first.scrollIntoView({block:'start', behavior:'smooth'});
}
function applyFilter(){
  const only = $('#onlyp').checked;
  $('#codewrap').classList.toggle('only', only);
  const lines = $$(`#file${curFile} .ln`);
  const bad = lines.map(l => l.classList.contains('v-warn') || l.classList.contains('v-bad'));
  lines.forEach((l, i) => {
    let keep = !only;
    if(only) for(let k=Math.max(0,i-2); k<=Math.min(lines.length-1,i+2); k++) if(bad[k]){ keep = true; break; }
    l.classList.toggle('hide', !keep);
  });
}
document.addEventListener('mouseover', e => { const l = e.target.closest('.ln'); if(l && !pinned){ show(l); } else if(l && pinned && l === pinned){ show(l); } });
document.addEventListener('click', e => {
  const ch = e.target.closest('.chip'); if(ch){ selBlock(+ch.dataset.f, +ch.dataset.b); e.stopPropagation(); return; }
  const l = e.target.closest('.ln'); if(l){ pinned = l; $$('.ln.sel').forEach(x=>x.classList.remove('sel')); l.classList.add('sel'); show(l); showPanel('p3'); return; }
  const j = e.target.closest('[data-jump]'); if(j){ const [f,n] = j.dataset.jump.split(':'); jump(+f, +n); return; }
  const b = e.target.closest('[data-block]'); if(b){ const [f,id] = b.dataset.block.split(':'); selBlock(+f, +id); return; }
  const t = e.target.closest('.tab'); if(t){ showFile(+t.dataset.file); return; }
  const a = e.target.closest('.atab'); if(a){ showPanel(a.dataset.p); return; }
});
$('#onlyp').addEventListener('change', applyFilter);
document.addEventListener('keydown', e => { if(e.key === 'Escape'){ pinned = null; $$('.ln.sel,.ln.inblk').forEach(x=>x.classList.remove('sel','inblk')); } });
// первая красная строка — сразу в деталях
const firstBad = $('.file:not([hidden]) .ln.v-bad') || $('.file:not([hidden]) .ln.v-warn');
if(firstBad) show(firstBad);
</script></body></html>
'''
