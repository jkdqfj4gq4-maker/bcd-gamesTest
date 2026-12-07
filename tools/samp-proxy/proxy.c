/* samp-proxy: stand-in vorbisFile.dll that loads samp.dll from inside the game.
 *
 * gta_sa.exe loads vorbisFile.dll at startup. This DLL is put in its place (the real one is renamed
 * vorbisfile_orig.dll and every export is forwarded to it by the .def file). When the game process
 * starts, DllMain loads samp.dll from the same folder -- the job SA-MP's launcher normally does by
 * injecting it, which doesn't work under this emulator.
 *
 * Loads only when the game was started with the SA-MP launcher's "-c" argument, so plain
 * single-player launches are left alone. Writes samp_proxy.log next to the DLL.
 * Original code. No CRT, only kernel32. */
#include <windows.h>
#include <tlhelp32.h>

static char g_dir[MAX_PATH];

static int is_sep(char c) { return c == ' ' || c == '\t' || c == 0; }

/* true if the command line has the argument `arg` as a whole word */
static int has_arg(const char *cl, const char *arg)
{
    for (; *cl; cl++) {
        const char *a = arg, *p = cl;
        if (cl != GetCommandLineA() && !is_sep(cl[-1])) continue;
        while (*a && *p == *a) { a++; p++; }
        if (!*a && is_sep(*p)) return 1;
    }
    return 0;
}

static int append(char *dst, int n, const char *s)
{
    while (*s && n < MAX_PATH - 1) dst[n++] = *s++;
    dst[n] = 0;
    return n;
}

static void put_num(char *dst, DWORD v)
{
    char t[12]; int i = 0, n = 0;
    do { t[i++] = (char)('0' + v % 10); v /= 10; } while (v);
    while (i) dst[n++] = t[--i];
    dst[n] = 0;
}


static void put_hex(char *dst, DWORD v)
{
    int i;
    dst[0] = '0'; dst[1] = 'x';
    for (i = 0; i < 8; i++) dst[2 + i] = "0123456789abcdef"[(v >> (28 - 4 * i)) & 15];
    dst[10] = 0;
}

static void log_line(const char *a, const char *b)
{
    char path[MAX_PATH], line[600];
    int n = append(path, 0, g_dir);
    append(path, n, "samp_proxy.log");
    n = append(line, 0, a);
    n = append(line, n, b);
    line[n++] = '\r'; line[n++] = '\n';
    HANDLE f = CreateFileA(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
    if (f != INVALID_HANDLE_VALUE) {
        DWORD w;
        WriteFile(f, line, (DWORD)n, &w, 0);
        CloseHandle(f);
    }
}


/* Diagnostics: log the first few access violations in the game (where, what address, and for the
 * known crash at gta_sa.exe 0x534134 also which model the game was asking about). Logging only --
 * it never handles the exception, so the game behaves exactly as before. */
static int g_avs;

static void log_kv(char *line, int *n, const char *key, DWORD v)
{
    *n = append(line, *n, key);
    put_hex(line + *n, v);
    *n += 10;
}


/* Count, per block of 1000 model ids, how many models exist and how many have collision attached
 * (reads the game's model table at 0xA9B0C8; read-only). Run once, at the first crash in 0x534120.. */
static int g_scanned;

static void scan_models(void)
{
    DWORD blk, i;
    char line[300], num[12];
    int n;
    if (g_scanned) return;
    g_scanned = 1;
    for (blk = 0; blk < 20; blk++) {
        DWORD have = 0, col = 0;
        for (i = blk * 1000; i < blk * 1000 + 1000; i++) {
            DWORD *slot = (DWORD *)(0xA9B0C8 + i * 4);
            DWORD rec;
            if (IsBadReadPtr(slot, 4)) continue;
            rec = *slot;
            if (!rec || IsBadReadPtr((void *)rec, 0x18)) continue;
            have++;
            if (*(DWORD *)(rec + 0x14)) col++;
        }
        if (!have) continue;
        n = append(line, 0, "models from ");
        put_num(num, blk * 1000); n = append(line, n, num);
        n = append(line, n, ": records=");
        put_num(num, have); n = append(line, n, num);
        n = append(line, n, " with_collision=");
        put_num(num, col); n = append(line, n, num);
        log_line(line, "");
    }
    n = append(line, 0, "collision ptr of models 3984..3999:");
    for (i = 3984; i < 4000; i++) {
        DWORD *slot = (DWORD *)(0xA9B0C8 + i * 4);
        DWORD rec = IsBadReadPtr(slot, 4) ? 0 : *slot;
        n = append(line, n, " ");
        put_hex(num, (rec && !IsBadReadPtr((void *)rec, 0x18)) ? *(DWORD *)(rec + 0x14) : 0xdeadbeef);
        n = append(line, n, num);
    }
    log_line(line, "");
}


/* Log return-address-looking values from the stack (inside gta_sa.exe or samp.dll), nearest first. */
static void log_stack(DWORD esp)
{
    char line[300], num[12];
    int n, k = 0;
    DWORD i, sb = (DWORD)GetModuleHandleA("samp.dll");
    n = append(line, 0, "samp.dll base=");
    put_hex(num, sb); n = append(line, n, num);
    log_line(line, "");
    n = append(line, 0, "stack:");
    for (i = 0; i < 256 && k < 45; i++) {
        DWORD v;
        if (IsBadReadPtr((void *)(esp + i * 4), 4)) break;
        v = *(DWORD *)(esp + i * 4);
        if ((v >= 0x401000 && v < 0x8e0000) || (sb && v >= sb && v < sb + 0x27e000)) {
            n = append(line, n, " ");
            put_hex(num, v); n = append(line, n, num);
            k++;
            if (k % 15 == 0) { log_line(line, ""); n = append(line, 0, "stack:"); }
        }
    }
    if (k % 15) log_line(line, "");
}


/* Workaround: the game asks for the bounding box of a model whose collision is not loaded yet
 * (gta_sa.exe 0x534134). Give that model an all-zero placeholder collision and retry; the real
 * collision replaces it when the game loads it. */
static DWORD g_dummy_col[64];
static int g_patched, g_filled;

static int try_patch(CONTEXT *c)
{
    char line[200];
    int n;
    if (c->Eip != 0x534134 || c->Eax != 0 || !c->Ecx || IsBadWritePtr((void *)(c->Ecx + 0x14), 4)) return 0;
    if (!g_filled) {
        /* first time: fill every map model's missing collision at once, so there are no more faults
         * (the emulator gives up on a process after 2000 identical faults) */
        DWORD i, filled = 0;
        char fl[80], num[12];
        g_filled = 1;
        for (i = 1000; i < 20000; i++) {
            DWORD *slot = (DWORD *)(0xA9B0C8 + i * 4);
            DWORD rec;
            if (IsBadReadPtr(slot, 4)) continue;
            rec = *slot;
            if (!rec || IsBadWritePtr((void *)(rec + 0x14), 4)) continue;
            if (!*(DWORD *)(rec + 0x14)) { *(DWORD *)(rec + 0x14) = (DWORD)g_dummy_col; filled++; }
        }
        put_num(num, filled);
        n = append(fl, 0, "filled null collisions for models: ");
        append(fl, n, num);
        log_line(fl, "");
    }
    *(DWORD *)(c->Ecx + 0x14) = (DWORD)g_dummy_col;
    c->Eax = (DWORD)g_dummy_col;
    if (g_patched < 6 && !IsBadReadPtr((void *)(c->Esi + 0x20), 4)) {
        n = append(line, 0, "patched null collision, model_id=");
        put_hex(line + n, (DWORD)*(unsigned short *)(c->Esi + 0x22)); n += 10;
        log_line(line, "");
    }
    g_patched++;
    return 1;
}

static LONG CALLBACK av_logger(PEXCEPTION_POINTERS ep)
{
    char line[300];
    int n;
    CONTEXT *c = ep->ContextRecord;
    if (ep->ExceptionRecord->ExceptionCode != EXCEPTION_ACCESS_VIOLATION) return EXCEPTION_CONTINUE_SEARCH;
    if (try_patch(c)) return EXCEPTION_CONTINUE_EXECUTION;
    if (g_avs >= 40) return EXCEPTION_CONTINUE_SEARCH;
    g_avs++;
    n = append(line, 0, "UNHANDLED AV:");
    log_kv(line, &n, " eip=", c->Eip);
    log_kv(line, &n, " rw=", (DWORD)ep->ExceptionRecord->ExceptionInformation[0]);
    log_kv(line, &n, " addr=", (DWORD)ep->ExceptionRecord->ExceptionInformation[1]);
    log_kv(line, &n, " eax=", c->Eax);
    log_kv(line, &n, " ecx=", c->Ecx);
    log_kv(line, &n, " esi=", c->Esi);
    log_line(line, "");
    if (g_avs <= 8) log_stack(c->Esp);
    return EXCEPTION_CONTINUE_SEARCH;
}


/* Timeline: once a second (for 3 minutes) log how many game models have collision attached.
 * Runs in single-player too, so the two timelines can be compared. Read-only. */
static void count_models(DWORD *low_col, DWORD *high_rec, DWORD *high_col, DWORD *real)
{
    DWORD i;
    *low_col = *high_rec = *high_col = *real = 0;
    for (i = 0; i < 20000; i++) {
        DWORD *slot = (DWORD *)(0xA9B0C8 + i * 4);
        DWORD rec;
        if (IsBadReadPtr(slot, 4)) continue;
        rec = *slot;
        if (!rec || IsBadReadPtr((void *)rec, 0x18)) continue;
        if (i < 1000) { if (*(DWORD *)(rec + 0x14)) (*low_col)++; }
        else {
            DWORD col = *(DWORD *)(rec + 0x14);
            (*high_rec)++;
            if (col) (*high_col)++;
            if (col && col != (DWORD)g_dummy_col) (*real)++;
        }
    }
}


static DWORD g_main_tid;
static int g_mp;

/* Where is the game's main thread right now? (briefly suspend it and read its registers) */
static void sample_main(DWORD t)
{
    HANDLE h;
    CONTEXT cx;
    DWORD i;
    char line[300];
    int n;
    DWORD *p = (DWORD *)&cx;
    for (i = 0; i < sizeof(cx) / 4; i++) p[i] = 0;
    h = OpenThread(THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT, FALSE, g_main_tid);
    if (!h) { log_line("sample: OpenThread failed", ""); return; }
    if (SuspendThread(h) == (DWORD)-1) { log_line("sample: SuspendThread failed", ""); CloseHandle(h); return; }
    cx.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER;
    if (GetThreadContext(h, &cx)) {
        n = append(line, 0, "main thread:");
        log_kv(line, &n, " eip=", cx.Eip);
        log_kv(line, &n, " esp=", cx.Esp);
        log_kv(line, &n, " eax=", cx.Eax);
        log_kv(line, &n, " ecx=", cx.Ecx);
        log_kv(line, &n, " esi=", cx.Esi);
        log_line(line, "");
        log_stack(cx.Esp);
    } else {
        log_line("sample: GetThreadContext failed", "");
    }
    ResumeThread(h);
    CloseHandle(h);
}


static DWORD count_sized(void)
{
    DWORD i, k = 0;
    for (i = 0; i < 26316; i++) {
        DWORD *e = (DWORD *)(0x8e4cc0 + i * 20);
        if (IsBadReadPtr(e, 20)) break;
        if (e[3]) k++;
    }
    return k;
}

static void dump_words(const char *name, DWORD addr, int count)
{
    char line[300], num[12];
    int n, i;
    n = append(line, 0, name);
    put_hex(num, addr); n = append(line, n, num);
    n = append(line, n, ":");
    for (i = 0; i < count; i++) {
        n = append(line, n, " ");
        if (IsBadReadPtr((void *)(addr + i * 4), 4)) { n = append(line, n, "unreadable"); break; }
        put_hex(num, *(DWORD *)(addr + i * 4));
        n = append(line, n, num);
    }
    log_line(line, "");
}

/* The game's disk-read channels and streaming buffers (gta_sa.exe 1.0 layout; read-only). */
static void dump_stream(void)
{
    DWORD ch = 0;
    if (!IsBadReadPtr((void *)0x8e3ffc, 4)) ch = *(DWORD *)0x8e3ffc;
    dump_words("stream state @", 0x8e3fe0, 8);
    dump_words("stream buffers @", 0x8e4ca0, 8);
    dump_words("loading channels @", 0x8e4a60, 28);
    if (ch) {
        dump_words("cdstream ch0 @", ch, 12);
        dump_words("cdstream ch1 @", ch + 0x30, 12);
    }
}


/* The game's streaming table (20-byte entries at 0x8E4CC0: +8 position, +C size in sectors, +10 state).
 * Dump the entry the stuck read belongs to, and count entries with absurd sizes. */
static void dump_streaminfo(void)
{
    DWORD i, big = 0, nonzero = 0, shown = 0, base = 0x8e4cc0, op = 0;
    char line[300], num[12];
    int n;
    if (!IsBadReadPtr((void *)0x40e1f9, 4)) op = *(DWORD *)0x40e1f9;
    dump_words("code operand (stock 0x8e4ccc) @", 0x40e1f9, 1);
    if (op >= 0x10000 && op < 0x7ff00000) base = op - 0xc;
    n = append(line, 0, "streaming table base used: ");
    put_hex(num, base); append(line, n, num);
    log_line(line, "");
    dump_words("streaminfo[20261] @", base + 20261 * 20, 5);
    dump_words("streaminfo[400] @", base + 400 * 20, 5);
    dump_words("streaminfo[3991] @", base + 3991 * 20, 5);
    for (i = 0; i < 26316; i++) {
        DWORD *e = (DWORD *)(base + i * 20);
        if (IsBadReadPtr(e, 20)) break;
        if (e[3]) nonzero++;
        if (e[3] > 0x4000) {
            big++;
            if (shown < 6) {
                shown++;
                n = append(line, 0, "big entry id=");
                put_num(num, i); n = append(line, n, num);
                n = append(line, n, " pos=");
                put_hex(num, e[2]); n = append(line, n, num);
                n = append(line, n, " size=");
                put_hex(num, e[3]); append(line, n, num);
                log_line(line, "");
            }
        }
    }
    n = append(line, 0, "entries with size: ");
    put_num(num, nonzero); n = append(line, n, num);
    n = append(line, n, ", size > 0x4000 sectors: ");
    put_num(num, big); append(line, n, num);
    log_line(line, "");
}

/* Which streaming entries have a size (per block of 1000 ids), and the game's registered .img list
 * (gta_sa.exe 1.0: 8 entries of 48 bytes at 0x8E48D8, name first). Read-only. */
static void dump_dirs(void)
{
    DWORD b, i, k, first = 0xffffffff, last = 0;
    char line[300], num[12];
    int n, j;
    n = append(line, 0, "sized per 1000 ids:");
    for (b = 0; b < 27; b++) {
        k = 0;
        for (i = b * 1000; i < b * 1000 + 1000 && i < 26316; i++) {
            DWORD *e = (DWORD *)(0x8e4cc0 + i * 20);
            if (IsBadReadPtr(e, 20)) break;
            if (e[3]) { k++; if (i < first) first = i; if (i > last) last = i; }
        }
        if (k) { n = append(line, n, " "); put_num(num, b); n = append(line, n, num); n = append(line, n, ":"); put_num(num, k); n = append(line, n, num); }
    }
    log_line(line, "");
    n = append(line, 0, "first sized id=");
    put_num(num, first); n = append(line, n, num);
    n = append(line, n, " last=");
    put_num(num, last); append(line, n, num);
    log_line(line, "");
    for (j = 0; j < 8; j++) {
        char *p = (char *)(0x8e48d8 + j * 48);
        char nm[41];
        int q;
        if (IsBadReadPtr(p, 48)) break;
        for (q = 0; q < 40 && p[q] >= 32 && p[q] < 127; q++) nm[q] = p[q];
        nm[q] = 0;
        n = append(line, 0, "img slot ");
        put_num(num, j); n = append(line, n, num);
        n = append(line, n, ": ");
        n = append(line, n, nm);
        n = append(line, n, " handle=");
        put_hex(num, *(DWORD *)(p + 40)); append(line, n, num);
        log_line(line, "");
    }
}

static DWORD WINAPI iplwatch(LPVOID arg)
{
    /* the game's tables: 0xBC4090 (24-byte records), 0xBC4094 (52-byte records), count 0xBC40B8, store 0x8E3FB0 */
    DWORD t, v[4], p[4] = {1, 1, 1, 1};
    static const DWORD addr[4] = {0xbc4090, 0xbc4094, 0xbc40b8, 0x8e3fb0};
    char line[160], num[12];
    int i, n;
    (void)arg;
    for (t = 0; t < 40000; t++) {
        int ch = 0;
        for (i = 0; i < 4; i++) {
            v[i] = IsBadReadPtr((void *)addr[i], 4) ? 0xdeadbeef : *(volatile DWORD *)addr[i];
            if (v[i] != p[i]) ch = 1;
        }
        if (ch) {
            n = append(line, 0, "iplwatch t=");
            put_num(num, t * 5); n = append(line, n, num);
            for (i = 0; i < 4; i++) {
                n = append(line, n, i ? " " : "ms ");
                put_hex(num, addr[i]); n = append(line, n, num);
                n = append(line, n, "=");
                put_hex(num, v[i]); n = append(line, n, num);
                p[i] = v[i];
            }
            log_line(line, "");
        }
        Sleep(5);
    }
    return 0;
}

static DWORD WINAPI monitor(LPVOID arg)
{
    DWORD t, a, b, c, r, z, pa = 0xffffffff, pb = 0xffffffff, pc = 0xffffffff, pr = 0xffffffff, pz = 0xffffffff;
    char line[200], num[12];
    int n;
    (void)arg;
    for (t = 0; t < 180; t++) {
        count_models(&a, &b, &c, &r);
        z = count_sized();
        if (a != pa || b != pb || c != pc || r != pr || z != pz || t % 10 == 0) {
            n = append(line, 0, "t=");
            put_num(num, t); n = append(line, n, num);
            n = append(line, n, "s ids<1000 with_col=");
            put_num(num, a); n = append(line, n, num);
            n = append(line, n, "  ids>=1000 records=");
            put_num(num, b); n = append(line, n, num);
            n = append(line, n, " with_col=");
            put_num(num, c); n = append(line, n, num);
            n = append(line, n, " real_col=");
            put_num(num, r); n = append(line, n, num);
            n = append(line, n, " sized_streaming_entries=");
            put_num(num, z); n = append(line, n, num);
            log_line(line, "");
            pa = a; pb = b; pc = c; pr = r; pz = z;
        }
        if (t == 15 && g_mp) { dump_stream(); dump_streaminfo(); dump_dirs(); }
        if (t == 70 && !g_mp) dump_dirs();
        Sleep(1000);
    }
    return 0;
}

/* Fix attempt: in the SA-MP run the game's .img list lacks MODELS\GTA3.IMG and GTA_INT.IMG (single-player
 * has them in slots 0 and 1), so their directories are never read. Once PLAYER.IMG is in the list (the
 * gta.dat IMG lines are done, IDE loading and the directory read still to come), add both ourselves with
 * the game's own CStreaming::AddImageToList (gta_sa.exe 1.0, 0x407610, cdecl: name, bNotPlayerImg). */
static int img_has(const char *want)
{
    int j, q, w, wl = 0;
    while (want[wl]) wl++;
    for (j = 0; j < 8; j++) {
        char *p = (char *)(0x8e48d8 + j * 48);
        if (IsBadReadPtr(p, 48)) return 0;
        for (q = 0; q + wl <= 40; q++) {
            for (w = 0; w < wl; w++) {
                char c = p[q + w];
                if (c >= 'a' && c <= 'z') c -= 32;
                if (c != want[w]) break;
            }
            if (w == wl) return 1;
        }
    }
    return 0;
}

typedef int (__cdecl *add_img_fn)(const char *, int);

/* slot number of the image whose name contains `want` in the game's image list, or -1 */
static int img_index(const char *want)
{
    int j, q, w, wl = 0;
    while (want[wl]) wl++;
    for (j = 0; j < 8; j++) {
        char *p = (char *)(0x8e48d8 + j * 48);
        if (IsBadReadPtr(p, 48)) return -1;
        for (q = 0; q + wl <= 40; q++) {
            for (w = 0; w < wl; w++) {
                char c = p[q + w];
                if (c >= 'a' && c <= 'z') c -= 32;
                if (c != want[w]) break;
            }
            if (w == wl) return j;
        }
    }
    return -1;
}

typedef void (__cdecl *load_dir_fn)(const char *, int);

/* the game's own directory reader (gta_sa.exe 1.0 0x5B6170) -- only called if its first bytes match */
static void load_dir(const char *name)
{
    static const unsigned char sig[7] = { 0x83, 0xec, 0x3c, 0x8b, 0x44, 0x24, 0x40 };
    char line[200], num[12];
    int n, i, slot = img_index(name);
    if (slot < 0) { log_line("fixer: LoadCdDirectory skipped, image not in list: ", name); return; }
    if (IsBadReadPtr((void *)0x5b6170, 7)) return;
    for (i = 0; i < 7; i++)
        if (((unsigned char *)0x5b6170)[i] != sig[i]) { log_line("fixer: 0x5B6170 is not the directory reader, skipped", ""); return; }
    ((load_dir_fn)0x5b6170)(name, slot);
    n = append(line, 0, "fixer: directory read for ");
    n = append(line, n, name);
    n = append(line, n, " slot ");
    put_num(num, (DWORD)slot); n = append(line, n, num);
    n = append(line, n, ", sized entries now ");
    put_num(num, count_sized()); n = append(line, n, num);
    n = append(line, n, ", stream buffer size var ");
    put_hex(num, *(DWORD *)0x8e4ca8); append(line, n, num);
    log_line(line, "");
}

static HANDLE g_hold_h;
static volatile LONG g_hold;

static void hold_release(void)
{
    if (__sync_lock_test_and_set(&g_hold, 0)) {
        ResumeThread(g_hold_h);
        CloseHandle(g_hold_h);
        log_line("fixer: main thread released", "");
    }
}

static DWORD WINAPI hold_guard(LPVOID arg)
{
    (void)arg;
    Sleep(3000);
    if (g_hold) log_line("fixer: hold guard fired (fixer took over 3 s)", "");
    hold_release();
    return 0;
}

static void hold_take(void)
{
    HANDLE h, snap;
    THREADENTRY32 te;
    DWORD tid = 0, me = GetCurrentThreadId(), pid = GetCurrentProcessId();
    char line[120], num[12];
    int n;
    snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
    if (snap != INVALID_HANDLE_VALUE) {
        te.dwSize = sizeof te;
        if (Thread32First(snap, &te)) do {
            if (te.th32OwnerProcessID == pid && te.th32ThreadID != me && (!tid || te.th32ThreadID < tid)) tid = te.th32ThreadID;
        } while (Thread32Next(snap, &te));
        CloseHandle(snap);
    }
    if (!tid) { log_line("fixer: no thread found to hold", ""); return; }
    n = append(line, 0, "fixer: holding lowest thread id ");
    put_hex(num, tid); append(line, n, num);
    log_line(line, "");
    h = OpenThread(THREAD_SUSPEND_RESUME, FALSE, tid);
    if (!h) { log_line("fixer: cannot open that thread", ""); return; }
    if (SuspendThread(h) == (DWORD)-1) { CloseHandle(h); log_line("fixer: cannot suspend the main thread", ""); return; }
    g_hold_h = h;
    g_hold = 1;
    log_line("fixer: main thread held while the images are added and read", "");
    { HANDLE gt = CreateThread(0, 0, hold_guard, 0, 0, 0); if (gt) CloseHandle(gt); }
}

static DWORD WINAPI fixer(LPVOID arg)
{
    DWORD t;
    char line[200], num[12];
    int n, r;
    (void)arg;
    for (t = 0; t < 30000; t++) {
        Sleep(2);
        if (!img_has("PLAYER.IMG")) continue;
        if (img_has("GTA3.IMG")) { log_line("fixer: GTA3.IMG already in list", ""); return 0; }
        hold_take();
        n = append(line, 0, "fixer: bytes at 0x407610:");
        { int i; for (i = 0; i < 8; i++) { n = append(line, n, " "); put_num(num, *(unsigned char *)(0x407610 + i)); n = append(line, n, num); } }
        log_line(line, "");
        r = ((add_img_fn)0x407610)("MODELS\\GTA3.IMG", 1);
        n = append(line, 0, "fixer: added GTA3.IMG, returned ");
        put_num(num, (DWORD)r); append(line, n, num);
        log_line(line, "");
        r = ((add_img_fn)0x407610)("MODELS\\GTA_INT.IMG", 1);
        n = append(line, 0, "fixer: added GTA_INT.IMG, returned ");
        put_num(num, (DWORD)r); append(line, n, num);
        log_line(line, "");
        load_dir("MODELS\\GTA3.IMG");
        load_dir("MODELS\\GTA_INT.IMG");
        hold_release();
        return 0;
    }
    log_line("fixer: gave up waiting for PLAYER.IMG", "");
    return 0;
}

/* Grow the streaming buffers when a streaming entry (size in sectors, table entry +0xC) does not fit.
 * gta_sa.exe 1.0: ms_streamingBufferSize (sectors) at 0x8E4CA8, ms_pStreamingBuffer[2] at 0x8E4CAC/0x8E4CB0. */
static DWORD WINAPI bufgrow(LPVOID arg)
{
    DWORD t, grown = 0, tries = 0;
    char line[300], num[12];
    int n;
    (void)arg;
    for (t = 0; t < 900 && grown < 8 && tries < 8; t++) {
        DWORD base = 0x8e4cc0, op = 0, i, max = 0, maxid = 0, cur, need, bytes, want;
        BYTE *buf;
        Sleep(200);
        if (!IsBadReadPtr((void *)0x40e1f9, 4)) op = *(DWORD *)0x40e1f9;
        if (op >= 0x10000 && op < 0x7ff00000) base = op - 0xc;
        if (IsBadReadPtr((void *)base, 26316 * 20) || IsBadWritePtr((void *)0x8e4ca8, 12)) continue;
        cur = (*(DWORD *)0x8e4cb0 - *(DWORD *)0x8e4cac) / 2048;   /* really allocated */
        want = *(DWORD *)0x8e4ca8;   /* what the game believes */
        if (!cur || !*(DWORD *)0x8e4cac) continue;
        for (i = 0; i < 26316; i++) {
            DWORD sz = *(DWORD *)(base + i * 20 + 12);
            if (sz > max && sz <= 0x4000) { max = sz; maxid = i; }
        }
        if (want > max && want <= 0x4000) max = want;
        need = (max + 0xf) & ~0xfu;
        if (need <= cur) continue;
        tries++;
        bytes = need * 2048 * 2;
        buf = (BYTE *)VirtualAlloc(0, bytes, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
        n = append(line, 0, "bufgrow: largest entry id=");
        put_num(num, maxid); n = append(line, n, num);
        n = append(line, n, " sectors=");
        put_hex(num, max); n = append(line, n, num);
        n = append(line, n, " buffer was ");
        put_hex(num, cur); n = append(line, n, num);
        n = append(line, n, " new ");
        put_hex(num, need); n = append(line, n, num);
        n = append(line, n, buf ? " new buffer at " : " ALLOC FAILED");
        if (buf) { put_hex(num, (DWORD)buf); n = append(line, n, num); }
        log_line(line, "");
        if (!buf) continue;
        *(DWORD *)0x8e4cac = (DWORD)buf;
        *(DWORD *)0x8e4cb0 = (DWORD)buf + need * 2048;
        *(DWORD *)0x8e4ca8 = need;
        grown++;
    }
    log_line("bufgrow: done", "");
    return 0;
}


/* Find the stuck read's arguments: suspend each thread only long enough to copy what we need (no API calls
 * that could take a lock while it is suspended), resume it, then log. */
static DWORD WINAPI readprobe(LPVOID arg)
{
    DWORD round, pid = GetCurrentProcessId(), me = GetCurrentThreadId();
    (void)arg;
    for (round = 0; round < 3; round++) {
        HANDLE snap;
        THREADENTRY32 te;
        Sleep(round == 0 ? 15000 : 5000);
        snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
        if (snap == INVALID_HANDLE_VALUE) { log_line("readprobe: no thread snapshot", ""); continue; }
        te.dwSize = sizeof(te);
        if (Thread32First(snap, &te)) do {
            HANDLE h;
            CONTEXT cx;
            DWORD i, k, *q = (DWORD *)&cx, b0, b1, found = 0, hit[8];
            char line[300], num[12];
            int n;
            if (te.th32OwnerProcessID != pid || te.th32ThreadID == me) continue;
            h = OpenThread(THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT, FALSE, te.th32ThreadID);
            if (!h) continue;
            for (i = 0; i < sizeof(cx) / 4; i++) q[i] = 0;
            cx.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER;
            b0 = IsBadReadPtr((void *)0x8e4cac, 8) ? 0 : *(DWORD *)0x8e4cac;
            b1 = IsBadReadPtr((void *)0x8e4cac, 8) ? 0 : *(DWORD *)0x8e4cb0;
            if (SuspendThread(h) != (DWORD)-1) {
                if (GetThreadContext(h, &cx)) {
                    for (i = 1; i < 2048 && !found; i++) {
                        DWORD *s = (DWORD *)(cx.Esp + i * 4);
                        if (IsBadReadPtr(s - 1, 24)) break;
                        if (b0 && (s[0] == b0 || s[0] == b1)) {
                            found = 1;
                            hit[0] = cx.Eip; hit[1] = i; hit[2] = s[-1]; hit[3] = s[0];
                            hit[4] = s[1]; hit[5] = s[2]; hit[6] = s[3]; hit[7] = s[4];
                        }
                    }
                }
                ResumeThread(h);
            }
            CloseHandle(h);
            if (found) {
                n = append(line, 0, "readprobe: tid=");
                put_num(num, te.th32ThreadID); n = append(line, n, num);
                log_kv(line, &n, " eip=", hit[0]);
                n = append(line, n, " stack+");
                put_num(num, hit[1]); n = append(line, n, num);
                n = append(line, n, ":");
                for (k = 2; k < 8; k++) { n = append(line, n, " "); put_hex(num, hit[k]); n = append(line, n, num); }
                log_line(line, "");
            }
        } while (Thread32Next(snap, &te));
        CloseHandle(snap);
        log_line("readprobe: round done", "");
    }
    return 0;
}


static DWORD WINAPI chanwatch(LPVOID arg)
{
    DWORD t, last[7] = {1, 2, 3, 4, 5, 6, 7}, lines = 0;
    (void)arg;
    for (t = 0; t < 3000 && lines < 80; t++) {
        DWORD ch, v[7], k, same = 1, id;
        char line[300], num[12];
        int n;
        Sleep(20);
        if (IsBadReadPtr((void *)0x8e3ffc, 4) || IsBadReadPtr((void *)0x8e4a60, 4) || IsBadReadPtr((void *)0x8e4ca8, 4)) continue;
        ch = *(DWORD *)0x8e3ffc;
        if (!ch || IsBadReadPtr((void *)ch, 0x30)) continue;
        for (k = 0; k < 5; k++) v[k] = *(DWORD *)(ch + k * 4);
        v[5] = *(DWORD *)0x8e4a60;
        v[6] = *(DWORD *)0x8e4ca8;
        for (k = 0; k < 7; k++) if (v[k] != last[k]) same = 0;
        if (same) continue;
        for (k = 0; k < 7; k++) last[k] = v[k];
        lines++;
        n = append(line, 0, "chan0 t=");
        put_num(num, t * 20); n = append(line, n, num);
        n = append(line, n, "ms ofs=");
        put_hex(num, v[0]); n = append(line, n, num);
        n = append(line, n, " sectors=");
        put_hex(num, v[1]); n = append(line, n, num);
        n = append(line, n, " buf=");
        put_hex(num, v[2]); n = append(line, n, num);
        n = append(line, n, " flags=");
        put_hex(num, v[3]); n = append(line, n, num);
        n = append(line, n, " status=");
        put_hex(num, v[4]); n = append(line, n, num);
        n = append(line, n, " first_id=");
        put_hex(num, v[5]); n = append(line, n, num);
        n = append(line, n, " bufsize_var=");
        put_hex(num, v[6]); n = append(line, n, num);
        id = v[5];
        if (id < 26316) {
            DWORD *e = (DWORD *)(0x8e4cc0 + id * 20);
            if (!IsBadReadPtr(e, 20)) {
                n = append(line, n, " | entry w1=");
                put_hex(num, e[1]); n = append(line, n, num);
                n = append(line, n, " pos=");
                put_hex(num, e[2]); n = append(line, n, num);
                n = append(line, n, " size=");
                put_hex(num, e[3]); n = append(line, n, num);
                n = append(line, n, " state=");
                put_hex(num, e[4]); n = append(line, n, num);
            }
        }
        log_line(line, "");
    }
    log_line("chanwatch: done", "");
    return 0;
}


#include <tlhelp32.h>

static int sw_hex(char *line, int n, const char *label, DWORD v)
{
    char num[12];
    n = append(line, n, label);
    put_hex(num, v);
    return append(line, n, num);
}

static void sw_code(DWORD addr)
{
    char line[300];
    int n, k;
    n = sw_hex(line, 0, "stackwatch code @", addr);
    n = append(line, n, ":");
    if (IsBadReadPtr((void *)addr, 32)) { n = append(line, n, " unreadable"); log_line(line, ""); return; }
    for (k = 0; k < 8; k++) n = sw_hex(line, n, " ", *(DWORD *)(addr + k * 4));
    log_line(line, "");
}

static void sw_threads(DWORD round)
{
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
    THREADENTRY32 te;
    DWORD me = GetCurrentThreadId(), pid = GetCurrentProcessId();
    if (snap == INVALID_HANDLE_VALUE) { log_line("stackwatch: no thread snapshot", ""); return; }
    te.dwSize = sizeof te;
    if (Thread32First(snap, &te)) do {
        HANDLE h;
        CONTEXT cx;
        DWORD stk[512], got = 0, k, eip = 0, esp = 0, ebp = 0, shown = 0;
        char line[1500], num[12];
        int n, ok = 0;
        if (te.th32OwnerProcessID != pid || te.th32ThreadID == me) continue;
        h = OpenThread(THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT, FALSE, te.th32ThreadID);
        if (!h) continue;
        if (SuspendThread(h) != (DWORD)-1) {
            cx.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER;
            if (GetThreadContext(h, &cx)) {
                eip = cx.Eip; esp = cx.Esp; ebp = cx.Ebp; ok = 1;
                if (!IsBadReadPtr((void *)esp, 16)) {
                    for (k = 0; k < 512; k++) {
                        if (IsBadReadPtr((void *)(esp + k * 4), 4)) break;
                        stk[k] = *(DWORD *)(esp + k * 4);
                    }
                    got = k;
                }
            }
            ResumeThread(h);
        }
        CloseHandle(h);
        if (!ok) continue;
        n = append(line, 0, "stackwatch round ");
        put_num(num, round); n = append(line, n, num);
        n = sw_hex(line, n, " tid=", te.th32ThreadID);
        n = sw_hex(line, n, " eip=", eip);
        n = sw_hex(line, n, " esp=", esp);
        n = sw_hex(line, n, " ebp=", ebp);
        n = append(line, n, " | calls on stack (ret->callee):");
        for (k = 0; k < got && shown < 22; k++) {
            DWORD v = stk[k];
            if (v < 0x401006 || v > 0x860000 || IsBadReadPtr((void *)(v - 6), 6)) continue;
            if (*(unsigned char *)(v - 5) == 0xE8) {
                n = sw_hex(line, n, " ", v);
                n = sw_hex(line, n, "->", v + *(DWORD *)(v - 4));
                shown++;
            } else if (*(unsigned char *)(v - 6) == 0xFF && *(unsigned char *)(v - 5) == 0x15) {
                n = sw_hex(line, n, " ", v);
                n = sw_hex(line, n, "->[", *(DWORD *)(v - 4));
                n = append(line, n, "]");
                shown++;
            }
        }
        log_line(line, "");
    } while (Thread32Next(snap, &te));
    CloseHandle(snap);
}

static DWORD WINAPI stackwatch(LPVOID arg)
{
    (void)arg;
    Sleep(14000);
    sw_code(0x4087E0); sw_code(0x407480); sw_code(0x40E170); sw_code(0x406A20);
    sw_threads(1);
    Sleep(6000);
    sw_threads(2);
    Sleep(10000);
    sw_threads(3);
    log_line("stackwatch: done", "");
    return 0;
}


static void hw_follow(DWORD fn)
{
    char line[300];
    int n, k;
    DWORD tgt;
    MEMORY_BASIC_INFORMATION mbi;
    n = sw_hex(line, 0, "hookwatch fn ", fn);
    if (IsBadReadPtr((void *)fn, 5) || *(unsigned char *)fn != 0xE9) {
        n = append(line, n, " does not start with a jmp");
        log_line(line, "");
        return;
    }
    tgt = fn + 5 + *(DWORD *)(fn + 1);
    n = sw_hex(line, n, " jumps to ", tgt);
    log_line(line, "");
    if (VirtualQuery((void *)tgt, &mbi, sizeof mbi)) {
        n = sw_hex(line, 0, "hookwatch region of target: allocbase=", (DWORD)mbi.AllocationBase);
        n = sw_hex(line, n, " base=", (DWORD)mbi.BaseAddress);
        n = sw_hex(line, n, " size=", (DWORD)mbi.RegionSize);
        n = sw_hex(line, n, " protect=", (DWORD)mbi.Protect);
        n = sw_hex(line, n, " type=", (DWORD)mbi.Type);
        log_line(line, "");
    }
    for (k = 0; k < 6; k++) sw_code(tgt + k * 32);
}

static void hw_modules(void)
{
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, GetCurrentProcessId());
    MODULEENTRY32 me;
    if (snap == INVALID_HANDLE_VALUE) { log_line("hookwatch: no module snapshot", ""); return; }
    me.dwSize = sizeof me;
    if (Module32First(snap, &me)) do {
        char line[400];
        int n = append(line, 0, "hookwatch module ");
        n = append(line, n, me.szModule);
        n = sw_hex(line, n, " base=", (DWORD)me.modBaseAddr);
        n = sw_hex(line, n, " size=", me.modBaseSize);
        log_line(line, "");
    } while (Module32Next(snap, &me));
    CloseHandle(snap);
}

static DWORD WINAPI hookwatch(LPVOID arg)
{
    (void)arg;
    Sleep(13000);
    hw_modules();
    hw_follow(0x406A20);
    hw_follow(0x407480);
    log_line("hookwatch: done", "");
    return 0;
}


static DWORD WINAPI repair(LPVOID arg)
{
    DWORD t, fixed = 0;
    (void)arg;
    for (t = 0; t < 6000 && fixed < 40; t++) {
        DWORD ch;
        Sleep(10);
        for (ch = 0; ch < 2; ch++) {
            DWORD *r = (DWORD *)(0x8e4a60 + ch * 0x98);
            DWORD bufmax, k, sum = 0, first_ofs = 0, ok = 1, oldofs, oldsec;
            char line[300], num[12];
            int n;
            if (IsBadReadPtr(r, 0x98) || IsBadReadPtr((void *)0x8e4ca8, 4)) continue;
            bufmax = *(DWORD *)0x8e4ca8;
            if (bufmax == 0 || bufmax > 0x100000 || r[0x23] <= bufmax) continue;
            for (k = 0; k < 16 && r[k] != 0xffffffff; k++) {
                DWORD id = r[k], ent, img, size;
                if (id >= 26316) { ok = 0; break; }
                ent = 0x8e4cc0 + id * 20;
                if (IsBadReadPtr((void *)ent, 20)) { ok = 0; break; }
                size = *(DWORD *)(ent + 0xC);
                img = *(unsigned char *)(ent + 7);
                if (!size || img >= 8 || IsBadReadPtr((void *)(0x8e4904 + img * 48), 4)) { ok = 0; break; }
                if (k == 0) first_ofs = *(DWORD *)(0x8e4904 + img * 48) + *(DWORD *)(ent + 8);
                sum += size;
            }
            if (!ok || k == 0 || sum == 0 || sum > bufmax) continue;
            oldofs = r[0x22]; oldsec = r[0x23];
            r[0x23] = sum;
            r[0x22] = first_ofs;
            fixed++;
            n = append(line, 0, "repair: channel ");
            put_num(num, ch); n = append(line, n, num);
            n = append(line, n, " first id ");
            put_hex(num, r[0]); n = append(line, n, num);
            n = append(line, n, " sectors ");
            put_hex(num, oldsec); n = append(line, n, num);
            n = append(line, n, " -> ");
            put_hex(num, sum); n = append(line, n, num);
            n = append(line, n, ", offset ");
            put_hex(num, oldofs); n = append(line, n, num);
            n = append(line, n, " -> ");
            put_hex(num, first_ofs); n = append(line, n, num);
            n = append(line, n, " at t=");
            put_num(num, t * 10); n = append(line, n, num);
            n = append(line, n, "ms");
            log_line(line, "");
        }
    }
    log_line("repair: done", "");
    return 0;
}


static volatile LONG crashdump_count = 0;

static int cd_kv(char *line, int n, const char *k, DWORD v)
{
    char num[12];
    n = append(line, n, " ");
    n = append(line, n, k);
    n = append(line, n, "=");
    put_hex(num, v);
    return append(line, n, num);
}

static int cd_readable(DWORD a, DWORD len)
{
    MEMORY_BASIC_INFORMATION mbi;
    if (a < 0x10000) return 0;
    if (!VirtualQuery((void *)a, &mbi, sizeof(mbi))) return 0;
    if (mbi.State != MEM_COMMIT) return 0;
    if (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) return 0;
    if (a + len > (DWORD)mbi.BaseAddress + (DWORD)mbi.RegionSize) return 0;
    return 1;
}

static void cd_dump(const char *tag, DWORD start, DWORD len)
{
    static const char hx[] = "0123456789abcdef";
    DWORD o;
    for (o = 0; o < len; o += 16) {
        char line[200], num[12];
        int n;
        DWORD k, a = start + o;
        n = append(line, 0, "crashdump ");
        n = append(line, n, tag);
        n = append(line, n, " ");
        put_hex(num, a);
        n = append(line, n, num);
        n = append(line, n, ":");
        if (!cd_readable(a, 16)) {
            n = append(line, n, " (unreadable)");
            log_line(line, "");
            continue;
        }
        for (k = 0; k < 16; k++) {
            unsigned char b = *(unsigned char *)(a + k);
            char tt[4];
            tt[0] = ' '; tt[1] = hx[b >> 4]; tt[2] = hx[b & 15]; tt[3] = 0;
            n = append(line, n, tt);
        }
        log_line(line, "");
    }
}

static LONG WINAPI crashdump_veh(EXCEPTION_POINTERS *ep)
{
    CONTEXT *c;
    DWORD eip, esp, k, nret = 0, ndump = 0, dumpat[4];
    char line[300], num[12];
    int n;
    if (!ep || !ep->ExceptionRecord || !ep->ContextRecord) return EXCEPTION_CONTINUE_SEARCH;
    if (ep->ExceptionRecord->ExceptionCode != EXCEPTION_ACCESS_VIOLATION) return EXCEPTION_CONTINUE_SEARCH;
    c = ep->ContextRecord;
    eip = c->Eip;
    esp = c->Esp;
    if (eip < 0x401000 || eip >= 0x1577000) return EXCEPTION_CONTINUE_SEARCH;
    if (InterlockedIncrement(&crashdump_count) > 6) return EXCEPTION_CONTINUE_SEARCH;

    n = append(line, 0, "crashdump: access violation in gta_sa tid=");
    put_hex(num, GetCurrentThreadId()); n = append(line, n, num);
    n = cd_kv(line, n, "eip", eip);
    n = cd_kv(line, n, "rw", (DWORD)ep->ExceptionRecord->ExceptionInformation[0]);
    n = cd_kv(line, n, "addr", (DWORD)ep->ExceptionRecord->ExceptionInformation[1]);
    log_line(line, "");
    n = append(line, 0, "crashdump regs:");
    n = cd_kv(line, n, "eax", c->Eax); n = cd_kv(line, n, "ebx", c->Ebx);
    n = cd_kv(line, n, "ecx", c->Ecx); n = cd_kv(line, n, "edx", c->Edx);
    n = cd_kv(line, n, "esi", c->Esi); n = cd_kv(line, n, "edi", c->Edi);
    n = cd_kv(line, n, "ebp", c->Ebp); n = cd_kv(line, n, "esp", esp);
    log_line(line, "");

    /* live code first: it is what matters most */
    cd_dump("code", eip - 0x120, 0x160);

    /* 24 stack dwords */
    for (k = 0; k < 24; k += 8) {
        DWORD j;
        n = append(line, 0, "crashdump stack+");
        put_hex(num, k * 4); n = append(line, n, num);
        n = append(line, n, ":");
        for (j = 0; j < 8; j++) {
            DWORD a = esp + (k + j) * 4;
            n = append(line, n, " ");
            if (cd_readable(a, 4)) { put_hex(num, *(DWORD *)a); n = append(line, n, num); }
            else n = append(line, n, "(unreadable)");
        }
        log_line(line, "");
    }

    /* return addresses: a stack dword with a call instruction right before it */
    for (k = 0; k < 160 && nret < 24; k++) {
        DWORD a = esp + k * 4, v, tgt = 0;
        int kind = 0;
        if (!cd_readable(a, 4)) break;
        v = *(DWORD *)a;
        if (v < 0x401000 || v >= 0x857000 || !cd_readable(v - 6, 6)) continue;
        if (*(unsigned char *)(v - 5) == 0xe8) { kind = 1; tgt = v + *(DWORD *)(v - 4); }
        else if (*(unsigned char *)(v - 2) == 0xff && (*(unsigned char *)(v - 1) & 0x38) == 0x10) kind = 2;
        else if (*(unsigned char *)(v - 3) == 0xff && (*(unsigned char *)(v - 2) & 0x38) == 0x10) kind = 2;
        else if (*(unsigned char *)(v - 6) == 0xff && (*(unsigned char *)(v - 5) & 0x38) == 0x10) kind = 2;
        if (!kind) continue;
        n = append(line, 0, "crashdump ret: esp+");
        put_hex(num, k * 4); n = append(line, n, num);
        n = cd_kv(line, n, "ret", v);
        if (kind == 1) n = cd_kv(line, n, "calls", tgt); else n = append(line, n, " calls indirect");
        log_line(line, "");
        if (ndump < 4) dumpat[ndump++] = v;
        nret++;
    }
    for (k = 0; k < ndump; k++) {
        cd_dump("callsite", dumpat[k] - 0x30, 0x40);
    }

    /* whatever the pointer registers point at */
    if (c->Esi > 0x10000) cd_dump("esi", c->Esi, 48);
    if (c->Edi > 0x10000) cd_dump("edi", c->Edi, 48);
    if (c->Ecx > 0x10000) cd_dump("ecx", c->Ecx, 48);
    if (c->Ebx > 0x10000) cd_dump("ebx", c->Ebx, 48);
    if (c->Edx > 0x10000) cd_dump("edx", c->Edx, 48);
    log_line("crashdump: done", "");
    return EXCEPTION_CONTINUE_SEARCH;
}

typedef PVOID (WINAPI *cd_addveh_t)(ULONG, PVECTORED_EXCEPTION_HANDLER);

static void crashdump_install(void)
{
    HMODULE km = GetModuleHandleA("kernel32.dll");
    cd_addveh_t f = km ? (cd_addveh_t)GetProcAddress(km, "AddVectoredExceptionHandler") : 0;
    if (f) { f(1, crashdump_veh); log_line("crashdump: handler installed", ""); }
    else log_line("crashdump: AddVectoredExceptionHandler not found", "");
}


/* shared dummy CColModel: box min -0.5, max 0.5, sphere centre 0 radius 0.87, no col data (0x30 bytes) */
static DWORD cd_col[12] = { 0xBF000000, 0xBF000000, 0xBF000000, 0x3F000000, 0x3F000000, 0x3F000000,
                            0, 0, 0, 0x3F5EB852, 0, 0 };
static volatile LONG colfix_count = 0;

static LONG WINAPI colfix_veh(EXCEPTION_POINTERS *ep)
{
    CONTEXT *c;
    DWORD eip, mi = 0, id = 0;
    char line[200];
    int n;
    if (!ep || !ep->ExceptionRecord || !ep->ContextRecord) return EXCEPTION_CONTINUE_SEARCH;
    if (ep->ExceptionRecord->ExceptionCode != EXCEPTION_ACCESS_VIOLATION) return EXCEPTION_CONTINUE_SEARCH;
    c = ep->ContextRecord;
    eip = c->Eip;
    if (eip == 0x5c0164) {
        if (c->Eax != 0xc) return EXCEPTION_CONTINUE_SEARCH;
        mi = c->Ecx;
    } else if (eip == 0x5c0117) {
        id = c->Edx & 0xffff;
        if (c->Ecx != 0 || !cd_readable(0xa9b0c8 + id * 4, 4)) return EXCEPTION_CONTINUE_SEARCH;
        mi = *(DWORD *)(0xa9b0c8 + id * 4);
    } else {
        return EXCEPTION_CONTINUE_SEARCH;
    }
    if (!cd_readable(mi, 0x18) || *(DWORD *)(mi + 0x14) != 0) return EXCEPTION_CONTINUE_SEARCH;
    *(DWORD *)(mi + 0x14) = (DWORD)(DWORD_PTR)cd_col;
    if (eip == 0x5c0164) c->Eax = (DWORD)(DWORD_PTR)cd_col + 0xc;
    else c->Ecx = (DWORD)(DWORD_PTR)cd_col;
    if (InterlockedIncrement(&colfix_count) <= 25) {
        n = append(line, 0, "colfix: gave a dummy collision to modelinfo");
        n = cd_kv(line, n, "ptr", mi);
        n = cd_kv(line, n, "at_eip", eip);
        log_line(line, "");
    }
    return EXCEPTION_CONTINUE_EXECUTION;
}

static DWORD WINAPI colsweep(LPVOID arg)
{
    DWORD t, id, total = 0, logged = 0;
    (void)arg;
    Sleep(13000);
    for (t = 0; t < 230; t++) {
        DWORD filled = 0, first = 0, last = 0;
        if (cd_readable(0xa9b0c8, 20000 * 4)) {
            for (id = 0; id < 20000; id++) {
                DWORD mi = *(DWORD *)(0xa9b0c8 + id * 4);
                DWORD vt;
                if (mi < 0x10000 || mi >= 0x7ff00000 || (mi & 3)) continue;
                vt = *(DWORD *)mi;
                if (vt < 0x400000 || vt >= 0x860000) continue;
                if (*(DWORD *)(mi + 0x14) != 0) continue;
                if (!cd_readable(mi, 0x18)) continue;
                *(DWORD *)(mi + 0x14) = (DWORD)(DWORD_PTR)cd_col;
                if (!filled) first = id;
                last = id;
                filled++;
            }
        }
        if (filled) {
            char line[200], num[12];
            int n;
            total += filled;
            if (logged++ < 25) {
                n = append(line, 0, "colsweep: filled ");
                put_num(num, filled); n = append(line, n, num);
                n = append(line, n, " null collisions, ids ");
                put_num(num, first); n = append(line, n, num);
                n = append(line, n, "..");
                put_num(num, last); n = append(line, n, num);
                n = append(line, n, ", total ");
                put_num(num, total); n = append(line, n, num);
                n = append(line, n, " at t=");
                put_num(num, 13000 + t * 300); n = append(line, n, num);
                n = append(line, n, "ms");
                log_line(line, "");
            }
        }
        Sleep(300);
    }
    log_line("colsweep: done", "");
    return 0;
}

static void colfix_install(void)
{
    HMODULE km = GetModuleHandleA("kernel32.dll");
    cd_addveh_t f = km ? (cd_addveh_t)GetProcAddress(km, "AddVectoredExceptionHandler") : 0;
    if (f) f(1, colfix_veh);
    { HANDLE ct = CreateThread(0, 0, colsweep, 0, 0, 0); if (ct) CloseHandle(ct); }
    log_line("colfix: handler and sweep installed", "");
}


BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
    (void)reserved;
    if (reason != DLL_PROCESS_ATTACH) return TRUE;
    g_main_tid = GetCurrentThreadId();
    DisableThreadLibraryCalls(inst);

    DWORD len = GetModuleFileNameA(inst, g_dir, MAX_PATH);
    while (len && g_dir[len - 1] != '\\' && g_dir[len - 1] != '/') len--;
    g_dir[len] = 0;

    log_line("proxy attached, command line: ", GetCommandLineA());
    {
        HANDLE th = CreateThread(0, 0, monitor, 0, 0, 0);
        if (th) CloseHandle(th);
    }

    g_mp = has_arg(GetCommandLineA(), "-c");
    if (!g_mp) {
        log_line("no -c argument (not started by the SA-MP launcher), samp.dll not loaded", "");
        return TRUE;
    }
    if (GetModuleHandleA("samp.dll")) {
        log_line("samp.dll was already loaded (launcher injection worked)", "");
        return TRUE;
    }

    char full[MAX_PATH];
    int n = append(full, 0, g_dir);
    append(full, n, "samp.dll");
    HMODULE m = LoadLibraryA(full);
    if (m) {
        log_line("samp.dll loaded OK", "");
        { HANDLE ft = CreateThread(0, 0, fixer, 0, 0, 0); if (ft) CloseHandle(ft); }
        { HANDLE bt = CreateThread(0, 0, bufgrow, 0, 0, 0); if (bt) CloseHandle(bt); }
        { HANDLE st = CreateThread(0, 0, stackwatch, 0, 0, 0); if (st) CloseHandle(st); }
        { HANDLE hh = CreateThread(0, 0, hookwatch, 0, 0, 0); if (hh) CloseHandle(hh); }
        { HANDLE rt = CreateThread(0, 0, repair, 0, 0, 0); if (rt) CloseHandle(rt); }
        crashdump_install();
        { HANDLE iw = CreateThread(0, 0, iplwatch, 0, 0, 0); if (iw) CloseHandle(iw); }
        colfix_install();
        { HANDLE wt = CreateThread(0, 0, chanwatch, 0, 0, 0); if (wt) CloseHandle(wt); }
        /* readprobe disabled */
        AddVectoredExceptionHandler(1, av_logger);
    } else {
        char num[12];
        put_num(num, GetLastError());
        log_line("samp.dll FAILED to load, GetLastError = ", num);
    }
    return TRUE;
}