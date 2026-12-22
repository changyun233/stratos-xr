// SPDX-License-Identifier: MIT
#include "Interface/Core/LookupCache.h"

#include <algorithm>
#include <array>
#include <iostream>
#include <limits>
#include <string_view>
#include <sys/mman.h>

namespace {
using FEXCore::Context::ExitFunctionLinkData;
using FEXCore::GuestToHostMap;

constexpr uint64_t Page = 4096;
constexpr uint64_t First = 2 * Page + 32;
constexpr uint64_t Alias = 3 * Page + 24;
constexpr uint64_t Second = 6 * Page + 40;
constexpr uint64_t Retained = 9 * Page + 12;
constexpr std::array Changes {3 * Page, 6 * Page, 3 * Page};
std::vector<ExitFunctionLinkData*> Delinked;

void expect(bool Value, std::string_view Check) {
  if (!Value) {
    std::cerr << "FAIL: " << Check << '\n';
    std::exit(1);
  }
}

void delink(ExitFunctionLinkData* Record) {
  Delinked.push_back(Record);
}

struct Generation {
  alignas(16) std::array<std::byte, 1024> Storage {};
  GuestToHostMap Map;

  uintptr_t start() { return reinterpret_cast<uintptr_t>(Storage.data() + 64); }
  uintptr_t end() { return start() + 768; }
  uintptr_t host(size_t Offset = 16) { return start() + Offset; }

  ExitFunctionLinkData* record(uint64_t Target, size_t Location = 128, int64_t Caller = -32) {
    return std::construct_at(reinterpret_cast<ExitFunctionLinkData*>(host(Location)), ExitFunctionLinkData {0, Target, Caller});
  }

  void add(uint64_t Key, std::initializer_list<uint64_t> Pages, uintptr_t Host = 0) {
    const auto Lock = Map.AcquireWriteLock();
    Map.AddBlockMapping(Key, Pages, reinterpret_cast<void*>(Host ? Host : host()), Lock);
    const std::array Keys {Key};
    for (uint64_t GuestPage : Pages) {
      if (!(GuestPage & (Page - 1))) {
        Map.AddBlockExecutableRange(Keys, GuestPage, Page, Lock);
      }
    }
  }

  void link(uint64_t Target, ExitFunctionLinkData* Record, FEXCore::Context::BlockDelinkerFunc Function = delink) {
    const auto Lock = Map.AcquireWriteLock();
    Map.AddBlockLink(Target, Record, Function, Lock);
  }

  bool invalidate(std::span<const uint64_t> Pages = Changes) {
    const auto Lock = Map.AcquireWriteLock();
    return Map.InvalidateExecPages(Pages, Lock, start(), end());
  }
};

void multipleEntriesAndLocalCache(bool UseL2, bool RewarmRetained) {
  Fixture::DisableL2 = !UseL2;
  FEXCore::Context::ContextImpl::Syscalls Syscalls;
  FEXCore::Context::ContextImpl Context {{.VirtualMemSize = 1ULL << 32}, &Syscalls};
  FEXCore::Core::InternalThreadState Thread;
  Generation Code;
  FEXCore::LookupCache Local {&Context};
  Local.Shared = &Code.Map;
  Code.add(First, {2 * Page, 3 * Page}, Code.host(44));
  Code.add(Alias, {2 * Page, 3 * Page}, Code.host(88));
  Code.add(Second, {6 * Page}, Code.host(92));
  Code.add(Retained, {9 * Page}, Code.host(96));

  auto* Target = Code.record(First, 128);
  auto* SameTarget = Code.record(First, 176);
  // A far thunk has its target cached in the record. A near call still has zero.
  SameTarget->HostCode = Code.host(44);
  auto* ReturnAlias = Code.record(Alias, 224);
  auto* OtherChangedPage = Code.record(Second, 272);
  auto* RetainedLink = Code.record(Retained, 320);
  Code.link(First, Target);
  Code.link(First, SameTarget);
  Code.link(Alias, ReturnAlias);
  Code.link(Second, OtherChangedPage);
  Code.link(Retained, RetainedLink);
  expect(Local.FindBlock(&Thread, First) == Code.host(44), "warm first entry");
  expect(Local.FindBlock(&Thread, Alias) == Code.host(88), "warm a second entry into the same translated fragment");
  expect(Local.FindBlock(&Thread, Retained) == Code.host(96), "warm retained entry");

  Delinked.clear();
  const auto SourcePages = Code.Map.CodePages;
  {
    const auto Lock = Local.AcquireWriteLock();
    expect(Code.Map.InvalidateExecPages(Changes, Lock, Code.start(), Code.end()), "accepted exec-page transaction");
    Local.ClearExecLocalCaches(Lock);
  }
  expect(Delinked.size() == 4, "one callback for each incoming link of removed targets");
  for (const auto* Record : {Target, SameTarget, ReturnAlias, OtherChangedPage}) {
    expect(std::count(Delinked.begin(), Delinked.end(), Record) == 1, "each changed-page callback occurs exactly once");
  }
  expect(Code.Map.CodePages == SourcePages, "exec-only invalidation preserves the SMC reverse index");
  expect(Local.FindBlock(&Thread, First) == 0 && Local.FindBlock(&Thread, Alias) == 0 &&
           Local.FindBlock(&Thread, Second) == 0, "no stale entry in L1, L2 or L3");
  expect(Code.Map.BlockList.contains(Retained), "disjoint entry retained in L3");
  if (RewarmRetained) {
    expect(Local.FindBlock(&Thread, Retained) == Code.host(96), "retained entry can warm the local cache again");
  }
  expect(Code.Map.BlockLinks->size() == 1 && Delinked.back() != RetainedLink, "unaffected incoming link retained");

  Code.Map.InvalidateRange(Retained, 1);
  expect(Local.InvalidateCacheRange(Retained, 1), RewarmRetained ? "SMC finds the rewarmed entry in the local page index"
                                                               : "SMC finds the retained entry without another lookup");
  expect(Delinked.size() == 5 && Delinked.back() == RetainedLink && Local.FindBlock(&Thread, Retained) == 0,
         "later ordinary SMC invalidation erases the retained entry and link");
}

void zeroPageAndNoMatch() {
  Generation Code;
  Code.add(0, {0}, Code.start());
  Code.add(Retained, {9 * Page}, Code.end() - 4);
  Code.link(0, Code.record(0, 16, 0));
  Code.link(Retained, Code.record(Retained, 744, 36));
  Delinked.clear();
  expect(Code.invalidate(std::array {4 * Page}), "unmapped change page is valid");
  expect(Delinked.empty() && Code.Map.BlockList.size() == 2, "unmapped change preserves both entries");
  expect(Code.invalidate(std::array {uint64_t {0}}), "zero is a guest page, not a missing page list");
  expect(Delinked.size() == 1 && !Code.Map.BlockList.contains(0) && Code.Map.BlockList.contains(Retained),
         "zero page can be removed while the last complete code word stays valid");
}

void invalidGenerationBounds() {
  Generation Code;
  Code.add(First, {2 * Page, 3 * Page});
  Code.link(First, Code.record(First));
  const std::array Bounds {
    std::pair {uintptr_t {0}, Code.end()},
    std::pair {Code.end(), Code.start()},
    std::pair {Code.start(), Code.start()},
    std::pair {Code.start(), Code.start() + 3},
  };
  Delinked.clear();
  const auto Lock = Code.Map.AcquireWriteLock();
  for (auto [Start, End] : Bounds) {
    expect(!Code.Map.InvalidateExecPages(Changes, Lock, Start, End), "empty, undersized or reversed code buffer is rejected");
    expect(Delinked.empty() && Code.Map.BlockList.contains(First) && Code.Map.BlockLinks->size() == 1,
           "invalid code buffer bounds leave the map untouched");
  }
}

void duplicateKeysSurviveDenseMapCompaction() {
  Generation Code;
  const std::array GuestPages {14 * Page, 13 * Page, 12 * Page, 11 * Page, 10 * Page, 9 * Page, 8 * Page};
  const std::array Replaced {true, false, false, true, false, false, true};
  constexpr auto Count = GuestPages.size();
  std::array<ExitFunctionLinkData*, Count> Original {};
  std::array<ExitFunctionLinkData*, Count> Rebound {};
  for (size_t i = 0; i < Count; ++i) {
    const auto Key = GuestPages[i] + 32;
    Code.add(Key, {GuestPages[i]}, Code.host(4 * (i + 1)));
    Original[i] = Code.record(Key, 128 + 40 * i);
    Code.link(Key, Original[i]);
  }
  // Replace the back, middle and front in reverse order. Erasing from the
  // real dense map can move a surviving entry or another pending removal.
  for (size_t i = Count; i-- > 0;) {
    if (!Replaced[i]) {
      continue;
    }
    const auto Key = GuestPages[i] + 32;
    Code.add(Key, {GuestPages[i]}, Code.host(48 + 4 * i));
    Rebound[i] = Code.record(Key, 448 + 40 * i);
    Code.link(Key, Rebound[i]);
  }

  Delinked.clear();
  expect(Code.invalidate(), "complete duplicate mappings allow page invalidation even without intersections");
  expect(Code.Map.BlockList.size() == 4 && Code.Map.BlockLinks->size() == 4 && Delinked.size() == 6,
         "only the three repeated mappings and all of their incoming links are removed");
  for (size_t i = 0; i < Count; ++i) {
    const auto Key = GuestPages[i] + 32;
    expect(Code.Map.BlockList.contains(Key) == !Replaced[i], "dense-map erasure preserves every unrelated key");
    expect(std::count(Delinked.begin(), Delinked.end(), Original[i]) == Replaced[i], "original incoming link disposition");
    if (Replaced[i]) {
      expect(std::count(Delinked.begin(), Delinked.end(), Rebound[i]) == 1, "new incoming link removed exactly once");
    }
  }

  Code.add(GuestPages.front() + 32, {GuestPages.front()}, Code.host(96));
  Delinked.clear();
  expect(Code.invalidate() && Code.Map.BlockList.size() == 5 && Delinked.empty(),
         "a fresh publication is retained after the repeated entry and its links have been removed");
}

void historicalLedgerAndSmc() {
  for (bool SmcFirst : {false, true}) {
    Generation Code;
    constexpr uint64_t HistoricalPage = 4 * Page;
    constexpr uint64_t CurrentPage = 5 * Page;
    Code.add(First, {2 * Page, HistoricalPage}, Code.host(40));
    auto* OldIncoming = Code.record(First, 128);
    Code.link(First, OldIncoming);
    Code.add(First, {2 * Page, CurrentPage}, Code.host(44));
    auto* NewIncoming = Code.record(First, 176);
    Code.link(First, NewIncoming);
    Code.add(Retained, {9 * Page}, Code.host(48));
    auto* RetainedIncoming = Code.record(Retained, 224);
    Code.link(Retained, RetainedIncoming);

    Delinked.clear();
    if (SmcFirst) {
      Code.Map.InvalidateRange(HistoricalPage, 1);
    } else {
      expect(Code.invalidate(std::array {HistoricalPage}), "a change affecting only the historical ledger removes the repeated key");
    }
    expect(!Code.Map.BlockList.contains(First) && Code.Map.BlockList.contains(Retained),
           "historical page erasure leaves disjoint entries alone");
    expect(Delinked.size() == 2 && std::count(Delinked.begin(), Delinked.end(), OldIncoming) == 1 &&
             std::count(Delinked.begin(), Delinked.end(), NewIncoming) == 1,
           "all incoming links to the repeated key are removed, including links to its early version");

    Delinked.clear();
    Code.add(First, {2 * Page, CurrentPage}, Code.host(64));
    expect(Code.invalidate(std::array {HistoricalPage}), "cleared duplicate state does not force a later full flush");
    expect(Code.Map.BlockList.contains(First) && Code.Map.BlockList.contains(Retained) && Delinked.empty() &&
             Code.Map.BlockLinks->size() == 1,
           "fresh unrelated mapping and retained links survive after the previous duplicate was erased");
  }
}

void fallbackCases() {
  const auto reject = [](std::string_view Name, const auto& Arrange, std::span<const uint64_t> Pages = Changes) {
    Generation Code;
    Code.add(First, {2 * Page, 3 * Page});
    Code.link(First, Code.record(First));
    Arrange(Code);
    const auto OriginalSize = Code.Map.BlockList.size();
    const auto OriginalLinks = Code.Map.BlockLinks->size();
    Delinked.clear();
    expect(!Code.invalidate(Pages), Name);
    expect(Delinked.empty() && Code.Map.BlockList.size() == OriginalSize && Code.Map.BlockList.contains(First) &&
             Code.Map.BlockLinks->size() == OriginalLinks, "refusal leaves all mappings and links intact");
    {
      const auto Lock = Code.Map.AcquireWriteLock();
      Code.Map.ClearCache(Lock);
    }
    expect(Code.Map.BlockLinks->empty() && Code.Map.BlockList.empty() && Delinked.empty(), "original full-clear fallback");
  };

  reject("empty requested page set", [](Generation&) {}, {});
  reject("active CustomIR-like mapping has no page ledger", [](Generation& C) { C.add(Retained, {}); });
  reject("entry page absent from its ledger", [](Generation& C) { C.add(Retained, {7 * Page}); });
  reject("malformed ledger page", [](Generation& C) { C.add(Retained, {9 * Page, 5 * Page + 1}); });
  reject("historical duplicate ledger is empty", [](Generation& C) {
    C.add(Retained, {});
    C.add(Retained, {9 * Page}, C.host(40));
  });
  reject("historical duplicate ledger contains a misaligned page", [](Generation& C) {
    C.add(Retained, {9 * Page, 8 * Page + 1});
    C.add(Retained, {9 * Page}, C.host(40));
  });
  reject("historical duplicate ledger does not include the entry's page", [](Generation& C) {
    C.add(Retained, {8 * Page});
    C.add(Retained, {9 * Page}, C.host(40));
  });
  reject("current duplicate ledger is incomplete", [](Generation& C) {
    C.add(Retained, {9 * Page});
    C.add(Retained, {}, C.host(40));
  });
  reject("erasing a duplicate with historical gaps does not restore coverage", [](Generation& C) {
    C.add(Retained, {8 * Page});
    C.add(Retained, {9 * Page}, C.host(40));
    C.Map.InvalidateRange(9 * Page, 1);
    expect(!C.Map.BlockList.contains(Retained), "ordinary SMC really removed the incomplete duplicate");
  });
  reject("target code below active buffer", [](Generation& C) { C.add(Retained, {9 * Page}, C.start() - 4); });
  reject("target code word overlaps the upper bound", [](Generation& C) { C.add(Retained, {9 * Page}, C.end()); });
  reject("target code word unaligned", [](Generation& C) { C.add(Retained, {9 * Page}, C.host(97)); });
  reject("orphaned destination", [](Generation& C) { C.link(Retained, C.record(Retained, 224)); });
  reject("null link record", [](Generation& C) { C.link(First, nullptr); });
  reject("missing delinker", [](Generation& C) { C.link(First, C.record(First, 224), nullptr); });
  reject("link denotes another guest key", [](Generation& C) { C.link(First, C.record(Alias, 224)); });
  reject("link refers to foreign storage", [](Generation& C) {
    C.link(First, reinterpret_cast<ExitFunctionLinkData*>(C.start() - 32));
  });
  reject("link thunk would begin before generation", [](Generation& C) { C.link(First, C.record(First, 8)); });
  reject("link record overlaps generation end", [](Generation& C) { C.link(First, C.record(First, 752)); });
  reject("link record is not word aligned", [](Generation& C) { C.link(First, C.record(First, 225)); });
  reject("link caller lies below generation", [](Generation& C) { C.link(First, C.record(First, 224, -212)); });
  reject("link caller overlaps generation end", [](Generation& C) { C.link(First, C.record(First, 224, 560)); });
  reject("link caller is not word aligned", [](Generation& C) { C.link(First, C.record(First, 224, -31)); });
  reject("minimum signed offset cannot wrap to a valid caller", [](Generation& C) {
    C.link(First, C.record(First, 224, std::numeric_limits<int64_t>::min()));
  });
  reject("maximum signed offset cannot wrap to a valid caller", [](Generation& C) {
    C.link(First, C.record(First, 224, std::numeric_limits<int64_t>::max()));
  });
}
}

namespace FEXCore::Allocator {
void* VirtualAlloc(size_t Size, bool Execute, bool Commit) {
  expect(!Execute && !Commit, "fixture uses ordinary memory for L1 and L2");
  void* Base = mmap(nullptr, Size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  expect(Base != MAP_FAILED, "fixture mapping");
  return Base;
}

void VirtualFree(void* Base, size_t Size) {
  expect(munmap(Base, Size) == 0, "fixture unmapping");
}

void VirtualDontNeed(void* Base, size_t Size, bool Recommit) {
  expect(!Recommit && madvise(Base, Size, MADV_DONTNEED) == 0, "fixture clears local cache pages");
}

void VirtualTHPControl(const void*, size_t, THPControl) {}
void VirtualName(const char*, void*, size_t) {}
}

int main() {
  for (bool UseL2 : {false, true}) {
    for (bool RewarmRetained : {false, true}) {
      multipleEntriesAndLocalCache(UseL2, RewarmRetained);
    }
  }
  zeroPageAndNoMatch();
  invalidGenerationBounds();
  duplicateKeysSurviveDenseMapCompaction();
  historicalLedgerAndSmc();
  fallbackCases();
  std::cout << "FEX exec-page lookup, delink and full-clear fallback checks passed\n";
}
