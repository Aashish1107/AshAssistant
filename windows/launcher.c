/*
 * AshCode.exe: double-click to open AshCode in a terminal window.
 *
 * It finds the AshAssistant folder (next to the exe, or remembered in %USERPROFILE%\.ashcode),
 * finds Python 3.9+ (the py launcher, a python.org install, PATH, MSYS2), offers to install
 * Python with winget when there is none, and runs `python -m ashcode` in this console window.
 * A folder given as the first argument ("Open AshCode here") becomes the project folder;
 * without one, AshCode asks which project to open.
 *
 * Build: windows/build.sh (cross-compiling with MinGW) or windows/build.cmd (on Windows).
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <conio.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define BIG 8192

static wchar_t g_exe[BIG], g_root[BIG], g_python[BIG];

static void say(const wchar_t *text) {
    HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
    DWORD written;
    if (!WriteConsoleW(out, text, (DWORD)wcslen(text), &written, NULL)) {
        char buf[BIG];
        int n = WideCharToMultiByte(CP_UTF8, 0, text, -1, buf, sizeof buf, NULL, NULL);
        if (n > 1) WriteFile(out, buf, (DWORD)(n - 1), &written, NULL);
    }
}

static int is_file(const wchar_t *p) {
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static int is_dir(const wchar_t *p) {
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_DIRECTORY);
}

static void strip_last(wchar_t *p) {
    wchar_t *s = wcsrchr(p, L'\\');
    if (s) *s = 0;
}

static int has_ashcode(const wchar_t *dir) {
    wchar_t probe[BIG];
    _snwprintf(probe, BIG - 1, L"%ls\\ashcode\\__main__.py", dir);
    probe[BIG - 1] = 0;
    return is_file(probe);
}

/* The AshAssistant folder: the exe's folder or one above it, else the path AshCode remembered. */
static int find_root(void) {
    GetModuleFileNameW(NULL, g_exe, BIG);
    wcscpy(g_root, g_exe);
    strip_last(g_root);
    for (int i = 0; i < 3; i++) {
        if (has_ashcode(g_root)) return 1;
        if (!wcschr(g_root, L'\\')) break;
        strip_last(g_root);
    }
    wchar_t profile[BIG], saved[BIG];
    if (GetEnvironmentVariableW(L"USERPROFILE", profile, BIG)) {
        _snwprintf(saved, BIG - 1, L"%ls\\.ashcode\\repo_path.txt", profile);
        saved[BIG - 1] = 0;
        FILE *f = _wfopen(saved, L"rb");
        if (f) {
            char raw[BIG];
            size_t n = fread(raw, 1, sizeof raw - 1, f);
            fclose(f);
            raw[n] = 0;
            while (n && (raw[n - 1] == '\n' || raw[n - 1] == '\r' || raw[n - 1] == ' ')) raw[--n] = 0;
            if (MultiByteToWideChar(CP_UTF8, 0, raw, -1, g_root, BIG) && has_ashcode(g_root)) return 1;
        }
    }
    return 0;
}

/* Run a command line without a window and return what it printed (first line). */
static int capture(const wchar_t *cmdline, char *out, int size) {
    SECURITY_ATTRIBUTES sa = {sizeof sa, NULL, TRUE};
    HANDLE rd, wr;
    out[0] = 0;
    if (!CreatePipe(&rd, &wr, &sa, 0)) return -1;
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof si);
    si.cb = sizeof si;
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = wr;
    si.hStdError = wr;
    si.hStdInput = NULL;
    wchar_t cmd[BIG];
    wcsncpy(cmd, cmdline, BIG - 1);
    cmd[BIG - 1] = 0;
    BOOL ok = CreateProcessW(NULL, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi);
    CloseHandle(wr);
    if (!ok) {
        CloseHandle(rd);
        return -1;
    }
    DWORD got, total = 0;
    while (total < (DWORD)size - 1 && ReadFile(rd, out + total, size - 1 - total, &got, NULL) && got) total += got;
    out[total] = 0;
    WaitForSingleObject(pi.hProcess, 15000);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    CloseHandle(rd);
    return (int)code;
}

/* Is `prefix` (e.g. "C:\...\py.exe" -3) a working Python 3.9+? */
static int usable(const wchar_t *prefix) {
    wchar_t cmd[BIG];
    char out[256];
    _snwprintf(cmd, BIG - 1, L"%ls -c \"import sys; print(sys.version_info[0]*100+sys.version_info[1])\"", prefix);
    cmd[BIG - 1] = 0;
    if (capture(cmd, out, sizeof out) != 0) return 0;
    return atoi(out) >= 309;
}

static int try_python(const wchar_t *path, const wchar_t *extra) {
    wchar_t prefix[BIG];
    if (!is_file(path)) return 0;
    _snwprintf(prefix, BIG - 1, L"\"%ls\"%ls", path, extra);
    prefix[BIG - 1] = 0;
    if (!usable(prefix)) return 0;
    wcscpy(g_python, prefix);
    return 1;
}

/* PATH's python.exe may be the Microsoft Store placeholder, which opens the Store instead of running. */
static int is_store_stub(const wchar_t *path) {
    return wcsstr(path, L"\\WindowsApps\\") != NULL || wcsstr(path, L"\\Microsoft\\WindowsApps") != NULL;
}

static int find_python(void) {
    wchar_t path[BIG], base[BIG];
    if (SearchPathW(NULL, L"py.exe", NULL, BIG, path, NULL) && try_python(path, L" -3")) return 1;
    const wchar_t *roots[] = {L"LOCALAPPDATA", L"ProgramFiles"};
    for (int r = 0; r < 2; r++) {
        if (!GetEnvironmentVariableW(roots[r], base, BIG)) continue;
        for (int minor = 14; minor >= 9; minor--) {
            if (r == 0) _snwprintf(path, BIG - 1, L"%ls\\Programs\\Python\\Python3%d\\python.exe", base, minor);
            else _snwprintf(path, BIG - 1, L"%ls\\Python3%d\\python.exe", base, minor);
            path[BIG - 1] = 0;
            if (try_python(path, L"")) return 1;
        }
    }
    if (SearchPathW(NULL, L"python.exe", NULL, BIG, path, NULL) && !is_store_stub(path) && try_python(path, L""))
        return 1;
    if (SearchPathW(NULL, L"python3.exe", NULL, BIG, path, NULL) && !is_store_stub(path) && try_python(path, L""))
        return 1;
    for (int minor = 14; minor >= 9; minor--) {   /* a Store install has versioned names, the placeholder does not */
        wchar_t name[32];
        _snwprintf(name, 31, L"python3.%d.exe", minor);
        name[31] = 0;
        if (SearchPathW(NULL, name, NULL, BIG, path, NULL) && try_python(path, L"")) return 1;
    }
    const wchar_t *msys[] = {L"C:\\msys64\\ucrt64\\bin\\python.exe", L"C:\\msys64\\mingw64\\bin\\python.exe",
                             L"C:\\msys64\\clang64\\bin\\python.exe"};
    for (int i = 0; i < 3; i++)
        if (try_python(msys[i], L"")) return 1;
    return 0;
}

static int run_inline(const wchar_t *cmdline) {
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof si);
    si.cb = sizeof si;
    wchar_t cmd[BIG];
    wcsncpy(cmd, cmdline, BIG - 1);
    cmd[BIG - 1] = 0;
    if (!CreateProcessW(NULL, cmd, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi)) return -1;
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return (int)code;
}

static int own_console(void) {
    DWORD ids[4];
    return GetConsoleProcessList(ids, 4) <= 1;   /* only us: the window opened for this double-click */
}

static void pause_if_own(const wchar_t *why) {
    if (!own_console()) return;
    say(why);
    say(L"\r\nPress any key to close this window.");
    _getwch();
}

static int yes(const wchar_t *question) {
    say(question);
    wint_t c = _getwch();
    say(L"\r\n");
    return c == L'\r' || c == L'y' || c == L'Y';
}

/* Keep the launcher alive on Ctrl+C; unlike SetConsoleCtrlHandler(NULL, TRUE), AshCode does not inherit this. */
static BOOL WINAPI on_ctrl(DWORD type) {
    return type == CTRL_C_EVENT || type == CTRL_BREAK_EVENT;
}

static void append_quoted(wchar_t *cmd, const wchar_t *arg) {
    size_t n = wcslen(cmd);
    if (n + wcslen(arg) * 2 + 4 >= BIG) return;
    int needs = !*arg || wcspbrk(arg, L" \t\"") != NULL;
    cmd[n++] = L' ';
    if (!needs) {
        wcscpy(cmd + n, arg);
        return;
    }
    cmd[n++] = L'"';
    for (const wchar_t *p = arg; *p; p++) {
        int slashes = 0;
        while (*p == L'\\') { slashes++; p++; }
        if (!*p) { for (int i = 0; i < slashes * 2; i++) cmd[n++] = L'\\'; break; }
        if (*p == L'"') { for (int i = 0; i < slashes * 2 + 1; i++) cmd[n++] = L'\\'; }
        else { for (int i = 0; i < slashes; i++) cmd[n++] = L'\\'; }
        cmd[n++] = *p;
    }
    cmd[n++] = L'"';
    cmd[n] = 0;
}

int wmain(int argc, wchar_t **argv) {
    SetConsoleTitleW(L"AshCode");
    SetConsoleOutputCP(CP_UTF8);
    SetConsoleCtrlHandler(on_ctrl, TRUE);   /* Ctrl+C belongs to AshCode, not to this launcher */

    if (!find_root()) {
        pause_if_own(L"AshCode.exe could not find the AshAssistant folder (the one with the ashcode folder in it).\r\n"
                     L"Keep AshCode.exe in that folder, or start it once from there so it remembers the place.\r\n");
        return 2;
    }
    if (!find_python()) {
        say(L"AshCode needs Python 3.9 or newer, and none was found on this PC.\r\n\r\n");
        wchar_t winget[BIG];
        if (SearchPathW(NULL, L"winget.exe", NULL, BIG, winget, NULL) &&
            yes(L"Install Python 3.12 now with winget (about a minute)? [Y/n] ")) {
            run_inline(L"winget install -e --id Python.Python.3.12 --scope user "
                       L"--accept-package-agreements --accept-source-agreements");
            if (!find_python()) {
                pause_if_own(L"\r\nPython is installed, but this window does not see it yet. "
                             L"Close it and double-click AshCode again.\r\n");
                return 3;
            }
        } else {
            pause_if_own(L"Install it from https://www.python.org/downloads/ (tick \"Add python.exe to PATH\"), "
                         L"then double-click AshCode again.\r\n");
            return 3;
        }
    }

    wchar_t pp[BIG], old[BIG];
    DWORD n = GetEnvironmentVariableW(L"PYTHONPATH", old, BIG);
    if (n && n < BIG) _snwprintf(pp, BIG - 1, L"%ls;%ls", g_root, old);
    else wcsncpy(pp, g_root, BIG - 1);
    pp[BIG - 1] = 0;
    SetEnvironmentVariableW(L"PYTHONPATH", pp);
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"ASHCODE_LAUNCHER", g_exe);
    SetEnvironmentVariableW(L"ASHCODE_REPO", g_root);

    int first = 1;
    int folder = 0;
    if (argc > 1 && is_dir(argv[1])) {
        SetCurrentDirectoryW(argv[1]);
        folder = 1;
        first = 2;
    }
    wchar_t cmd[BIG];
    _snwprintf(cmd, BIG - 1, L"%ls -m ashcode", g_python);
    cmd[BIG - 1] = 0;
    if (!folder && argc <= first) wcsncat(cmd, L" --pick", BIG - wcslen(cmd) - 1);
    for (int i = first; i < argc; i++) append_quoted(cmd, argv[i]);

    int code = run_inline(cmd);
    if (code == -1) {
        pause_if_own(L"Could not start Python.\r\n");
        return 4;
    }
    if (code != 0 && code != (int)0xC000013A) {
        wchar_t msg[256];
        _snwprintf(msg, 255, L"\r\nAshCode stopped (exit code %d).\r\n", code);
        msg[255] = 0;
        pause_if_own(msg);
    }
    return code;
}
