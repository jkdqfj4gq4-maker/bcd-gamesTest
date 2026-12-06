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

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
    (void)reserved;
    if (reason != DLL_PROCESS_ATTACH) return TRUE;
    DisableThreadLibraryCalls(inst);

    DWORD len = GetModuleFileNameA(inst, g_dir, MAX_PATH);
    while (len && g_dir[len - 1] != '\\' && g_dir[len - 1] != '/') len--;
    g_dir[len] = 0;

    log_line("proxy attached, command line: ", GetCommandLineA());

    if (!has_arg(GetCommandLineA(), "-c")) {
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
    } else {
        char num[12];
        put_num(num, GetLastError());
        log_line("samp.dll FAILED to load, GetLastError = ", num);
    }
    return TRUE;
}