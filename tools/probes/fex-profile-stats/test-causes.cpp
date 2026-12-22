#include "Common/WindowProfileStats.h"

#include <cassert>
#include <cstdio>
#include <thread>

namespace Profile = FEX::Windows::WindowProfileStats;
namespace Causes = FEXCore::WindowProfileCauses;
using Causes::Field;

alignas(64) static std::byte View[Profile::SectionBytes];

static void RecordCauses() {
  Causes::Add(Field::Lookup, 11);
  Causes::Add(Field::SkippedExec, 13);
  Causes::Add(Field::SkippedWatch, 17);
  for (unsigned i = 0; i < 2; ++i)
    Causes::DebugChanged(false, true);
  for (unsigned i = 0; i < 3; ++i)
    Causes::DebugChanged(true, false);
  for (unsigned i = 0; i < 5; ++i)
    Causes::DebugChanged(true, true);
  Causes::DebugChanged(false, false);
  Causes::PrivateAllocation(16);
  Causes::PrivateAllocation(32);
  Causes::Add(Field::SharedAlloc, 7);
  Causes::FullBuffer(false);
  Causes::FullBuffer(true);
  Causes::FullBuffer(false);
  Causes::IRGenerated(1);
  Causes::IRGenerated(2);
  Causes::IRGenerated(6);
  Causes::Add(Field::CodeBytes, 640);
  Causes::Add(Field::OtherFlush, 14);
}

int main(int argc, char** argv) {
  assert(argc == 2);
  RecordCauses(); // Disabled path.
  assert(Causes::Destination.load() == nullptr);
  for (auto Byte : View)
    assert(Byte == std::byte{});

  Profile::FixedSlots Slots {View, 834, 19200000};
  assert(reinterpret_cast<Profile::Header*>(View)->Ready == Profile::Magic);
  auto* Extension = Causes::Destination.load(std::memory_order_acquire);
  assert(Extension == reinterpret_cast<Causes::Layout*>(View + 256));
  assert(Extension->Ready == Causes::Magic && Extension->FormatVersion == 1 && Extension->Size == 144);
  for (const auto& Count : Extension->Counts)
    assert(Count == 0);
  auto* Slot = Slots.Allocate(123);
  assert(Slot);
  Slot->AccumulatedJITCount = 9;
  Slots.Retire(Slot);

  RecordCauses();
  auto Worker = [] {
    for (unsigned i = 0; i < 10000; ++i)
      Causes::Add(Field::Lookup);
  };
  std::thread A {Worker}, B {Worker};
  A.join();
  B.join();

  constexpr std::array<uint64_t, 16> Expected {20011, 13, 17, 2, 3, 5, 2, 7, 48, 3, 3, 9, 1, 640, 1, 14};
  for (size_t i = 0; i < Expected.size(); ++i)
    assert(Extension->Counts[i] == Expected[i]);
  for (size_t i = sizeof(Profile::Header); i < Causes::Offset; ++i)
    assert(View[i] == std::byte{});
  for (size_t i = Causes::Offset + Causes::Bytes; i < Profile::SHMOffset; ++i)
    assert(View[i] == std::byte{});

  auto* File = std::fopen(argv[1], "wb");
  assert(File);
  assert(std::fwrite(View, 1, sizeof(View), File) == sizeof(View));
  assert(std::fclose(File) == 0);
}
