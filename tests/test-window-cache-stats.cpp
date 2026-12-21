// Exercises the candidate's actual layout, opt-in, and atomic counters on the host.
#include <FEXCore/Core/WindowCacheStats.h>

#include <array>
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <thread>

namespace Stats = FEXCore::WindowCacheStats;

// Compile the exact ProcessInit helper against a small NT file/section fixture.
// Each status is independent; the host test never loads Wine or creates a real
// emulator stats mapping.
using HANDLE = int;
using SIZE_T = size_t;
struct UNICODE_STRING { const wchar_t* Buffer; };
struct OBJECT_ATTRIBUTES { UNICODE_STRING* Name; };
struct IO_STATUS_BLOCK {};
struct LARGE_INTEGER { long long QuadPart; };
constexpr int OBJ_CASE_INSENSITIVE = 1, GENERIC_READ = 1, GENERIC_WRITE = 2, SYNCHRONIZE = 4;
constexpr int FILE_ATTRIBUTE_NORMAL = 1, FILE_SHARE_READ = 1, FILE_CREATE = 2;
constexpr int FILE_NON_DIRECTORY_FILE = 4, FILE_SYNCHRONOUS_IO_NONALERT = 8;
constexpr int SECTION_MAP_READ = 1, SECTION_MAP_WRITE = 2, PAGE_READWRITE = 4, SEC_COMMIT = 8, ViewUnmap = 2;
static int fail_at, creates, sections, mappings, closes, unmaps;
alignas(Stats::Layout) static std::array<unsigned char, Stats::SectionBytes> nt_page {};
static void RtlInitUnicodeString(UNICODE_STRING* s, const wchar_t* name) { s->Buffer = name; }
static void InitializeObjectAttributes(OBJECT_ATTRIBUTES* a, UNICODE_STRING* s, int flag, void*, void*) {
  assert(flag == OBJ_CASE_INSENSITIVE);
  a->Name = s;
}
static bool NT_SUCCESS(int result) { return result >= 0; }
static HANDLE NtCurrentProcess() { return -1; }
static int NtCreateFile(HANDLE* file, int access, OBJECT_ATTRIBUTES* a, IO_STATUS_BLOCK*, void*, int attr,
                        int sharing, int disposition, int options, void*, int) {
  ++creates;
  assert(!std::wcscmp(a->Name->Buffer, LR"(\??\C:\stratos-xr\window-cache-stats-v1.bin)"));
  assert(access == (GENERIC_READ | GENERIC_WRITE | SYNCHRONIZE) && attr == FILE_ATTRIBUTE_NORMAL);
  assert(sharing == FILE_SHARE_READ && disposition == FILE_CREATE);
  assert(options == (FILE_NON_DIRECTORY_FILE | FILE_SYNCHRONOUS_IO_NONALERT));
  *file = 5;
  return fail_at == 1 ? -1 : 0;
}
static int NtCreateSection(HANDLE* section, int access, void*, LARGE_INTEGER* length, int prot, int flags, HANDLE file) {
  ++sections;
  assert(file == 5 && access == (SECTION_MAP_READ | SECTION_MAP_WRITE) && length->QuadPart == Stats::SectionBytes);
  assert(prot == PAGE_READWRITE && flags == SEC_COMMIT);
  *section = 6;
  return fail_at == 2 ? -1 : 0;
}
static int NtMapViewOfSection(HANDLE section, HANDLE process, void** view, int, int, void*, SIZE_T* size,
                              int inherit, int, int prot) {
  ++mappings;
  assert(section == 6 && process == -1 && *size == Stats::SectionBytes && inherit == ViewUnmap && prot == PAGE_READWRITE);
  *view = nt_page.data();
  if (fail_at == 4) *size = 1;
  return fail_at == 3 ? -1 : 0;
}
static void NtClose(HANDLE h) { assert(h == 5 || h == 6); ++closes; }
static void NtUnmapViewOfSection(HANDLE p, void* v) { assert(p == -1 && v == nt_page.data()); ++unmaps; }

#include "window-open.inc"

static void test_open() {
  unsetenv("STRATOS_FEX_CACHE_STATS");
  OpenWindowCacheStats("FlightSimulator2024.exe");
  setenv("STRATOS_FEX_CACHE_STATS", "1", 1);
  OpenWindowCacheStats("other.exe");
  assert(creates == 0);
  for (fail_at = 1; fail_at <= 4; ++fail_at) {
    OpenWindowCacheStats("FlightSimulator2024.exe");
    assert(!Stats::Active.load());
  }
  assert(creates == 4 && sections == 3 && mappings == 2 && closes == 5 && unmaps == 1);
  fail_at = 0;
  OpenWindowCacheStats("FlightSimulator2024.exe");
  assert(creates == 5 && sections == 4 && mappings == 3 && closes == 7 && unmaps == 1);
  assert(Stats::Active.load()->Ready.load() == Stats::Magic);
  // Only the host fixture detaches to independently test counter initialization.
  Stats::Active.store(nullptr);
}

int main(int argc, char** argv) {
  assert(argc == 2);
  test_open();
  assert(Stats::Requested("FlightSimulator2024.exe", "1"));
  assert(Stats::Requested("FLIGHTSIMULATOR2024.EXE", "1"));
  assert(!Stats::Requested("FlightSimulator2024.exe", nullptr));
  assert(!Stats::Requested("FlightSimulator2024.exe", ""));
  assert(!Stats::Requested("FlightSimulator2024.exe", "10"));
  assert(!Stats::Requested("other.exe", "1"));
  assert(!Stats::Requested("FlightSimulator2024.exe.other", "1"));
  assert(!Stats::Requested("x/FlightSimulator2024.exe", "1"));

  alignas(Stats::Layout) std::array<unsigned char, Stats::SectionBytes> bytes {};
  Stats::Add(Stats::Key::Lookup);
  assert(!Stats::Active.load());
  Stats::Attach(bytes.data());
  assert(Stats::Active.load()->Ready.load() == Stats::Magic);

  std::array<std::thread, 6> workers;
  for (size_t i = 0; i < workers.size(); ++i) {
    workers[i] = std::thread([i] {
      const auto origin = i % 2 ? Stats::Origin::File : Stats::Origin::Other;
      for (int j = 0; j < 5000; ++j) {
        Stats::Add(Stats::Key::Lookup, origin);
        Stats::Add(Stats::Key::HitInstalled, origin);
      }
    });
  }
  for (auto& worker : workers) {
    worker.join();
  }
  Stats::Add(Stats::Key::PostIRRace, Stats::Origin::File);
  Stats::Add(Stats::Key::WriterFailed);
  auto* out = std::fopen(argv[1], "wb");
  assert(out);
  assert(std::fwrite(bytes.data(), 1, bytes.size(), out) == bytes.size());
  assert(std::fclose(out) == 0);
}
