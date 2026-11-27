/* xray_prof.c — LD_PRELOAD-библиотека xray для программ на C/C++ (Linux, glibc).
 *
 * Что делает (всё — внутри наблюдаемого процесса, без ptrace):
 *   • CPU-профиль (по умолчанию): отдельный поток-сэмплер просыпается через СЛУЧАЙНЫЕ интервалы (высокоточный
 *     таймер, не тик ядра), смотрит по /proc/self/task/<tid>/stat, какие потоки выполняются (состояние R), и шлёт
 *     им SIGPROF с весом = прошедшее время. Случайная фаза исключает «захват» периодической нагрузкой (период
 *     работы, кратный тику 4 мс, при ITIMER_PROF давал ошибку долей до десятков процентов). В конце вес каждого
 *     потока нормируется на его реальное CPU-время (часы потока).
 *   • Запасной вариант (XRAY_SAMPLER=tick): ITIMER_PROF/SIGPROF по тику ядра; вес = CPU-время процесса с прошлого сэмпла.
 *   • Ожидание: точный замер времени внутри блокирующих вызовов (sleep/usleep/nanosleep, mutex,
 *     condvar, join, poll/select/epoll, read/write/recv/send/accept/connect). Это off-CPU время.
 *     Сигналы по спящим потокам НЕ шлём: они досрочно прерывают nanosleep/poll и меняют поведение программы.
 *   • Фазы: подмена __libc_start_main даёт точные границы «до main / main / после main».
 *   • Память (если собрано с -DXRAY_ALLOC): перехват malloc/free с сэмплированием по байтам,
 *     учёт живых блоков → «сколько удерживает каждое место в коде» (пик).
 *   • В конце процесса пишет текстовый дамп в $XRAY_OUT; адреса → строки разбирает xray_cpp.py (addr2line).
 *
 * Ограничения: Linux + glibc, динамическая линковка. Ожидание через futex напрямую (syscall) не видно.
 * Вызовы stdio (printf/fread) внутри libc не перехватываются — только прямые read/write из кода программы.
 */
#define _GNU_SOURCE 1
#include <dlfcn.h>
#include <errno.h>
#include <execinfo.h>
#include <link.h>
#include <poll.h>
#include <pthread.h>
#include <semaphore.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sched.h>
#include <dirent.h>
#include <fcntl.h>
#include <sys/epoll.h>
#include <sys/prctl.h>
#include <sys/mman.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>

#define MAXD 32

typedef struct {
    uint64_t t_ns;      /* CLOCK_REALTIME */
    uint64_t w_ns;      /* вес: CPU-время (kind 0) или длительность ожидания */
    uint32_t tid;
    uint16_t kind;      /* 0 = CPU-сэмпл; 1.. = вид ожидания */
    uint16_t depth;
    uintptr_t pc[MAXD]; /* kind 0: [0] = точный PC, дальше адреса возврата; иначе — только адреса возврата */
} Rec;

enum { K_CPU = 0, K_SLEEP = 1, K_LOCK = 2, K_COND = 3, K_JOIN = 4, K_POLL = 5, K_IO = 6, K_SEM = 7 };

static Rec *g_rec;
static uint32_t g_max = 1000000;
static atomic_uint g_n;
static atomic_uint g_dropped;
static volatile int g_on;               /* сэмплирование/перехват включены */
static int g_active;                    /* XRAY_OUT задан и мы не в дочернем процессе */
static const char *g_out;
static uint64_t g_wait_min_ns = 20000;
static long g_interval_us = 2000;
static atomic_ullong g_last_cpu_ns;
static uint64_t g_t_ctor, g_t_main_start, g_t_main_end;
static __thread int tl_busy;
static __thread uint32_t tl_tid;

static uint64_t real_ns(void) { struct timespec ts; clock_gettime(CLOCK_REALTIME, &ts); return (uint64_t)ts.tv_sec * 1000000000ull + ts.tv_nsec; }
static uint64_t mono_ns(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return (uint64_t)ts.tv_sec * 1000000000ull + ts.tv_nsec; }
static uint64_t proc_cpu_ns(void) { struct timespec ts; clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &ts); return (uint64_t)ts.tv_sec * 1000000000ull + ts.tv_nsec; }
static uint32_t my_tid(void) { if (!tl_tid) tl_tid = (uint32_t)syscall(SYS_gettid); return tl_tid; }

/* ── реальные функции ──────────────────────────────────────────────────── */
static int (*real_nanosleep)(const struct timespec *, struct timespec *);
static int (*real_clock_nanosleep)(clockid_t, int, const struct timespec *, struct timespec *);
static unsigned (*real_sleep)(unsigned);
static int (*real_usleep)(useconds_t);
static int (*real_mutex_lock)(pthread_mutex_t *);
static int (*real_mutex_trylock)(pthread_mutex_t *);
static int (*real_cond_wait)(pthread_cond_t *, pthread_mutex_t *);
static int (*real_cond_timedwait)(pthread_cond_t *, pthread_mutex_t *, const struct timespec *);
static int (*real_join)(pthread_t, void **);
static int (*real_sem_wait)(sem_t *);
static int (*real_poll)(struct pollfd *, nfds_t, int);
static int (*real_select)(int, fd_set *, fd_set *, fd_set *, struct timeval *);
static int (*real_epoll_wait)(int, struct epoll_event *, int, int);
static ssize_t (*real_read)(int, void *, size_t);
static ssize_t (*real_write)(int, const void *, size_t);
static ssize_t (*real_recv)(int, void *, size_t, int);
static ssize_t (*real_send)(int, const void *, size_t, int);
static int (*real_accept)(int, struct sockaddr *, socklen_t *);
static int (*real_connect)(int, const struct sockaddr *, socklen_t);
static int (*real_cond_clockwait)(pthread_cond_t *, pthread_mutex_t *, clockid_t, const struct timespec *);
static int (*real_rdlock)(pthread_rwlock_t *);
static int (*real_wrlock)(pthread_rwlock_t *);
static int (*real_barrier_wait)(pthread_barrier_t *);
static int (*real_sem_timedwait)(sem_t *, const struct timespec *);
static size_t (*real_fread)(void *, size_t, size_t, FILE *);
static size_t (*real_fwrite)(const void *, size_t, size_t, FILE *);
static int (*real_fflush)(FILE *);
static int (*real_fsync)(int);
static ssize_t (*real_pread)(int, void *, size_t, off_t);
static ssize_t (*real_pwrite)(int, const void *, size_t, off_t);

static void init_real(void) {
#define R(name, sym) if (!real_##name) real_##name = dlsym(RTLD_NEXT, sym)
    R(nanosleep, "nanosleep"); R(clock_nanosleep, "clock_nanosleep"); R(sleep, "sleep"); R(usleep, "usleep");
    R(mutex_lock, "pthread_mutex_lock"); R(mutex_trylock, "pthread_mutex_trylock");
    R(cond_wait, "pthread_cond_wait"); R(cond_timedwait, "pthread_cond_timedwait"); R(join, "pthread_join");
    R(sem_wait, "sem_wait"); R(poll, "poll"); R(select, "select"); R(epoll_wait, "epoll_wait");
    R(read, "read"); R(write, "write"); R(recv, "recv"); R(send, "send"); R(accept, "accept"); R(connect, "connect");
    R(cond_clockwait, "pthread_cond_clockwait"); R(rdlock, "pthread_rwlock_rdlock"); R(wrlock, "pthread_rwlock_wrlock");
    R(barrier_wait, "pthread_barrier_wait"); R(sem_timedwait, "sem_timedwait");
    R(fread, "fread"); R(fwrite, "fwrite"); R(fflush, "fflush"); R(fsync, "fsync"); R(pread, "pread"); R(pwrite, "pwrite");
#undef R
}

/* ── запись событий ─────────────────────────────────────────────────────── */
static uintptr_t get_pc(void *uc) {
    ucontext_t *u = (ucontext_t *)uc;
#if defined(__x86_64__)
    return (uintptr_t)u->uc_mcontext.gregs[REG_RIP];
#elif defined(__aarch64__)
    return (uintptr_t)u->uc_mcontext.pc;
#else
    (void)u; return 0;
#endif
}

static void on_prof(int sig, siginfo_t *si, void *uc) {
    (void)sig;
    if (!g_on || tl_busy) return;
    uint64_t w;
    if (si && si->si_code == SI_QUEUE) {                  /* от потока-сэмплера: вес (нс) передан в si_value */
        w = (uint64_t)(uintptr_t)si->si_value.sival_ptr;
        if (!w) return;
        tl_busy = 1;
    } else {                                              /* запасной режим: тик ядра */
        tl_busy = 1;
        uint64_t cpu = proc_cpu_ns();
        uint64_t prev = atomic_exchange(&g_last_cpu_ns, cpu);
        w = cpu - prev;
        if (w > 1000000000ull || prev == 0) w = (uint64_t)g_interval_us * 1000ull;
    }
    int saved = errno;
    uint32_t i = atomic_fetch_add(&g_n, 1);
    if (i < g_max) {
        Rec *r = &g_rec[i];
        void *tmp[MAXD + 8];
        int n = backtrace(tmp, MAXD + 8);
        uintptr_t pc = get_pc(uc);
        int k = -1;
        for (int j = 0; j < n && j < 10; j++) if ((uintptr_t)tmp[j] == pc) { k = j; break; }
        int d = 0;
        r->pc[d++] = pc;
        if (k >= 0) { for (int j = k + 1; j < n && d < MAXD; j++) r->pc[d++] = (uintptr_t)tmp[j]; }
        else        { for (int j = 2; j < n && d < MAXD; j++) r->pc[d++] = (uintptr_t)tmp[j]; }
        r->t_ns = real_ns(); r->w_ns = w; r->kind = K_CPU; r->tid = my_tid(); r->depth = (uint16_t)d;
    } else atomic_fetch_add(&g_dropped, 1);
    tl_busy = 0;
    errno = saved;
}

/* ── поток-сэмплер ──────────────────────────────────────────────────────── */
#define MAXTH 1024
typedef struct { int tid; int fd; int alive; uint64_t cpu; } Slot;
static Slot g_slots[MAXTH];
static int g_nslots;
static volatile int g_stop, g_samp_done, g_hires;
static pthread_t g_samp;
static uint64_t g_rng = 0x9E3779B97F4A7C15ull;
static uint64_t rnd64(void) { g_rng ^= g_rng << 13; g_rng ^= g_rng >> 7; g_rng ^= g_rng << 17; return g_rng; }
static clockid_t tid_clock(int tid) { return (clockid_t)(((~(unsigned)tid) << 3) | 6u); }   /* per-thread CPU clock */
static uint64_t slot_cpu(int tid) {
    struct timespec ts;
    if (clock_gettime(tid_clock(tid), &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000000000ull + ts.tv_nsec;
}

static void refresh_threads(int self_tid, int dirfd) {
    char buf[4096];
    for (int i = 0; i < g_nslots; i++) g_slots[i].alive = g_slots[i].alive ? -1 : 0;   /* -1: «ещё не видели в этом обходе» */
    lseek(dirfd, 0, SEEK_SET);
    long nread;
    while ((nread = syscall(SYS_getdents64, dirfd, buf, sizeof buf)) > 0) {
        for (long pos = 0; pos < nread;) {
            struct dirent64 *de = (struct dirent64 *)(buf + pos);
            pos += de->d_reclen;
            int tid = atoi(de->d_name);
            if (tid <= 0 || tid == self_tid) continue;
            int found = 0;
            for (int i = 0; i < g_nslots; i++)
                if (g_slots[i].tid == tid) { if (g_slots[i].fd >= 0 || g_slots[i].alive) g_slots[i].alive = 1; found = 1; break; }
            if (!found && g_nslots < MAXTH) {
                char path[64]; snprintf(path, sizeof path, "/proc/self/task/%d/stat", tid);
                Slot *sl = &g_slots[g_nslots++];
                sl->tid = tid; sl->fd = open(path, O_RDONLY | O_CLOEXEC); sl->alive = sl->fd >= 0; sl->cpu = 0;
            }
        }
    }
    for (int i = 0; i < g_nslots; i++)
        if (g_slots[i].alive == -1) { g_slots[i].alive = 0; if (g_slots[i].fd >= 0) { close(g_slots[i].fd); g_slots[i].fd = -1; } }
}

static void *sampler_main(void *arg) {
    (void)arg;
    tl_busy = 1;                                          /* обёртки ожидания и обработчик в этом потоке молчат */
    prctl(PR_SET_TIMERSLACK, 1UL);                        /* точнее будить: по умолчанию слэк 50 мкс */
    sigset_t all; sigfillset(&all); pthread_sigmask(SIG_BLOCK, &all, NULL);
    int self_tid = (int)syscall(SYS_gettid), pid = (int)getpid(), uid = (int)getuid();
    int dirfd = open("/proc/self/task", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    uint64_t prev = mono_ns();
    unsigned tick = 0;
    while (!g_stop) {
        uint64_t iv = (uint64_t)g_interval_us * 1000ull;
        unsigned n = atomic_load(&g_n);                   /* буфер заполняется — редеем сэмплирование (вес остаётся честным) */
        if (n > g_max / 5 * 4) iv *= 16; else if (n > g_max / 2) iv *= 4;
        uint64_t dt = iv / 2 + rnd64() % iv;              /* равномерно [0.5, 1.5) периода: случайная фаза */
        struct timespec ts = { (time_t)(dt / 1000000000ull), (long)(dt % 1000000000ull) };
        syscall(SYS_clock_nanosleep, CLOCK_MONOTONIC, 0, &ts, NULL);
        if (g_stop) break;
        uint64_t now = mono_ns(), L = now - prev;
        prev = now;
        if (dirfd >= 0 && (tick++ & 7) == 0) refresh_threads(self_tid, dirfd);
        for (int i = 0; i < g_nslots; i++) {
            Slot *sl = &g_slots[i];
            if (!sl->alive) continue;
            uint64_t c = slot_cpu(sl->tid);
            if (c) sl->cpu = c;
            char b[160];
            ssize_t m = pread(sl->fd, b, sizeof b - 1, 0);
            if (m <= 0) { sl->alive = 0; continue; }
            b[m] = 0;
            char *rp = strrchr(b, ')');
            if (!rp || rp[1] != ' ' || rp[2] != 'R') continue;      /* спит/ждёт — не сэмплируем */
            siginfo_t info; memset(&info, 0, sizeof info);
            info.si_signo = SIGPROF; info.si_code = SI_QUEUE; info.si_pid = pid; info.si_uid = (uid_t)uid;
            info.si_value.sival_ptr = (void *)(uintptr_t)L;
            syscall(SYS_rt_tgsigqueueinfo, pid, sl->tid, SIGPROF, &info);
        }
    }
    g_samp_done = 1;
    return NULL;
}

/* перед дампом: вес CPU-сэмплов каждого потока нормируем на его реальное CPU-время (часы потока).
 * Это убирает дисперсию суммы и поправку на потоки, ждавшие очереди на CPU (состояние R без выполнения). */
static void rescale_weights(unsigned n) {
    for (int i = 0; i < g_nslots; i++) {
        Slot *sl = &g_slots[i];
        uint64_t c = sl->alive ? slot_cpu(sl->tid) : 0;
        if (c) sl->cpu = c;
        if (!sl->cpu) continue;
        uint64_t sum = 0;
        for (unsigned j = 0; j < n; j++) if (g_rec[j].kind == K_CPU && g_rec[j].tid == (uint32_t)sl->tid) sum += g_rec[j].w_ns;
        if (!sum) continue;
        double f = (double)sl->cpu / (double)sum;
        if (f < 0.25 || f > 4.0) continue;                /* слишком далеко: считаем оценку ненадёжной и не трогаем */
        for (unsigned j = 0; j < n; j++)
            if (g_rec[j].kind == K_CPU && g_rec[j].tid == (uint32_t)sl->tid) g_rec[j].w_ns = (uint64_t)((double)g_rec[j].w_ns * f);
    }
}

__attribute__((noinline)) static void record_wait(int kind, uint64_t dt_ns) {
    if (!g_on || dt_ns < g_wait_min_ns || tl_busy) return;
    tl_busy = 1;
    int saved = errno;
    uint32_t i = atomic_fetch_add(&g_n, 1);
    if (i < g_max) {
        Rec *r = &g_rec[i];
        void *tmp[MAXD + 3];
        int n = backtrace(tmp, MAXD + 3);   /* [0]=record_wait [1]=обёртка [2]=вызывающий код */
        int d = 0;
        for (int j = 2; j < n && d < MAXD; j++) r->pc[d++] = (uintptr_t)tmp[j];
        r->t_ns = real_ns(); r->w_ns = dt_ns; r->kind = (uint16_t)kind; r->tid = my_tid(); r->depth = (uint16_t)d;
    } else atomic_fetch_add(&g_dropped, 1);
    tl_busy = 0;
    errno = saved;
}

/* ── обёртки блокирующих вызовов ────────────────────────────────────────── */
#define TIMED(kind, expr)                                   \
    do {                                                    \
        if (!g_on) return (expr);                           \
        uint64_t t0_ = mono_ns();                           \
        __typeof__(expr) r_ = (expr);                       \
        record_wait(kind, mono_ns() - t0_);                 \
        return r_;                                          \
    } while (0)

int nanosleep(const struct timespec *a, struct timespec *b) { if (!real_nanosleep) init_real(); TIMED(K_SLEEP, real_nanosleep(a, b)); }
int clock_nanosleep(clockid_t c, int f, const struct timespec *a, struct timespec *b) { if (!real_clock_nanosleep) init_real(); TIMED(K_SLEEP, real_clock_nanosleep(c, f, a, b)); }
unsigned int sleep(unsigned int s) { if (!real_sleep) init_real(); TIMED(K_SLEEP, real_sleep(s)); }
int usleep(useconds_t u) { if (!real_usleep) init_real(); TIMED(K_SLEEP, real_usleep(u)); }

int pthread_mutex_lock(pthread_mutex_t *m) {
    if (!real_mutex_lock) init_real();
    if (!g_on) return real_mutex_lock(m);
    if (real_mutex_trylock && real_mutex_trylock(m) == 0) return 0;   /* без конкуренции — не ожидание */
    TIMED(K_LOCK, real_mutex_lock(m));
}
int pthread_cond_wait(pthread_cond_t *c, pthread_mutex_t *m) { if (!real_cond_wait) init_real(); TIMED(K_COND, real_cond_wait(c, m)); }
int pthread_cond_timedwait(pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *t) { if (!real_cond_timedwait) init_real(); TIMED(K_COND, real_cond_timedwait(c, m, t)); }
int pthread_join(pthread_t t, void **rv) { if (!real_join) init_real(); TIMED(K_JOIN, real_join(t, rv)); }
int sem_wait(sem_t *s) { if (!real_sem_wait) init_real(); TIMED(K_SEM, real_sem_wait(s)); }
int poll(struct pollfd *f, nfds_t n, int t) { if (!real_poll) init_real(); TIMED(K_POLL, real_poll(f, n, t)); }
int select(int n, fd_set *r, fd_set *w, fd_set *e, struct timeval *t) { if (!real_select) init_real(); TIMED(K_POLL, real_select(n, r, w, e, t)); }
int epoll_wait(int fd, struct epoll_event *ev, int m, int t) { if (!real_epoll_wait) init_real(); TIMED(K_POLL, real_epoll_wait(fd, ev, m, t)); }
ssize_t read(int fd, void *b, size_t n) { if (!real_read) init_real(); TIMED(K_IO, real_read(fd, b, n)); }
ssize_t write(int fd, const void *b, size_t n) { if (!real_write) init_real(); TIMED(K_IO, real_write(fd, b, n)); }
ssize_t recv(int fd, void *b, size_t n, int f) { if (!real_recv) init_real(); TIMED(K_IO, real_recv(fd, b, n, f)); }
ssize_t send(int fd, const void *b, size_t n, int f) { if (!real_send) init_real(); TIMED(K_IO, real_send(fd, b, n, f)); }
int accept(int fd, struct sockaddr *a, socklen_t *l) { if (!real_accept) init_real(); TIMED(K_IO, real_accept(fd, a, l)); }
int connect(int fd, const struct sockaddr *a, socklen_t l) { if (!real_connect) init_real(); TIMED(K_IO, real_connect(fd, a, l)); }
int pthread_cond_clockwait(pthread_cond_t *c, pthread_mutex_t *m, clockid_t k, const struct timespec *t) { if (!real_cond_clockwait) init_real(); TIMED(K_COND, real_cond_clockwait(c, m, k, t)); }
int pthread_rwlock_rdlock(pthread_rwlock_t *l) { if (!real_rdlock) init_real(); TIMED(K_LOCK, real_rdlock(l)); }
int pthread_rwlock_wrlock(pthread_rwlock_t *l) { if (!real_wrlock) init_real(); TIMED(K_LOCK, real_wrlock(l)); }
int pthread_barrier_wait(pthread_barrier_t *b) { if (!real_barrier_wait) init_real(); TIMED(K_COND, real_barrier_wait(b)); }
int sem_timedwait(sem_t *s, const struct timespec *t) { if (!real_sem_timedwait) init_real(); TIMED(K_SEM, real_sem_timedwait(s, t)); }
/* буферизованный ввод-вывод: через него идёт std::cout/ofstream/fopen — медленный диск или канал виден как ожидание */
size_t fread(void *b, size_t sz, size_t n, FILE *f) { if (!real_fread) init_real(); TIMED(K_IO, real_fread(b, sz, n, f)); }
size_t fwrite(const void *b, size_t sz, size_t n, FILE *f) { if (!real_fwrite) init_real(); TIMED(K_IO, real_fwrite(b, sz, n, f)); }
int fflush(FILE *f) { if (!real_fflush) init_real(); TIMED(K_IO, real_fflush(f)); }
int fsync(int fd) { if (!real_fsync) init_real(); TIMED(K_IO, real_fsync(fd)); }
ssize_t pread(int fd, void *b, size_t n, off_t o) { if (!real_pread) init_real(); TIMED(K_IO, real_pread(fd, b, n, o)); }
ssize_t pwrite(int fd, const void *b, size_t n, off_t o) { if (!real_pwrite) init_real(); TIMED(K_IO, real_pwrite(fd, b, n, o)); }

/* ── память: сэмплирование по байтам + учёт живых блоков ────────────────── */
#ifdef XRAY_ALLOC
extern void *__libc_malloc(size_t);
extern void *__libc_calloc(size_t, size_t);
extern void *__libc_realloc(void *, size_t);
extern void __libc_free(void *);

#define MAXSITE 4096
#define SITE_FRAMES 8
#define TBITS 17
#define CBITS 20
typedef struct { uintptr_t pc[SITE_FRAMES]; int depth; uint64_t hash; int64_t alloc, live, peak; } Site;
typedef struct { uintptr_t p; uint32_t site; uint32_t used; int64_t w; } Ent;
static Site g_sites[MAXSITE];
static int g_nsites;
static Ent *g_tab;
static unsigned char *g_cnt;
static atomic_flag g_lock = ATOMIC_FLAG_INIT;
static volatile int g_alloc_on;
static uint64_t g_alloc_sample = 131072;   /* 1 сэмпл на 128 КиБ аллокаций: цена ≈ 4 мкс на сэмпл (backtrace) */
static int64_t g_live_total, g_peak_total, g_alloc_total;
static __thread uint64_t tl_acc;
static __thread int tl_inhook;
#define LOCK()   do { int sp_ = 0; while (atomic_flag_test_and_set_explicit(&g_lock, memory_order_acquire)) { if (++sp_ > 50) { sched_yield(); sp_ = 0; } } } while (0)
#define UNLOCK() atomic_flag_clear_explicit(&g_lock, memory_order_release)

static int find_site(uintptr_t *pc, int d) {
    uint64_t h = 1469598103934665603ull;
    for (int i = 0; i < d; i++) { h ^= pc[i]; h *= 1099511628211ull; }
    int start = (int)(h % MAXSITE);
    for (int k = 0; k < MAXSITE; k++) {
        int i = (start + k) % MAXSITE;
        if (i >= g_nsites && !g_sites[i].depth) {
            if (g_nsites >= MAXSITE - 1) return -1;
            g_sites[i].hash = h; g_sites[i].depth = d; memcpy(g_sites[i].pc, pc, d * sizeof(uintptr_t));
            g_nsites++;
            return i;
        }
        if (g_sites[i].depth && g_sites[i].hash == h) return i;
    }
    return -1;
}

static void track_alloc(void *p, size_t n) {
    if (!g_alloc_on || tl_inhook || !p) return;
    int64_t w;
    if (n >= g_alloc_sample) w = (int64_t)n;
    else { tl_acc += n; if (tl_acc < g_alloc_sample) return; w = (int64_t)tl_acc; tl_acc = 0; }
    tl_inhook = 1;
    void *tmp[SITE_FRAMES + 3];
    int nb = backtrace(tmp, SITE_FRAMES + 3);          /* [0]=track_alloc [1]=malloc-обёртка [2..]=вызывающие */
    uintptr_t pc[SITE_FRAMES]; int d = 0;
    for (int j = 2; j < nb && d < SITE_FRAMES; j++) pc[d++] = (uintptr_t)tmp[j];
    LOCK();
    int s = d ? find_site(pc, d) : -1;
    if (s >= 0 && g_tab) {
        uintptr_t i = ((uintptr_t)p >> 4) * 11400714819323198485ull >> (64 - TBITS);
        for (int k = 0; k < 64; k++, i = (i + 1) & ((1u << TBITS) - 1)) {
            Ent *e = &g_tab[i];
            if (!e->used || e->used == 2) {
                e->p = (uintptr_t)p; e->site = (uint32_t)s; e->used = 1; e->w = w;
                g_sites[s].alloc += w; g_sites[s].live += w;
                if (g_sites[s].live > g_sites[s].peak) g_sites[s].peak = g_sites[s].live;
                g_alloc_total += w; g_live_total += w;
                if (g_live_total > g_peak_total) g_peak_total = g_live_total;
                __atomic_fetch_add(&g_cnt[((uintptr_t)p >> 4) & ((1u << CBITS) - 1)], 1, __ATOMIC_RELAXED);
                break;
            }
        }
    }
    UNLOCK();
    tl_inhook = 0;
}

static void track_free(void *p) {
    if (!g_alloc_on || !p || !g_cnt) return;
    unsigned ci = ((uintptr_t)p >> 4) & ((1u << CBITS) - 1);
    if (!__atomic_load_n(&g_cnt[ci], __ATOMIC_RELAXED)) return;   /* быстрый путь: этот адрес не отслеживается */
    LOCK();
    uintptr_t i = ((uintptr_t)p >> 4) * 11400714819323198485ull >> (64 - TBITS);
    for (int k = 0; k < 64; k++, i = (i + 1) & ((1u << TBITS) - 1)) {
        Ent *e = &g_tab[i];
        if (!e->used) break;
        if (e->used == 1 && e->p == (uintptr_t)p) {
            g_sites[e->site].live -= e->w; g_live_total -= e->w; e->used = 2;
            __atomic_fetch_sub(&g_cnt[ci], 1, __ATOMIC_RELAXED);
            break;
        }
    }
    UNLOCK();
}

void *malloc(size_t n) { void *p = __libc_malloc(n); if (g_alloc_on) track_alloc(p, n); return p; }
void *calloc(size_t a, size_t b) { void *p = __libc_calloc(a, b); if (g_alloc_on) track_alloc(p, a * b); return p; }
void free(void *p) { if (g_alloc_on) track_free(p); __libc_free(p); }
void *realloc(void *o, size_t n) {
    if (g_alloc_on && o) track_free(o);
    void *p = __libc_realloc(o, n);
    if (g_alloc_on && p) track_alloc(p, n);
    return p;
}
#endif

/* ── запуск/остановка и дамп ────────────────────────────────────────────── */
static int exe_range(struct dl_phdr_info *info, size_t sz, void *data) {
    (void)sz;
    uintptr_t *out = (uintptr_t *)data;       /* [0]=base [1]=lo [2]=hi, только первый объект (сама программа) */
    out[0] = (uintptr_t)info->dlpi_addr;
    uintptr_t lo = (uintptr_t)-1, hi = 0;
    for (int i = 0; i < info->dlpi_phnum; i++) {
        const ElfW(Phdr) *ph = &info->dlpi_phdr[i];
        if (ph->p_type != PT_LOAD) continue;
        uintptr_t a = info->dlpi_addr + ph->p_vaddr, b = a + ph->p_memsz;
        if (a < lo) lo = a;
        if (b > hi) hi = b;
    }
    out[1] = lo; out[2] = hi;
    return 1;
}

static atomic_flag g_done = ATOMIC_FLAG_INIT;

__attribute__((destructor)) static void xray_finish(void) {
    if (!g_active || !g_out) return;
    if (atomic_flag_test_and_set(&g_done)) return;        /* дамп пишется один раз */
    g_on = 0;
#ifdef XRAY_ALLOC
    g_alloc_on = 0;
#endif
    struct itimerval off; memset(&off, 0, sizeof off); setitimer(ITIMER_PROF, &off, NULL);
    if (g_hires) {
        g_stop = 1;
        for (int i = 0; i < 400 && !g_samp_done; i++) { struct timespec w = {0, 50000}; syscall(SYS_clock_nanosleep, CLOCK_MONOTONIC, 0, &w, NULL); }
    }
    uint64_t t_dtor = real_ns();
    if (!g_t_main_end) g_t_main_end = t_dtor;
    FILE *f = fopen(g_out, "w");
    if (!f) return;
    uintptr_t rng[3] = {0, 0, 0};
    dl_iterate_phdr(exe_range, rng);
    unsigned n = atomic_load(&g_n); if (n > g_max) n = g_max;
    if (g_hires && g_samp_done) rescale_weights(n);
    fprintf(f, "H %llu %llu %llu %llu %lx %lx %lx %ld %u %u\n",
            (unsigned long long)g_t_ctor, (unsigned long long)g_t_main_start, (unsigned long long)g_t_main_end,
            (unsigned long long)t_dtor, (unsigned long)rng[0], (unsigned long)rng[1], (unsigned long)rng[2],
            g_interval_us, n, atomic_load(&g_dropped));
    for (unsigned i = 0; i < n; i++) {
        Rec *r = &g_rec[i];
        fprintf(f, "S %llu %llu %u %u %u", (unsigned long long)r->t_ns, (unsigned long long)r->w_ns, r->kind, r->tid, r->depth);
        for (int j = 0; j < r->depth; j++) fprintf(f, " %lx", (unsigned long)r->pc[j]);
        fputc('\n', f);
    }
#ifdef XRAY_ALLOC
    fprintf(f, "G %lld %lld %lld\n", (long long)g_peak_total, (long long)g_live_total, (long long)g_alloc_total);
    for (int i = 0; i < MAXSITE; i++) {
        Site *s = &g_sites[i];
        if (!s->depth) continue;
        fprintf(f, "A %lld %lld %lld %d", (long long)s->alloc, (long long)s->peak, (long long)s->live, s->depth);
        for (int j = 0; j < s->depth; j++) fprintf(f, " %lx", (unsigned long)s->pc[j]);
        fputc('\n', f);
    }
#endif
    fclose(f);
}

/* аварийное завершение (SIGSEGV и т.п.): сохраняем накопленное и даём программе умереть как обычно */
static void on_fatal(int sig) {
    xray_finish();
    signal(sig, SIG_DFL);
    raise(sig);
}

static void xray_start(void) {
    g_out = getenv("XRAY_OUT");
    if (!g_out || getenv("XRAY_ACTIVE")) return;          /* не наш запуск или дочерний процесс */
    setenv("XRAY_ACTIVE", "1", 1);
    g_active = 1;
    const char *v;
    if ((v = getenv("XRAY_INTERVAL_US")) && atol(v) >= 200) g_interval_us = atol(v);
    if ((v = getenv("XRAY_WAIT_MIN_US")) && atol(v) >= 0) g_wait_min_ns = (uint64_t)atol(v) * 1000ull;
    g_rec = mmap(NULL, (size_t)g_max * sizeof(Rec), PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (g_rec == MAP_FAILED) { g_active = 0; return; }
    init_real();
    void *warm[8]; backtrace(warm, 8);                     /* прогрев: чтобы libgcc подгрузилась не в обработчике сигнала */
#ifdef XRAY_ALLOC
    if ((v = getenv("XRAY_ALLOC_SAMPLE")) && atol(v) > 0) g_alloc_sample = (uint64_t)atol(v);
    g_tab = mmap(NULL, sizeof(Ent) << TBITS, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    g_cnt = mmap(NULL, 1u << CBITS, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (g_tab != MAP_FAILED && g_cnt != MAP_FAILED) g_alloc_on = 1; else { g_tab = NULL; g_cnt = NULL; }
#endif
    g_t_ctor = real_ns();
    struct sigaction sa; memset(&sa, 0, sizeof sa);
    sa.sa_sigaction = on_prof; sa.sa_flags = SA_SIGINFO | SA_RESTART; sigemptyset(&sa.sa_mask);
    sigaction(SIGPROF, &sa, NULL);
    { int fatals[] = {SIGSEGV, SIGABRT, SIGFPE, SIGBUS, SIGILL}; struct sigaction fa; memset(&fa, 0, sizeof fa);
      fa.sa_handler = on_fatal; sigemptyset(&fa.sa_mask); fa.sa_flags = SA_NODEFER;
      for (unsigned i = 0; i < sizeof fatals / sizeof *fatals; i++) sigaction(fatals[i], &fa, NULL); }
    g_on = 1;
    const char *mode = getenv("XRAY_SAMPLER");
    if (!mode || strcmp(mode, "tick") != 0) {
        pthread_attr_t at; pthread_attr_init(&at); pthread_attr_setdetachstate(&at, PTHREAD_CREATE_DETACHED);
        if (pthread_create(&g_samp, &at, sampler_main, NULL) == 0) { g_hires = 1; return; }
    }
    struct itimerval it;
    it.it_interval.tv_sec = it.it_value.tv_sec = g_interval_us / 1000000;
    it.it_interval.tv_usec = it.it_value.tv_usec = g_interval_us % 1000000;
    setitimer(ITIMER_PROF, &it, NULL);
}

__attribute__((constructor(101))) static void xray_ctor(void) { xray_start(); }

typedef int (*main_t)(int, char **, char **);
static main_t g_real_main;
static int xray_main(int argc, char **argv, char **envp) {
    g_t_main_start = real_ns();
    int r = g_real_main(argc, argv, envp);
    g_t_main_end = real_ns();
    return r;
}
int __libc_start_main(main_t main, int argc, char **argv, void (*init)(void), void (*fini)(void),
                      void (*rtld_fini)(void), void *stack_end) {
    typedef int (*lsm_t)(main_t, int, char **, void (*)(void), void (*)(void), void (*)(void), void *);
    lsm_t real = (lsm_t)dlsym(RTLD_NEXT, "__libc_start_main");
    g_real_main = main;
    /* конструкторы LD_PRELOAD-библиотек ld.so выполняет ДО _start, поэтому к этому моменту xray_start уже отработал
       и выставил g_active (а XRAY_ACTIVE в окружении уже стоит — проверять его здесь нельзя) */
    return real(g_active ? xray_main : main, argc, argv, init, fini, rtld_fini, stack_end);
}
