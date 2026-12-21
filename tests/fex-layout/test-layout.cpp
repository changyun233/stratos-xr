// SPDX-License-Identifier: MIT
#include "Interface/Core/LookupCache.h"

#include <array>
#include <iostream>
#include <string_view>
#include <sys/mman.h>

namespace {
using Fixture::Call;
using Fixture::Calls;
using Fixture::Event;

constexpr size_t MiB = 1024 * 1024;
constexpr size_t L1Size = 16 * MiB;
constexpr size_t BackingSize = 128 * MiB;
constexpr size_t PageSize = 4096;

void expect(bool Condition, std::string_view What) {
  if (!Condition) {
    std::cerr << "FAIL: " << What << '\n';
    std::exit(1);
  }
}

void checkLayout(uint64_t GuestSize, bool DisableL2, bool DynamicL1, bool Compact) {
  Fixture::DisableL2 = DisableL2;
  Fixture::DynamicL1 = DynamicL1;
  Calls.clear();

  FEXCore::Context::ContextImpl::Syscalls Syscalls;
  FEXCore::Context::ContextImpl Context {{.VirtualMemSize = GuestSize}, &Syscalls};
  FEXCore::GuestToHostMap First, Next;
  FEXCore::CPU::CodeBuffer Previous;
  FEXCore::Core::InternalThreadState::Frame Frame;
  FEXCore::Core::InternalThreadState Thread {.CurrentFrame = &Frame};

  const size_t L2Size = Compact ? 0 : GuestSize / PageSize * sizeof(uintptr_t) + BackingSize;
  const size_t Total = L2Size + L1Size;
  uintptr_t Base;
  {
    FEXCore::LookupCache Cache {&Context};
    expect(!Calls.empty(), "recorded reservation");
    Base = Calls.front().Start;
    expect(Cache.GetL1Pointer() == Base + L2Size, "L1 lies at the expected reservation offset");
    expect(Cache.GetPagePointer() == (Compact ? 0 : Base), "dispatcher L2 pointer follows the selected layout");
    expect(Cache.GetVirtualMemorySize() == GuestSize, "guest address mask stays independent of the reserve");

    using Entry = FEXCore::LookupCache::LookupCacheEntry;
    Frame.State.L1Mask = Cache.GetScaledL1PointerMask();
    const size_t Entries = DynamicL1 ? 8 * 1024 : 1024 * 1024;
    expect(Frame.State.L1Mask == (Entries - 1) * sizeof(Entry), "configured L1 mask is unchanged");

    std::vector Expected {Call {Event::Reserve, Base, Total}, Call {Event::DisableTHP, Base, Total}};
    if (!Compact) {
      Expected.push_back({Event::NameL2, Base, L2Size});
    }
    Expected.push_back({Event::Mark, Base, Total});
    Expected.push_back({Event::NameL1, Base + L2Size, L1Size});
    expect(Calls == Expected, "reserve, THP, name and overcommit calls select exactly the current layout");

    Cache.Shared = &First;
    constexpr uint64_t Address = 0x2000;
    const uint64_t Collision = Address + MiB;
    const std::array Pages {Address, Address + PageSize};
    const std::array CollisionPages {Collision};
    Cache.AddBlockMapping(&Thread, Address, Pages, reinterpret_cast<void*>(0x1000));
    Cache.AddBlockMapping(&Thread, Collision, CollisionPages, reinterpret_cast<void*>(0x2000));
    expect(Cache.FindBlock(&Thread, Address) == 0x1000, "L1 alias miss finds the original mapping");
    expect(Cache.FindBlock(&Thread, Collision) == 0x2000, "L1 alias miss finds the colliding mapping");

    if (!DisableL2) {
      const auto* PageMap = reinterpret_cast<const uintptr_t*>(Cache.GetPagePointer());
      expect(PageMap[Address / PageSize] == Base + GuestSize / PageSize * sizeof(uintptr_t),
             "the enabled L2 still uses the first backing page");
    }

    {
      const auto Lock = First.AcquireWriteLock();
      const auto Before = Calls.size();
      Cache.ClearL2Cache(Lock);
      if (Compact) {
        expect(Calls.size() == Before, "clearing absent L2 issues no decommit");
      } else {
        expect(Calls.size() == Before + 1 && Calls.back() == Call {Event::Decommit, Base, L2Size},
               "the full layout retains its L2-only decommit range");
      }
    }
    expect(Cache.FindBlock(&Thread, Collision) == 0x2000, "the L2-only clear leaves L1 usable");
    expect(Cache.InvalidateCacheRange(Address + PageSize, 1), "secondary guest page invalidation still finds the block");

    auto* L1 = reinterpret_cast<Entry*>(Cache.GetL1Pointer());
    auto& Last = L1[L1Size / sizeof(Entry) - 1];
    Last = {0x1234, 0x1234};
    {
      const auto Lock = First.AcquireWriteLock();
      Cache.ChangeGuestToHostMapping(Previous, Next, Lock);
    }
    expect(Calls.back() == Call {Event::Decommit, Base, Total}, "buffer turnover clears the entire selected reservation");
    expect(!Last.HostCode && !Last.GuestCode, "turnover clears the high end of L1 even with a dynamic mask");
    expect(!Cache.FindBlock(&Thread, Address), "the previous shared map cannot leak through the L1");
    expect(!Cache.FindBlock(&Thread, Collision), "turnover clears the colliding L1 entry");
    expect(!Cache.InvalidateCacheRange(Address + PageSize, 1), "turnover clears the old per-thread page index");

    Cache.AddBlockMapping(&Thread, Address, Pages, reinterpret_cast<void*>(0x3000));
    expect(Cache.FindBlock(&Thread, Address) == 0x3000, "new shared map is usable after a clear");
    {
      const auto Lock = Next.AcquireWriteLock();
      Cache.ClearCache(Lock);
    }
    expect(Calls.back() == Call {Event::Decommit, Base, Total}, "full cache clear preserves its decommit call");
    expect(!Cache.FindBlock(&Thread, Address), "full cache clear removes the new L1 and L3 entries");
  }
  expect(Calls[Calls.size() - 2] == Call {Event::Release, Base, Total}, "destruction releases the original base and size");
  expect(Calls.back() == Call {Event::Unmark, Base, Total}, "destruction unregisters the matching overcommit range");
  std::cout << (GuestSize >> 30) << " GiB guest, L2 " << (DisableL2 ? "off" : "on")
            << ", L1 " << (DynamicL1 ? "dynamic" : "fixed") << ": " << Total / MiB << " MiB passed\n";
}
}

namespace FEXCore::Allocator {
void* VirtualAlloc(size_t Size, bool Execute, bool Commit) {
  expect(!Execute && !Commit, "cache requests a non-executable, reserved allocation");
  // Model cache contents with anonymous memory accessible to this host test.
  // The recorded calls represent the Windows API contract rather than the VMA.
  void* Base = mmap(nullptr, Size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  expect(Base != MAP_FAILED, "host fixture mapping");
  Calls.push_back({Event::Reserve, reinterpret_cast<uintptr_t>(Base), Size});
  return Base;
}

void VirtualFree(void* Base, size_t Size) {
  expect(munmap(Base, Size) == 0, "host fixture unmapping");
  Calls.push_back({Event::Release, reinterpret_cast<uintptr_t>(Base), Size});
}

void VirtualDontNeed(void* Base, size_t Size, bool Recommit) {
  expect(!Recommit && Size, "decommit uses a positive size and no immediate recommit");
  expect(madvise(Base, Size, MADV_DONTNEED) == 0, "host fixture cache invalidation");
  Calls.push_back({Event::Decommit, reinterpret_cast<uintptr_t>(Base), Size});
}

void VirtualTHPControl(const void* Base, size_t Size, THPControl Control) {
  expect(Control == THPControl::Disable, "existing THP policy is retained");
  Calls.push_back({Event::DisableTHP, reinterpret_cast<uintptr_t>(Base), Size});
}

void VirtualName(const char* Name, void* Base, size_t Size) {
  const std::string_view Label {Name};
  expect(Label == "FEXMem_Lookup" || Label == "FEXMem_Lookup_L1", "cache keeps the existing names");
  Calls.push_back({Label == "FEXMem_Lookup" ? Event::NameL2 : Event::NameL1, reinterpret_cast<uintptr_t>(Base), Size});
}
}

int main() {
  for (const bool DynamicL1 : {false, true}) {
    checkLayout(1ULL << TEST_GUEST_BITS, true, DynamicL1, TEST_COMPACT);
    checkLayout(1ULL << TEST_GUEST_BITS, false, DynamicL1, false);
  }
}
