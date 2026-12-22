// SPDX-License-Identifier: MIT
#pragma once

#include <ankerl/unordered_dense.h>

// Reuse the host cache-layout doubles, with the production link record layout
// and a dense hash map whose erase moves entries as it does in FEX.
#define ExitFunctionLinkData LayoutLinkData
#define BlockDelinkerFunc LayoutDelinker
#define robin_map layout_robin_map
#include "../fex-layout/layout-test-fixture.h"
#undef robin_map
#undef BlockDelinkerFunc
#undef ExitFunctionLinkData

namespace fextl {
template<class Key, class T> using robin_map = ankerl::unordered_dense::map<Key, T>;
}

namespace FEXCore::Context {
struct [[gnu::packed]] ExitFunctionLinkData {
  uint64_t HostCode;
  uint64_t GuestRIP;
  int64_t CallerOffset;
};
static_assert(sizeof(ExitFunctionLinkData) == 24);
using BlockDelinkerFunc = void (*)(ExitFunctionLinkData*);
}
