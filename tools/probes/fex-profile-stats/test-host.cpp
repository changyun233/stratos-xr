#include "Common/WindowProfileStats.h"

#include <cassert>
#include <cstdio>
#include <vector>

namespace Profile = FEX::Windows::WindowProfileStats;
using FEXCore::SHMStats::ThreadStats;
using FEXCore::SHMStats::ThreadStatsHeader;

alignas(64) static std::byte View[Profile::SectionBytes];

static auto* Metadata() {
  return reinterpret_cast<Profile::Header*>(View);
}

static std::vector<uint32_t> List() {
  auto* Head = reinterpret_cast<ThreadStatsHeader*>(View + Profile::SHMOffset);
  std::vector<uint32_t> Tids;
  auto Link = Head->Head.load(std::memory_order_relaxed);
  while (Link) {
    assert(Tids.size() < Profile::Capacity);
    assert(Link >= sizeof(ThreadStatsHeader));
    assert((Link - sizeof(ThreadStatsHeader)) % sizeof(ThreadStats) == 0);
    assert((Link - sizeof(ThreadStatsHeader)) / sizeof(ThreadStats) < Profile::Capacity);
    auto* Slot = reinterpret_cast<ThreadStats*>(View + Profile::SHMOffset + Link);
    Tids.push_back(Slot->TID.load(std::memory_order_relaxed));
    assert(Tids.back());
    Link = Slot->Next.load(std::memory_order_relaxed);
  }
  return Tids;
}

static ThreadStats* Add(Profile::FixedSlots& ProfileStats, uint32_t Tid) {
  auto* Slot = ProfileStats.Allocate(Tid);
  assert(Slot);
  for (size_t i = 0; i < Profile::StatsFields.size(); ++i) {
    assert(Slot->*Profile::StatsFields[i] == 0);
    Slot->*Profile::StatsFields[i] = Tid * 100 + i;
  }
  return Slot;
}

static void Save(const char* Path) {
  auto* File = std::fopen(Path, "wb");
  assert(File);
  assert(std::fwrite(View, 1, sizeof(View), File) == sizeof(View));
  assert(std::fclose(File) == 0);
}

int main(int argc, char** argv) {
  assert(argc == 3);
  assert(Profile::Requested("StratosFexProfileProbe.exe", "1"));
  assert(Profile::Requested("FlightSimulator2024.exe", "1"));
  assert(!Profile::Requested("steam.exe", "1"));
  assert(!Profile::Requested("FlightSimulator2024.EXE", "1"));
  assert(!Profile::Requested("FlightSimulator2024.exe", nullptr));
  assert(!Profile::Requested("FlightSimulator2024.exe", "01"));
  assert(!Profile::Requested("FlightSimulator2024.exe", "0"));

  Profile::FixedSlots ProfileStats {View, 834, 19200000};
  assert(Metadata()->Ready == Profile::Magic);
  assert(List().empty());
  ProfileStats.Retire(nullptr);
  assert(!ProfileStats.Allocate(0));

  auto* A = Add(ProfileStats, 11);
  auto* B = Add(ProfileStats, 12);
  auto* C = Add(ProfileStats, 13);
  ProfileStats.Retire(A);
  auto* D = Add(ProfileStats, 14);
  assert(A == D);
  auto* E = Add(ProfileStats, 15);
  ProfileStats.Retire(D);
  ProfileStats.Retire(E);
  assert((List() == std::vector<uint32_t> {12, 13}));
  Save(argv[1]);

  std::vector<ThreadStats*> Rest;
  for (uint32_t i = 0; i < Profile::Capacity - 2; ++i) {
    Rest.push_back(Add(ProfileStats, 1000 + i));
  }
  assert(Metadata()->Live == Profile::Capacity);
  assert(List().size() == Profile::Capacity);
  const auto SlotsBefore = List();
  assert(!ProfileStats.Allocate(9999));
  assert(List() == SlotsBefore);

  for (auto* Slot : Rest) {
    ProfileStats.Retire(Slot);
  }
  ProfileStats.Retire(C);
  ProfileStats.Retire(B);
  assert(Metadata()->Live == 0 && Metadata()->Started == Metadata()->Retired && Metadata()->Dropped == 2);
  assert(List().empty());
  Save(argv[2]);
}
