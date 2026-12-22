// SPDX-License-Identifier: MIT
#include "Common/WindowProfileStats.h"

#include <cassert>
#include <cstdio>
#include <thread>

namespace Profile = FEX::Windows::WindowProfileStats;
namespace Causes = FEXCore::WindowProfileCauses;

alignas(64) static std::byte View[Profile::SectionBytes];

int main(int argc, char** argv) {
  assert(argc == 2);
  Causes::EnableExecPages();
  assert(!Causes::ExecTimers.load() && !Causes::PrivateExecPages.load());

  Profile::FixedSlots Slots {View, 834, 19200000};
  assert(!Causes::ExecTimers.load() && !Causes::PrivateExecPages.load());
  auto* Slot = Slots.Allocate(123);
  assert(Slot);
  Slot->AccumulatedJITCount = 9;

  Causes::EnableExecPages();
  auto* Timers = Causes::ExecTimers.load(std::memory_order_acquire);
  assert(Causes::PrivateExecPages.load() && Timers == reinterpret_cast<Causes::ExecTimerStats*>(View + 640));
  assert(Timers->Ready == Causes::ExecTimerMagic && Timers->FormatVersion == 1 && Timers->Size == 208);
  for (auto& Group : Timers->Sums) {
    for (auto& Value : Group) assert(Value == 0);
  }

  constexpr std::array<uint64_t, 11> Retained {2, 2, 3, 2, 1, 10, 11, 12, 13, 14, 15};
  constexpr std::array<uint64_t, 11> Fallback {0, 0, 4, 0, 0, 20, 21, 22, 23, 24, 25};
  std::thread First {[&] {
    for (size_t i = 0; i < 1000; ++i) Timers->Add(true, Retained);
  }};
  std::thread Second {[&] {
    for (size_t i = 0; i < 1000; ++i) Timers->Add(true, Retained);
    Timers->Add(false, Fallback);
  }};
  First.join();
  Second.join();

  Causes::Decision(0);
  Causes::Decision(3);
  Causes::Add(Causes::Field::DebugChange, 2);
  for (size_t i = 848; i < Profile::SHMOffset; ++i) assert(View[i] == std::byte{});
  auto* File = std::fopen(argv[1], "wb");
  assert(File);
  assert(std::fwrite(View, 1, sizeof(View), File) == sizeof(View));
  assert(std::fclose(File) == 0);
}
