# FEX ProfileStats cause counters

The incremental diagnostic starts from the checked ARM64EC ProfileStats build.
It records process-wide aggregate counters alongside the existing per-thread
statistics. The same Wine-only allowlist and exact
`STRATOS_FEX_PROFILE_STATS=1` opt-in apply. The same exclusive
`C:\stratos-xr\window-profile-stats-v1.bin` creation protects previous
captures. The original ProfileStats reader continues to read its existing
header and thread slots.

The extension starts at byte 256 of that 64 KiB file. It uses little-endian
`<8sII16Q` with magic `STFXWHY1`, version 1, and size 144. The producer
initializes the causes extension before publishing the original profile's
ready marker. Process-wide counters are aligned, lock-free 64-bit atomics.
Paired increments can be observed at different instants during a live read.
The per-thread epoch only protects membership in the existing profile data.

| Order | Counter | Observation |
| ---: | --- | --- |
| 0 | `lookup` | Entry to the original `DiskCache.Lookup` call after the in-memory miss and debug guard. Includes calls that return immediately when disk reading or a lookup mode is disabled. |
| 1 | `skipped_exec` | The original debug guard bypassed the disk call with no active data watchpoint. |
| 2 | `skipped_watch` | The same bypass with `NumWatch > 0`. A mixed exec/watch state is counted here once. |
| 3 | `debug_enter` | Effective debug register change from inactive to active. |
| 4 | `debug_leave` | Effective debug register change from active to inactive. |
| 5 | `debug_change` | A different effective breakpoint set while already active. |
| 6 | `private_alloc` | A private code-buffer generation created with a valid mapping, including replacement generations. |
| 7 | `shared_alloc` | A shared code-buffer generation created with a valid mapping. |
| 8 | `private_bytes` | Sum of private generations' allocated capacities in bytes, including their guard pages. |
| 9 | `full_flush` | The original code-buffer allocator did not fit a request and triggered the existing cache refresh. Includes requests from fresh emission and disk cache installation. |
| 10 | `ir_success` | `CompileCode` obtained valid IR. Includes recompilations and attempts that later lose a compile race. |
| 11 | `guest_instructions` | Sum of FEX's existing `TotalInstructions` for those valid IR results. |
| 12 | `one_instruction` | These valid IR results for which FEX counted exactly one guest instruction. |
| 13 | `code_bytes` | Bytes in freshly emitted JIT blocks after placing them in the code cache, including block metadata and alignment. |
| 14 | `private_full` | Capacity-triggered refreshes that occurred in the backend's existing private-buffer mode. |
| 15 | `other_flush` | Calls to the ordinary clear-cache entrypoint outside the capacity retry branch, including effective debug changes and cache validation. |

One thread can remain in private-buffer mode after its effective debug
registers return to inactive, so private capacity and skip counters measure
different things. Reserved capacity is cumulative across retired
generations. Counters cover events after the private mapping attaches and
can miss early initialization before that point, such as the initial
maximum shared allocation when the existing WIP offline-code-cache mode
is enabled. Range invalidation has its separate original entrypoint.
The extension writes only the counters listed here and the format header.

## Offline reproduction

```sh
bash tools/probes/fex-profile-stats/build-causes.sh
bash tools/probes/fex-profile-stats/test-causes.sh
python3 -B tools/probes/fex-profile-stats/read.py /path/to/window-profile-stats-v1.bin --pid 834
```

The build checks the SHA-256 of `build/profile-stats-current`, applies
the incremental patch in a fresh `build/profile-causes-*` directory,
then checks the PE import/export surface, alignment, original
ProfileStats marker, Wine builtin stamp and candidate SHA-256.
The candidate SHA-256 is
`d59019586f7b653c289a4ff32905037a79f1ff99bcf29d9e18d35197b9ac810b`.

The host test runs with ASan and UBSan and checks disabled collection,
concurrent increments, all 16 counter positions, the original profile
reader, and malformed files. ASan leak checks are disabled in the sandbox.
The checked build does not exercise Wine on Android. Installing or
launching the candidate is outside the offline test.

[Incremental patch](../patches/fex/window-profile-causes.patch) ·
[Original ProfileStats format](FEX_PROFILE_STATS.md)

## PICO test and collection

The isolated worker probe on Wine Bionic verified 48 worker results.
It reported 49 started, 48 retired and one live thread. The extension
counted 29 disk lookup entries, 29 successful IR builds, 461 guest
instructions, 12 single-instruction blocks, 8,528 emitted bytes and one
shared allocation. The probe disables disk caching, so its 29 lookup
entries include the normal early return. None imply physical disk I/O.

Follow the [original capture procedure](FEX_PROFILE_STATS.md#reproducing-a-capture)
with the checked output directory selected as `build/profile-causes-current`.
Keep the prefix idle for installation and archival. Use a fresh output after
every process, including any that stops before its first swapchain.

```sh
python3 -B scripts/window_fex.py install-profile-causes
python3 -B scripts/fex_collect_probe.py profile-causes
# Once Wine is idle
python3 -B scripts/fex_profile_device.py --mode profile-causes --wine-pid "$probe_pid" archive
python3 -B scripts/window_1080.py install --fex-profile-causes --pace --wsi
python3 -B scripts/window_1080.py launch --steam-tray --fex-profile-causes --pace --wsi --gpu-color --conversion-meta
# After recording the boot and checking both game PIDs
python3 -B scripts/fex_profile_device.py --mode profile-causes --wine-pid "$wine_pid" capture "$run" "$dir/s001.bin"
# Repeat with fresh filenames and match the Windows TID using scripts/live-probe.sh window
python3 -B scripts/profile_stats_delta.py --wine-tid "$tid" "$dir"/s*.bin
# After game and client shutdown
python3 -B scripts/fex_profile_device.py --mode profile-causes --wine-pid "$wine_pid" archive
python3 -B scripts/window_fex.py install-lifetime
```

An old profile and the extended profile have distinct DLL checksums.
The collector checks both the selected DLL and presence of the expected
extension. Only pairs that both have the extension produce extended
deltas. The optional selected thread affects the original thread fields.
Cause counters always cover the entire process.
