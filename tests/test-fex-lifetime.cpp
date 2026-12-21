// Host-only lifecycle test for the actual FEX memory_resource.h.
#include <FEXCore/fextl/memory_resource.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <memory>
#include <type_traits>

namespace {
using Resource = fextl::pmr::named_monotonic_page_buffer_resource;
constexpr std::size_t Page = FEXCore::Utils::FEX_PAGE_SIZE;
constexpr bool OwnsBackingMappings = EXPECT_RAII != 0;

static_assert(std::is_nothrow_destructible_v<Resource>);
static_assert(std::is_copy_constructible_v<Resource> != OwnsBackingMappings);
static_assert(std::is_copy_assignable_v<Resource> != OwnsBackingMappings);
static_assert(std::is_move_constructible_v<Resource> != OwnsBackingMappings);
static_assert(std::is_move_assignable_v<Resource> != OwnsBackingMappings);

void check(bool condition, const char* message) {
  if (!condition) {
    std::fprintf(stderr, "FAIL %s\n", message);
    std::abort();
  }
}

struct Tracking {
  std::map<void*, std::size_t> Live;
  std::size_t Allocations {}, Frees {}, AllocatedBytes {}, FreedBytes {}, Peak {}, Balance {};

  void allocated(void* ptr, std::size_t bytes) {
    check(ptr && ptr != MAP_FAILED && Live.emplace(ptr, bytes).second, "expected a distinct live allocation");
    ++Allocations;
    AllocatedBytes += bytes;
    Balance += bytes;
    Peak = std::max(Peak, Balance);
  }

  std::size_t allocation_size(void* ptr) const {
    const auto found = Live.find(ptr);
    check(found != Live.end(), "release requires a live exact base address");
    return found->second;
  }

  void freed(void* ptr) {
    const auto bytes = allocation_size(ptr);
    Live.erase(ptr);
    ++Frees;
    FreedBytes += bytes;
    Balance -= bytes;
  }
};

Tracking backing, metadata;
std::size_t names;

void* tracked_mmap(void* address, std::size_t bytes, int protection, int flags, int fd, off_t offset) {
  check(!address && bytes && bytes % Page == 0 && protection == (PROT_READ | PROT_WRITE) &&
          flags == (MAP_PRIVATE | MAP_ANONYMOUS) && fd == -1 && offset == 0,
        "resource must request ordinary anonymous read/write backing");
  void* ptr = ::mmap(address, bytes, protection, flags, fd, offset);
  backing.allocated(ptr, bytes);
  return ptr;
}

int tracked_munmap(void* ptr, std::size_t bytes) {
  check(backing.allocation_size(ptr) == bytes, "release size must match the original mapping");
  check(::munmap(ptr, bytes) == 0, "backing munmap must succeed");
  backing.freed(ptr);
  return 0;
}
} // namespace

namespace FEXCore::Allocator {
MMAP_Hook mmap = tracked_mmap;
MUNMAP_Hook munmap = tracked_munmap;

void VirtualName(const char* name, void* ptr, std::size_t bytes) {
  check(name && backing.allocation_size(ptr) == bytes, "name hook must describe the new mapping");
  ++names;
}

void* aligned_alloc(std::size_t alignment, std::size_t bytes) {
  void* ptr = nullptr;
  check(::posix_memalign(&ptr, std::max(alignment, sizeof(void*)), bytes) == 0, "list node allocation failed");
  metadata.allocated(ptr, bytes);
  return ptr;
}

void aligned_free(void* ptr) {
  metadata.freed(ptr);
  std::free(ptr);
}
} // namespace FEXCore::Allocator

namespace {
void report(const char* name, std::size_t expected_balance) {
  check(backing.Balance == expected_balance, "unexpected backing balance after destruction");
  check(backing.AllocatedBytes - backing.FreedBytes == backing.Balance, "inconsistent backing accounting");
  check(metadata.Live.empty() && metadata.Balance == 0 && metadata.Allocations == metadata.Frees,
        "destroyed resources must not retain list nodes");
  std::printf("%s mmap_alloc=%zu mmap_free=%zu allocated_bytes=%zu returned_bytes=%zu peak_bytes=%zu final_bytes=%zu"
              " list_alloc=%zu list_free=%zu list_peak_bytes=%zu list_final_bytes=%zu names=%zu\n",
              name, backing.Allocations, backing.Frees, backing.AllocatedBytes, backing.FreedBytes, backing.Peak, backing.Balance,
              metadata.Allocations, metadata.Frees, metadata.Peak, metadata.Balance, names);
  // The baseline intentionally exposes a leak. Clean it up without counting it
  // as a call made by the resource.
  for (const auto& [ptr, bytes] : backing.Live)
    check(::munmap(ptr, bytes) == 0, "fixture cleanup failed");
  backing = {};
  metadata = {};
  names = 0;
}

void empty_resource() {
  {
    Resource empty(nullptr);
  }
  check(backing.Allocations == 0 && backing.Frees == 0, "empty resource should not map or unmap");
  report("empty", 0);
}

void single_mapping() {
  {
    std::unique_ptr<std::pmr::memory_resource> resource = std::make_unique<Resource>("FEXMem_BlockLinks");
    auto* first = static_cast<std::uint8_t*>(resource->allocate(96, 32));
    auto* second = static_cast<std::uint8_t*>(resource->allocate(320, 128));
    check(reinterpret_cast<std::uintptr_t>(first) % 32 == 0 && reinterpret_cast<std::uintptr_t>(second) % 128 == 0,
          "suballocations must honor requested alignment");
    check(backing.Allocations == 1 && backing.Balance == Page && names == 1, "small suballocations must share one named page");
    first[0] = 0x24;
    first[95] = 0x81;
    std::fill_n(second, 320, static_cast<std::uint8_t>(0x73));
    check(first[0] == 0x24 && first[95] == 0x81, "suballocations must not overwrite each other");
    resource->deallocate(second, 320, 128);
    resource->deallocate(first, 96, 32);
    check(backing.Frees == 0, "individual monotonic deallocation must not unmap pages");
  }
  report("single_mapping_via_base", OwnsBackingMappings ? 0 : Page);
}

void ordinary_pmr_map() {
  std::size_t slabs;
  {
    Resource resource("FEXMem_BlockLinks");
    std::pmr::map<unsigned, unsigned> entries(&resource);
    for (unsigned i = 0; i < 4096; ++i)
      entries.emplace(i * 2, i ^ 0x5b);
    for (unsigned i = 0; i < 4096; ++i)
      check(entries.at(i * 2) == (i ^ 0x5b), "all map nodes must remain usable across slab growth");
    check(backing.Allocations > 1 && names == backing.Allocations && backing.Frees == 0,
          "map workload must grow several live named slabs");
    slabs = backing.AllocatedBytes;
  }
  report("multi_slab_pmr_map", OwnsBackingMappings ? 0 : slabs);
}

void repeated_release_and_reuse() {
  {
    Resource resource(nullptr);
    resource.release();
    check(backing.Frees == 0, "release of an empty resource must be a no-op");
    auto* first = static_cast<std::uint8_t*>(resource.allocate(Page, Page));
    auto* second = static_cast<std::uint8_t*>(resource.allocate(Page, Page));
    first[0] = 0x31;
    second[Page - 1] = 0x76;
    check(first != second && backing.Allocations == 2 && names == 0, "two full pages require two unnamed mappings");
    resource.release();
    check(backing.Live.empty() && metadata.Live.empty() && backing.Frees == 2, "release must return both slabs and nodes");
    resource.release();
    check(backing.Frees == 2, "a second release must not free again");
    const auto total_before_reuse = backing.AllocatedBytes;
    auto* reused = static_cast<std::uint8_t*>(resource.allocate(1, Page));
    reused[0] = 0x49;
    check(backing.Allocations == 3 && backing.Balance == Page &&
            backing.AllocatedBytes - total_before_reuse == Page && reinterpret_cast<std::uintptr_t>(reused) % Page == 0,
          "reuse after release must reset the growth size and acquire one aligned page");
  }
  report("release_twice_then_reuse", OwnsBackingMappings ? 0 : Page);
}

void repeated_owners() {
  constexpr unsigned Count = 64;
  for (unsigned i = 0; i < Count; ++i) {
    Resource resource(nullptr);
    auto* p = static_cast<std::uint8_t*>(resource.allocate(32, 16));
    std::fill_n(p, 32, static_cast<std::uint8_t>(i));
  }
  check(backing.Allocations == Count && backing.Peak == (OwnsBackingMappings ? Page : Count * Page),
        "sequential owner scopes must have the expected peak backing size");
  report("64_owner_scopes", OwnsBackingMappings ? 0 : Count * Page);
}
} // namespace

int main() {
  std::printf("variant=%s copy_ctor=%d copy_assign=%d move_ctor=%d move_assign=%d\n", OwnsBackingMappings ? "candidate" : "original",
              std::is_copy_constructible_v<Resource>, std::is_copy_assignable_v<Resource>,
              std::is_move_constructible_v<Resource>, std::is_move_assignable_v<Resource>);
  empty_resource();
  single_mapping();
  ordinary_pmr_map();
  repeated_release_and_reuse();
  repeated_owners();
}
