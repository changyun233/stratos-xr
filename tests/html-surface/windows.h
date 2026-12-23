// Minimal host-only Win32 surface for html-surface.cpp. File contents and clock
// live in memory so stale acknowledgements and timeouts are deterministic.
#pragma once

#include <cassert>
#include <cstring>
#include <cwchar>
#include <mutex>
#include <string>

using WCHAR = wchar_t;
using DWORD = unsigned;
using ULONGLONG = unsigned long long;
using HANDLE = void *;
using SRWLOCK = std::mutex;
#define SRWLOCK_INIT {}
#define INVALID_HANDLE_VALUE nullptr
constexpr DWORD MAX_PATH = 260, INVALID_FILE_ATTRIBUTES = ~0u;
constexpr DWORD GENERIC_WRITE = 1, GENERIC_READ = 2, FILE_SHARE_READ = 4,
                FILE_SHARE_DELETE = 8, FILE_SHARE_WRITE = 16;
constexpr DWORD CREATE_NEW = 1, OPEN_EXISTING = 2, FILE_ATTRIBUTE_NORMAL = 1,
                MOVEFILE_REPLACE_EXISTING = 1;

namespace mock {
const std::wstring base = L"C:\\stratos-xr\\vr\\direct\\webview.";
std::wstring temp;
std::string staging, command, reply;
ULONGLONG ticks, sequence;
unsigned published;
bool enabled, stale, timedOut, failRename;
bool success = true;
} // namespace mock

inline void AcquireSRWLockExclusive(SRWLOCK *p) { p->lock(); }
inline void ReleaseSRWLockExclusive(SRWLOCK *p) { p->unlock(); }
inline void Sleep(DWORD ms) { mock::ticks += ms; }
inline ULONGLONG GetTickCount64() { return mock::ticks; }
inline DWORD GetCurrentProcessId() { return 197; }

inline DWORD GetFileAttributesW(const WCHAR *path) {
    assert(path == mock::base + L"enabled");
    return mock::enabled ? FILE_ATTRIBUTE_NORMAL : INVALID_FILE_ATTRIBUTES;
}

inline HANDLE CreateFileW(const WCHAR *path, DWORD mode, DWORD, void *, DWORD creation,
                          DWORD, void *) {
    if (mode == GENERIC_READ) {
        assert(path == mock::base + L"ack" && creation == OPEN_EXISTING);
        return &mock::reply;
    }
    assert(mode == GENERIC_WRITE && creation == CREATE_NEW);
    assert(mock::temp.empty() && std::wstring(path).find(mock::base + L"cmd.") == 0);
    mock::temp = path;
    return &mock::staging;
}

inline bool CloseHandle(HANDLE) { return true; }
inline bool DeleteFileW(const WCHAR *path) {
    assert(path == mock::temp);
    mock::temp.clear();
    return true;
}

inline bool WriteFile(HANDLE file, const char *buf, DWORD n, DWORD *written, void *) {
    assert(file == &mock::staging);
    mock::staging.assign(buf, n);
    *written = n;
    return true;
}

inline bool MoveFileExW(const WCHAR *src, const WCHAR *dst, DWORD flags) {
    assert(src == mock::temp && dst == mock::base + L"cmd" && flags == MOVEFILE_REPLACE_EXISTING);
    if (mock::failRename) return false;
    mock::temp.clear();
    ++mock::published;
    auto split = mock::staging.find(' ');
    auto id = mock::staging.substr(0, split);
    auto number = std::stoull(id);
    assert(std::to_string(number) == id && number > mock::sequence);
    mock::sequence = number;
    mock::command = mock::staging.substr(split + 1);
    mock::reply = id + (mock::success ? " OK\n" : " ERROR\n");
    mock::stale = true;
    return true;
}

inline bool ReadFile(HANDLE file, char *buf, DWORD capacity, DWORD *n, void *) {
    assert(file == &mock::reply);
    // Every publication sees an unrelated successful acknowledgement first.
    std::string line = mock::stale || mock::timedOut ? "1 OK\n" : mock::reply;
    mock::stale = false;
    assert(line.size() <= capacity);
    *n = DWORD(line.size());
    std::memcpy(buf, line.data(), *n);
    return true;
}
