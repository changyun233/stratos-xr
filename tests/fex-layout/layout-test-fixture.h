// SPDX-License-Identifier: MIT
#pragma once

#include <bit>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <map>
#include <memory>
#include <memory_resource>
#include <optional>
#include <ranges>
#include <shared_mutex>
#include <type_traits>
#include <unordered_map>
#include <unordered_set>
#include <vector>

// Host doubles for the platform and context dependencies of LookupCache.
// Both production LookupCache sources are compiled directly by test-layout.sh.
namespace fextl {
using std::make_unique;
using std::map;
using std::unique_ptr;
using std::vector;
template<class Key, class T> using robin_map = std::unordered_map<Key, T>;
template<class Key> using robin_set = std::unordered_set<Key>;

namespace pmr {
struct named_monotonic_page_buffer_resource : std::pmr::monotonic_buffer_resource {
  explicit named_monotonic_page_buffer_resource(const char*) {}
};
}
}

namespace Fixture {
inline bool DisableL2 {true};
inline bool DynamicL1 {false};
inline uint64_t Increase {10000};
inline uint64_t Decrease {1000};

template<auto& Setting>
struct ConfigValue {
  using T = std::remove_reference_t<decltype(Setting)>;
  T Value {Setting};
  T operator()() const { return Value; }
};

enum class Event { Reserve, DisableTHP, NameL2, Mark, NameL1, Decommit, Release, Unmark };
struct Call {
  Event Type;
  uintptr_t Start;
  size_t Size;
  bool operator==(const Call&) const = default;
};
inline std::vector<Call> Calls;
}

namespace FEXCore {
constexpr unsigned ilog2(size_t Value) {
  return std::bit_width(Value) - 1;
}

namespace Utils {
inline constexpr size_t FEX_PAGE_SIZE {4096};
namespace WritePriorityMutex {
using Mutex = std::shared_mutex;
}
}

namespace Context {
struct ExitFunctionLinkData {};
using BlockDelinkerFunc = std::function<void(ExitFunctionLinkData*)>;

struct ContextImpl {
  struct {
    uint64_t VirtualMemSize;
  } Config;

  struct Syscalls {
    void MarkOvercommitRange(uintptr_t Start, size_t Size) {
      Fixture::Calls.push_back({Fixture::Event::Mark, Start, Size});
    }
    void UnmarkOvercommitRange(uintptr_t Start, size_t Size) {
      Fixture::Calls.push_back({Fixture::Event::Unmark, Start, Size});
    }
  } *SyscallHandler;
};
}

namespace Core {
struct InternalThreadState {
  struct Stats {
    uint64_t AccumulatedCacheReadLockTime {};
    uint64_t AccumulatedCacheWriteLockTime {};
  } *ThreadStats {};
  struct Frame {
    struct {
      uintptr_t L1Mask {};
    } State;
  } *CurrentFrame {};
};
}

namespace CPU {
struct CodeBuffer {};
}

namespace SHMStats {
template<class T> struct AccumulationBlock {
  explicit AccumulationBlock(T*) {}
};
}

namespace Allocator {
enum class THPControl { Disable };
void* VirtualAlloc(size_t Size, bool Execute, bool Commit);
void VirtualFree(void* Base, size_t Size);
void VirtualDontNeed(void* Base, size_t Size, bool Recommit);
void VirtualTHPControl(const void* Base, size_t Size, THPControl Control);
void VirtualName(const char* Name, void* Base, size_t Size);
}
}

#define FIXTURE_DISABLEL2CACHE Fixture::DisableL2
#define FIXTURE_DYNAMICL1CACHE Fixture::DynamicL1
#define FIXTURE_DYNAMICL1CACHEINCREASECOUNTHEURISTIC Fixture::Increase
#define FIXTURE_DYNAMICL1CACHEDECREASECOUNTHEURISTIC Fixture::Decrease
#define FEX_CONFIG_OPT(Name, Option) Fixture::ConfigValue<FIXTURE_##Option> Name {}
#define FEXCORE_PROFILE_INSTANT_INCREMENT(...) ((void)0)
#define LOGMAN_THROW_A_FMT(Condition, ...) do { if (!(Condition)) std::abort(); } while (false)
