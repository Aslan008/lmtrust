/* xray_win_sampler.c — внешний сэмплер для программ на C/C++ под Windows (x64).
 *
 * Запуск:  xray_win_sampler.exe OUT.txt INTERVAL_US "полная командная строка программы"
 *
 * Без внедрения в процесс: сэмплер запускает программу сам и каждые INTERVAL_US мкс обходит её потоки:
 *   • QueryThreadCycleTime — сколько тактов поток отработал с прошлого сэмпла → был ли он на CPU (и сколько);
 *   • SuspendThread + GetThreadContext + StackWalk64 — стек потока (по таблицам .pdata, фрейм-указатели не нужны);
 *   • поток НЕ на CPU и в верхних кадрах стоит функция ожидания (Sleep, WaitFor*, SRW/CS, ReadFile …) → сэмпл ожидания
 *     с видом ожидания; прочие не работающие потоки (готов, но не получил CPU; пул потоков простаивает) не считаются.
 * Раз в 50 мс снимаются ресурсы процесса (CPU, рабочий набор, ввод-вывод, потоки) для графиков.
 * В конце пишется дамп: H (итоги), M (модули), S (сэмплы), T (временной ряд), Y (адрес → файл:строка из PDB).
 * Адреса без PDB (MinGW/DWARF) разбирает Python через addr2line по списку модулей M.
 *
 * Ограничения: x64; разрешение — INTERVAL_US (по умолчанию 5 мс: каждый сэмпл приостанавливает потоки на ~100 мкс);
 * точность ожидания — до интервала сэмплирования (в отличие от Linux-версии, где ожидания измеряются часами).
 */
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <dbghelp.h>
#include <psapi.h>
#include <tlhelp32.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAXD 32
#define MAXTHR 512

typedef struct {
    uint64_t t_ns, w_ns;
    uint32_t tid;
    uint16_t kind, depth;
    uint64_t pc[MAXD];
} Rec;

typedef struct {
    DWORD tid;
    HANDLE h;
    uint64_t cyc_last;
    uint64_t tms_last;      /* запасной счётчик: GetThreadTimes, 100 нс */
    int alive;
} Thr;

static Rec *g_rec;
static size_t g_n, g_cap;
static Thr g_thr[MAXTHR];
static int g_nthr;
static int g_use_cycles = 1;
static double g_freq = 0;   /* тактов в секунду */

static uint64_t unix_ns(void) {
    FILETIME ft;
    GetSystemTimePreciseAsFileTime(&ft);
    uint64_t t = ((uint64_t)ft.dwHighDateTime << 32) | ft.dwLowDateTime;
    return (t - 116444736000000000ull) * 100ull;
}
static double qpc_s(void) {
    static LARGE_INTEGER f;
    LARGE_INTEGER c;
    if (!f.QuadPart) QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&c);
    return (double)c.QuadPart / (double)f.QuadPart;
}

/* ── классификация ожиданий по имени функции ──────────────────────────────── */
static int classify(const char *n) {
    static const char *sleepn[] = {"NtDelayExecution", "ZwDelayExecution", "SleepEx", "Sleep", "SwitchToThread", 0};
    static const char *syncn[] = {"NtWaitForSingleObject", "NtWaitForMultipleObjects", "NtWaitForAlertByThreadId",
        "RtlSleepConditionVariableCS", "RtlSleepConditionVariableSRW", "RtlWaitOnAddress", "RtlpWaitOnAddressWithTimeout",
        "WaitForSingleObject", "WaitForSingleObjectEx", "WaitForMultipleObjects", "WaitForMultipleObjectsEx",
        "NtWaitForKeyedEvent", "RtlpWaitForCriticalSection", "RtlEnterCriticalSection", "RtlAcquireSRWLockExclusive",
        "RtlAcquireSRWLockShared", "NtSignalAndWaitForSingleObject", "NtRemoveIoCompletion", "NtRemoveIoCompletionEx",
        "GetQueuedCompletionStatus", "GetQueuedCompletionStatusEx", 0};
    static const char *ion[] = {"NtReadFile", "NtWriteFile", "NtDeviceIoControlFile", "NtFsControlFile", "ReadFile",
        "WriteFile", "NtFlushBuffersFile", "NtFlushBuffersFileEx", "FlushFileBuffers", 0};
    for (int i = 0; sleepn[i]; i++) if (!strcmp(n, sleepn[i])) return 1;
    for (int i = 0; syncn[i]; i++) if (!strcmp(n, syncn[i])) return 2;
    for (int i = 0; ion[i]; i++) if (!strcmp(n, ion[i])) return 6;
    return 0;
}

#define CACHE 8192
static struct { uint64_t pc; int kind; } g_cache[CACHE];

static int pc_wait_kind(HANDLE hp, uint64_t pc) {
    size_t slot = (size_t)((pc >> 2) * 0x9E3779B97F4A7C15ull >> 51) % CACHE;
    if (g_cache[slot].pc == pc) return g_cache[slot].kind;
    char buf[sizeof(SYMBOL_INFO) + 256];
    SYMBOL_INFO *si = (SYMBOL_INFO *)buf;
    memset(si, 0, sizeof *si);
    si->SizeOfStruct = sizeof(SYMBOL_INFO);
    si->MaxNameLen = 255;
    DWORD64 disp = 0;
    int k = 0;
    if (SymFromAddr(hp, pc, &disp, si)) k = classify(si->Name);
    g_cache[slot].pc = pc;
    g_cache[slot].kind = k;
    return k;
}

/* ── потоки ───────────────────────────────────────────────────────────────── */
static void refresh_threads(DWORD pid) {
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
    if (snap == INVALID_HANDLE_VALUE) return;
    for (int i = 0; i < g_nthr; i++) g_thr[i].alive = 0;
    THREADENTRY32 te;
    te.dwSize = sizeof te;
    if (Thread32First(snap, &te)) {
        do {
            if (te.th32OwnerProcessID != pid) continue;
            int found = -1;
            for (int i = 0; i < g_nthr; i++) if (g_thr[i].tid == te.th32ThreadID && g_thr[i].h) { found = i; break; }
            if (found >= 0) { g_thr[found].alive = 1; continue; }
            if (g_nthr >= MAXTHR) continue;
            HANDLE h = OpenThread(THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION, FALSE, te.th32ThreadID);
            if (!h) continue;
            Thr *t = &g_thr[g_nthr++];
            t->tid = te.th32ThreadID; t->h = h; t->alive = 1; t->cyc_last = 0; t->tms_last = 0;
            ULONG64 c = 0;
            if (g_use_cycles && QueryThreadCycleTime(h, &c)) t->cyc_last = c;
        } while (Thread32Next(snap, &te));
    }
    CloseHandle(snap);
    for (int i = 0; i < g_nthr; i++) {
        if (g_thr[i].alive) continue;
        if (g_thr[i].h) { CloseHandle(g_thr[i].h); g_thr[i].h = NULL; }
    }
}

static uint64_t thread_tms(HANDLE h) {
    FILETIME c, e, k, u;
    if (!GetThreadTimes(h, &c, &e, &k, &u)) return 0;
    return (((uint64_t)k.dwHighDateTime << 32) | k.dwLowDateTime) + (((uint64_t)u.dwHighDateTime << 32) | u.dwLowDateTime);
}

static uint64_t g_dropped = 0;

static void add_rec(const Rec *r) {
    if (g_n == g_cap) {
        size_t nc = g_cap ? g_cap * 2 : 4096;
        if (nc > 3000000) { g_dropped++; return; }
        Rec *p = (Rec *)realloc(g_rec, nc * sizeof(Rec));
        if (!p) { g_dropped++; return; }
        g_rec = p; g_cap = nc;
    }
    g_rec[g_n++] = *r;
}

#define MAXMOD 512
static DWORD64 g_loaded[MAXMOD];
static int g_nloaded;

/* загружает в dbghelp все модули процесса (exe, dll), которых ещё нет: нужны для разбора стека и имён функций */
static void load_modules(HANDLE hp) {
    HMODULE mods[MAXMOD];
    DWORD need = 0;
    if (!EnumProcessModulesEx(hp, mods, sizeof mods, &need, LIST_MODULES_ALL)) return;
    int n = (int)(need / sizeof(HMODULE));
    if (n > MAXMOD) n = MAXMOD;
    for (int i = 0; i < n; i++) {
        DWORD64 base = (DWORD64)(uintptr_t)mods[i];
        int have = 0;
        for (int j = 0; j < g_nloaded; j++) if (g_loaded[j] == base) { have = 1; break; }
        if (have || g_nloaded >= MAXMOD) continue;
        char path[MAX_PATH];
        MODULEINFO mi;
        if (!GetModuleFileNameExA(hp, mods[i], path, MAX_PATH)) continue;
        if (!GetModuleInformation(hp, mods[i], &mi, sizeof mi)) continue;
        if (SymLoadModuleEx(hp, NULL, path, NULL, base, mi.SizeOfImage, NULL, 0) || GetLastError() == 0)
            g_loaded[g_nloaded++] = base;
    }
}

static FILE *g_modf;
static HANDLE g_modproc;
static BOOL CALLBACK enum_mod(PCSTR name, DWORD64 base, PVOID ctx_) {
    IMAGEHLP_MODULE64 mi;
    memset(&mi, 0, sizeof mi);
    mi.SizeOfStruct = sizeof mi;
    if (SymGetModuleInfo64(g_modproc, base, &mi))
        fprintf(g_modf, "M\t%llx\t%lu\t%s\n", (unsigned long long)base, (unsigned long)mi.ImageSize, mi.ImageName);
    (void)name; (void)ctx_;
    return TRUE;
}

static uint64_t g_seen[CACHE];

static int walk(HANDLE hp, HANDLE ht, uint64_t *pcs, CONTEXT *out_ctx_unused) {
    (void)out_ctx_unused;
    CONTEXT ctx;
    memset(&ctx, 0, sizeof ctx);
    ctx.ContextFlags = CONTEXT_FULL;
    if (!GetThreadContext(ht, &ctx)) return 0;
    STACKFRAME64 sf;
    memset(&sf, 0, sizeof sf);
    sf.AddrPC.Offset = ctx.Rip;     sf.AddrPC.Mode = AddrModeFlat;
    sf.AddrFrame.Offset = ctx.Rbp;  sf.AddrFrame.Mode = AddrModeFlat;
    sf.AddrStack.Offset = ctx.Rsp;  sf.AddrStack.Mode = AddrModeFlat;
    int n = 0;
    pcs[n++] = ctx.Rip;
    while (n < MAXD) {
        if (!StackWalk64(IMAGE_FILE_MACHINE_AMD64, hp, ht, &sf, &ctx, NULL, SymFunctionTableAccess64, SymGetModuleBase64, NULL)) break;
        if (!sf.AddrPC.Offset) break;
        pcs[n++] = sf.AddrPC.Offset;
        if (!sf.AddrReturn.Offset && n > 1 && sf.AddrPC.Offset == pcs[n - 2]) { n--; break; }
    }
    return n;
}

int main(int argc, char **argv) {
    if (argc < 4) { fprintf(stderr, "usage: xray_win_sampler OUT INTERVAL_US \"command line\"\n"); return 2; }
    const char *out = argv[1];
    long interval_us = atol(argv[2]);
    if (interval_us < 500) interval_us = 500;
    char *cmd = _strdup(argv[3]);

    HMODULE wm = LoadLibraryA("winmm.dll");
    if (wm) { typedef UINT (WINAPI *tb)(UINT); tb f = (tb)GetProcAddress(wm, "timeBeginPeriod"); if (f) f(1); }

    /* частота тактов: крутим собственный поток 30 мс */
    {
        ULONG64 c0 = 0, c1 = 0;
        if (QueryThreadCycleTime(GetCurrentThread(), &c0)) {
            double t0 = qpc_s();
            while (qpc_s() - t0 < 0.03) { }
            double t1 = qpc_s();
            QueryThreadCycleTime(GetCurrentThread(), &c1);
            if (c1 > c0) g_freq = (double)(c1 - c0) / (t1 - t0);
        }
        if (g_freq < 1e8) g_use_cycles = 0;
        /* проверка здравого смысла: во сне счётчик тактов почти не должен расти (в некоторых окружениях, например Wine,
           он возвращает мусор — тогда переходим на GetThreadTimes) */
        if (g_use_cycles) {
            ULONG64 a = 0, b = 0;
            QueryThreadCycleTime(GetCurrentThread(), &a);
            Sleep(20);
            QueryThreadCycleTime(GetCurrentThread(), &b);
            if (b < a || (double)(b - a) > 0.3 * 0.02 * g_freq) g_use_cycles = 0;
        }
    }

    STARTUPINFOA si;
    PROCESS_INFORMATION pi;
    memset(&si, 0, sizeof si); si.cb = sizeof si;
    memset(&pi, 0, sizeof pi);
    uint64_t t_start = unix_ns();
    double q_start = qpc_s();
    if (!CreateProcessA(NULL, cmd, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi)) {
        fprintf(stderr, "xray_win_sampler: не удалось запустить программу (код %lu): %s\n", GetLastError(), cmd);
        return 3;
    }
    HANDLE hp = pi.hProcess;
    DWORD pid = pi.dwProcessId;
    SymSetOptions(SYMOPT_LOAD_LINES | SYMOPT_DEFERRED_LOADS | SYMOPT_UNDNAME | SYMOPT_FAIL_CRITICAL_ERRORS | SYMOPT_NO_PROMPTS);
    SymInitialize(hp, NULL, FALSE);
    load_modules(hp);

    char tmp_path[MAX_PATH] = {0}, tmp_file[MAX_PATH] = {0};
    FILE *tl_tmp = NULL;
    if (GetTempPathA(MAX_PATH, tmp_path) && GetTempFileNameA(tmp_path, "xray_tl", 0, tmp_file)) {
        tl_tmp = fopen(tmp_file, "w+b");
    }
    if (!tl_tmp) tl_tmp = tmpfile();
    double next_tl = 0, next_thr = 0, next_mod = 0;
    double last_t = q_start;
    long long nsamples = 0;
    DWORD exit_code = 0;

    for (;;) {
        double now = qpc_s();
        if (WaitForSingleObject(hp, 0) == WAIT_OBJECT_0) break;
        double dt = now - last_t;
        last_t = now;
        if (now - q_start >= next_mod) { load_modules(hp); next_mod = now - q_start + 0.05; }
        if (now - q_start >= next_thr) { refresh_threads(pid); next_thr = now - q_start + 0.02; }

        for (int i = 0; i < g_nthr; i++) {
            Thr *t = &g_thr[i];
            if (!t->h) continue;
            double ran_s = 0;
            int ran = 0;
            if (g_use_cycles) {
                ULONG64 c = 0;
                if (QueryThreadCycleTime(t->h, &c)) {
                    uint64_t d = c - t->cyc_last;
                    t->cyc_last = c;
                    ran_s = (double)d / g_freq;
                }
            } else {
                uint64_t tm = thread_tms(t->h);
                ran_s = (double)(tm - t->tms_last) * 1e-7;
                t->tms_last = tm;
            }
            if (ran_s > dt) ran_s = dt;
            ran = ran_s > 0.2 * dt;
            if (SuspendThread(t->h) == (DWORD)-1) continue;
            Rec r;
            memset(&r, 0, sizeof r);
            int n = walk(hp, t->h, r.pc, NULL);
            ResumeThread(t->h);
            if (n <= 0) continue;
            r.t_ns = unix_ns(); r.tid = t->tid; r.depth = (uint16_t)n;
            if (ran) {
                r.kind = 0; r.w_ns = (uint64_t)(ran_s * 1e9);
                add_rec(&r);
            } else {
                int k = 0;
                for (int j = 0; j < n && j < 8 && !k; j++) k = pc_wait_kind(hp, r.pc[j]);
                if (!k) continue;
                r.kind = (uint16_t)k; r.w_ns = (uint64_t)(dt * 1e9);
                add_rec(&r);
            }
            nsamples++;
        }

        if (now - q_start >= next_tl) {
            FILETIME c, e, k, u;
            PROCESS_MEMORY_COUNTERS pmc; IO_COUNTERS io;
            memset(&pmc, 0, sizeof pmc); memset(&io, 0, sizeof io);
            if (GetProcessTimes(hp, &c, &e, &k, &u)) {
                uint64_t cpu = ((((uint64_t)k.dwHighDateTime << 32) | k.dwLowDateTime) + (((uint64_t)u.dwHighDateTime << 32) | u.dwLowDateTime));
                GetProcessMemoryInfo(hp, &pmc, sizeof pmc);
                GetProcessIoCounters(hp, &io);
                int nt = 0;
                for (int i = 0; i < g_nthr; i++) if (g_thr[i].h) nt++;
                if (tl_tmp) {
                    fprintf(tl_tmp, "T %.1f %.2f %llu %llu %llu %d\n", (now - q_start) * 1000.0, (double)cpu / 1e4,
                            (unsigned long long)pmc.WorkingSetSize, (unsigned long long)io.ReadTransferCount,
                            (unsigned long long)io.WriteTransferCount, nt);
                }
            }
            next_tl = now - q_start + 0.05;
        }
        double spent = qpc_s() - now;
        double want = interval_us * 1e-6 - spent;
        if (want > 0) Sleep((DWORD)(want * 1000.0 + 0.5));
    }

    double q_end = qpc_s();
    uint64_t t_end = unix_ns();
    GetExitCodeProcess(hp, &exit_code);
    FILETIME c, e, k, u;
    double cpu_ms = 0;
    if (GetProcessTimes(hp, &c, &e, &k, &u))
        cpu_ms = ((((uint64_t)k.dwHighDateTime << 32) | k.dwLowDateTime) + (((uint64_t)u.dwHighDateTime << 32) | u.dwLowDateTime)) / 1e4;
    PROCESS_MEMORY_COUNTERS pmc; memset(&pmc, 0, sizeof pmc);
    GetProcessMemoryInfo(hp, &pmc, sizeof pmc);

    FILE *f = fopen(out, "wb");
    if (!f) { fprintf(stderr, "xray_win_sampler: не могу писать %s\n", out); return 4; }
    fprintf(f, "H %llu %llu %ld %zu %lu %.1f %.1f %llu %llu\n", (unsigned long long)t_start, (unsigned long long)t_end, interval_us,
            g_n, (unsigned long)exit_code, (q_end - q_start) * 1000.0, cpu_ms, (unsigned long long)pmc.PeakWorkingSetSize, (unsigned long long)g_dropped);

    /* модули: SymEnumerateModules64 отдаёт загруженные модули и после завершения процесса */
    g_modf = f; g_modproc = hp;
    SymEnumerateModules64(hp, (PSYM_ENUMMODULES_CALLBACK64)enum_mod, NULL);

    for (size_t i = 0; i < g_n; i++) {
        Rec *r = &g_rec[i];
        fprintf(f, "S %llu %llu %u %u %u", (unsigned long long)r->t_ns, (unsigned long long)r->w_ns, r->kind, r->tid, r->depth);
        for (int j = 0; j < r->depth; j++) fprintf(f, " %llx", (unsigned long long)r->pc[j]);
        fputc('\n', f);
    }
    if (tl_tmp) {
        rewind(tl_tmp);
        char line[256];
        while (fgets(line, sizeof line, tl_tmp)) fputs(line, f);
        fclose(tl_tmp);
        if (tmp_file[0]) DeleteFileA(tmp_file);
    }

    /* символы из PDB: уникальные адреса → файл:строка:функция (для MinGW/DWARF строк не будет — их разберёт addr2line) */
    for (size_t i = 0; i < g_n; i++) {
        Rec *r = &g_rec[i];
        for (int j = 0; j < r->depth; j++) {
            uint64_t pc = r->pc[j];
            uint64_t q = j == 0 ? pc : pc - 1;
            size_t slot = (size_t)((q >> 2) * 0x9E3779B97F4A7C15ull >> 51) % CACHE;
            if (g_seen[slot] == q) continue;
            g_seen[slot] = q;
            IMAGEHLP_LINE64 il; DWORD disp = 0;
            memset(&il, 0, sizeof il); il.SizeOfStruct = sizeof il;
            if (SymGetLineFromAddr64(hp, q, &disp, &il)) {
                char buf[sizeof(SYMBOL_INFO) + 256];
                SYMBOL_INFO *si = (SYMBOL_INFO *)buf;
                memset(si, 0, sizeof *si); si->SizeOfStruct = sizeof(SYMBOL_INFO); si->MaxNameLen = 255;
                DWORD64 d2 = 0;
                const char *nm = SymFromAddr(hp, q, &d2, si) ? si->Name : "?";
                fprintf(f, "Y\t%llx\t%lu\t%s\t%s\n", (unsigned long long)q, (unsigned long)il.LineNumber, il.FileName, nm);
            }
        }
    }
    fclose(f);
    return 0;
}
