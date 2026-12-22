#include "RPMallocCollect.h"

#include <array>
#include <cassert>
#include <limits>
#include <string_view>

int main() {
  using namespace FEX::Windows::RPMallocCollect;
  for (const auto name : {"FlightSimulator2024.exe", "FLIGHTSIMULATOR2024.EXE", "StratosFexCollectProbe.exe"}) {
    assert(Requested(name, "0") == Mode::Control);
    assert(Requested(name, "1") == Mode::Exit);
    for (const char* value : std::array<const char*, 8> {nullptr, "", "01", "10", "exit", "2", "1 ", " 1"}) {
      assert(Requested(name, value) == Mode::Disabled);
    }
  }
  for (const auto name : {"", "steam.exe", "steamwebhelper.exe", "StratosTray.exe", "FlightSimulator2024",
                          "FlightSimulator2024.exe.old", "StratosFexCollectProbe2.exe", "C:\\StratosFexCollectProbe.exe"}) {
    assert(Requested(name, "0") == Mode::Disabled);
    assert(Requested(name, "1") == Mode::Disabled);
  }
  assert(std::wstring_view {BuildPath(0, 0).data()} == LR"(\??\C:\stratos-xr\window-fex-collect-0-0.bin)");
  assert(std::wstring_view {BuildPath(578, 134110963490009900).data()} ==
         LR"(\??\C:\stratos-xr\window-fex-collect-578-134110963490009900.bin)");
  assert(std::wstring_view {BuildPath(std::numeric_limits<uint32_t>::max(), std::numeric_limits<uint64_t>::max()).data()} ==
         LR"(\??\C:\stratos-xr\window-fex-collect-4294967295-18446744073709551615.bin)");
  Layout control {.RunMode = Mode::Control};
  control.Ready.store(Magic);
  assert(control.Ready == Magic && control.Version == 1 && static_cast<uint32_t>(control.RunMode) == 1);
  assert(control.EligibleExits == 0 && control.NonemptyCollections == 0 && control.DeferredBlocks == 0);
  assert(control.AttemptedBytes == 0 && control.DecommittedBytes == 0 && control.FailedBytes == 0);
}
