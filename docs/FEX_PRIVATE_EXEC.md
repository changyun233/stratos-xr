# Selective FEX invalidation in the isolated 2D profile

Build on the [extended counters](FEX_PROFILE_CAUSES.md) with an unmodified pinned
input DLL and the local matching patched FEX tree. Build products stay in build/.
The launcher checks the hash of the rollback build as well as the candidate.

```sh
bash tools/probes/fex-exec-test/build-fex.sh
# Set build/private-exec-current to the build directory printed on success.
bash tools/probes/fex-exec-test/build.sh
bash tests/fex-exec-pages/test-exec-pages.sh
python3 -B -m unittest tests.test_window_fex tests.test_window_1080 tests.test_fex_exec_probe tests.test_fex_profile_device tests.test_profile_stats_delta
```

## Eligibility and recovery

Both the Wine-only profile allowlist, a newly created statistics page and the
explicit opt-in STRATOS_FEX_EXEC_PAGES=1 are required. Ordinary sessions retain
the original invalidation path. With the experiment enabled only a transition
between two execution-only configurations on the same private generation can
retain code. Entry, exit, watchpoints, suspended signal references or uncertain
ownership still clear everything. The original exception logic, register
normalization, JIT checks, disk cache restrictions, code capacity and memory
ordering remain in force.

Validate the whole L3 map under its usual write lock before mutating entries.
Treat every guest page of both old and new configurations as affected. Check
the pages of every entry in a compilation unit. Erase all matching and
superseded keys, including all incoming edges, via the existing delinker.
The pinned dense map fills holes from the tail, so a descending scan needs no
temporary growing list. A missing ledger or inconsistent link takes the
original complete clear path. Immediately before publishing a private direct
link, recheck its destination under the existing locks. A concurrent invalidation
returns control to the dispatcher.

Reset L1/L2 and the return stack. Keep the local page index on successful
partial changes. A retained direct link can visit its target without redoing a
lookup. A later SMC invalidation must still see the target and clear the return
stack. The test covers this case with L2 enabled and disabled. Full resets
clear the local index as before.

## Device evidence and reproduction

Select the target with ANDROID_SERIAL. Use the existing test prefix with a
verified rollback backup. Each install requires an idle Wine prefix. For each
probe, allow it to exit and stop only idle services before archiving. Preserve
the numeric report in a new directory in the private backup folder after
checking its exact length and digest. Both reports and the stats page are
created exclusively. The second trial must not reuse files from the first.

```sh
python3 -B scripts/window_fex.py install-profile-causes
python3 -B scripts/fex_exec_probe.py profile-causes
# After idle, supply the PID reported above.
python3 -B scripts/fex_profile_device.py --mode profile-causes --wine-pid 300 archive
# Archive exec-pages-test.bin separately with the verified digest.
python3 -B scripts/window_fex.py install-lifetime
python3 -B scripts/window_fex.py install-private-exec
python3 -B scripts/fex_exec_probe.py private-exec
# Archive again after idle. The observed probe PID here was also 300.
python3 -B scripts/fex_profile_device.py --mode private-exec --wine-pid 300 archive
```

The successful private build reproduced twice with SHA-256
`03159f369a4e87c7c4ee9b6da5aaf7f229dadebdf086aac582731a98b343b63a`.
The same [v2 fixture](../tools/probes/fex-exec-test/PROBE.md) produced the
same 112 bytes on the control and candidate, SHA-256
`759b4c1d6de26be1af252f182ad831b2875378ab979bed02df10b1891db2e5a9`.
This confirms 1,040 calls, 208 expected events, 24 explicit instruction-cache
flushes and sum 605800. The original RF test had an additional event on the
control. The v2 test isolates the cache change. RF continuation, nested signals
and concurrent SMC remain outside its coverage.

| PICO fixture measurement | Control | Candidate |
| --- | ---: | ---: |
| Effective register changes | 96 | 96 |
| Full resets outside capacity | 96 | 32 |
| Accepted partial changes | 0 | 64 |
| IR successes | 4571 | 3435 |
| Emitted bytes | 3348320 | 1884384 |
| Capacity resets | 0 | 0 |

The decisions extension uses byte 512 within the existing 64 KiB profile.
The header is little-endian `<8sII12Q` with magic STFXEPX1, version 1, length
112 bytes. See the EXEC_COUNTERS list in the reader for exact ordering.
`partial` counts accepted changes, then ten independent rejection categories
follow. `link_retry` measures stale link publication retries separately from
the change decisions. A successful probe does not quantify game startup.

```sh
python3 -B scripts/window_1080.py install --fex-private-exec --pace --wsi
python3 -B scripts/window_1080.py launch --steam-tray --fex-private-exec --pace --wsi --gpu-color --conversion-meta
# Roll back after normal exit, synchronization and archival.
python3 -B scripts/window_fex.py install-lifetime
```

## Direct VR and the Oryon link registry experiment

Selective invalidation in the Oryon builds requires both `STRATOS_FEX_PROFILE_STATS=1` and
`STRATOS_FEX_EXEC_PAGES=1`. The DLL creates a new private counter file before
it can enable selective invalidation. A stale file prevents a new run.
Direct verifies the pinned DLL, requires an unused counter path, and checks
the STFXEPX1 header against the Win32 game PID after swapchain creation.
A valid header with zero partial changes confirms initialization only.

The optional `oryon-recycle` build differs from `oryon-10x` by
[one patch](../patches/fex/block-links-recycle.patch). Each GuestToHostMap
reuses erased link nodes of the same size and alignment under its write lock.
A full clear destroys the registry and returns its arena except for an initial
4 KiB page. Code buffers, invalidation criteria and delinker callbacks are
unchanged. Separate maps do not share free lists. Neither Direct mode
requests relaxed TSO, JSC JIT, disk cache or a desktop Steam client.

### Local comparison on 2026-12-24

Two builds of the ARM64EC recycle candidate produced the same DLL SHA-256
`9e708ff42e2e6965345867cd15d87e11d6e63241827517eb193730bb3d7da543`.
The host test compiles each build's actual FEX lookup code on x86-64 Linux.
The synthetic test inserts 120,000 links per batch into the same map for 32
batches. RSS covers only the named FEXMem_BlockLinks mappings at the end.
Times are medians of thread CPU time for insertion plus removal per batch.

| Removal | Original RSS KiB | Recycle RSS KiB | Original ms | Recycle ms |
| --- | ---: | ---: | ---: | ---: |
| Per destination | 211576 | 8028 | 7.921 | 7.026 |
| Entire registry | 211576 | 4 | 5.810 | 6.698 |

Full clear alone increased from 0.0004 to 0.7883 ms while holding the write
lock. This tradeoff needs on-device measurements before changing defaults.
The fixture never executes guest code. These figures cannot estimate game
PSS, JIT rate or VR frame time.

```sh
bash scripts/build-window-fex.sh oryon-10x
bash scripts/build-window-fex.sh oryon-recycle
python3 -B tests/fex-recycle/run.py
```

### Reproducing the device comparison

Use the isolated xuser-4 lifetime baseline with the original backup and
installation marker present. For each build, start idle, verify the existing
exception fixture, archive both outputs after Wine exits, then repeat the
[Direct D3D12 sample](DIRECT_PICO.md) before the game. Example for the candidate
with ANDROID_SERIAL set to the authorized headset and a fresh output path.

```sh
mode=oryon-recycle
python3 -B scripts/window_fex.py install-"$mode"
python3 -B scripts/fex_exec_probe.py "$mode"
# After idle, archive the fixture and counters as above using its own PID.
python3 -B scripts/xr_direct.py
# Wait for the sample and wineserver to exit.
python3 -B scripts/xr_direct.py --game-webview --fex-mode "$mode"
python3 -B scripts/pico_boot.py --record build/direct-runs/recycle-boot.json
# Use the Wine PID printed by xr_direct.py for this launch.
python3 -B scripts/fex_profile_device.py --mode "$mode" --wine-pid "$wine_pid" watch \
  build/direct-runs/recycle-boot.json build/direct-runs/recycle-samples \
  --count 30 --interval 12 > build/direct-runs/recycle-samples.txt
# After normal shutdown and sync, archive before changing the DLL.
python3 -B scripts/fex_profile_device.py --mode "$mode" --wine-pid "$wine_pid" archive
python3 -B scripts/window_fex.py install-lifetime
```

Use distinct output paths for each run. Compare counter deltas across the
same mount boundaries, including emitted bytes, IR successes, partial changes
and full flushes. Check PSS and SwapPss alongside host draw timestamps.
The watch command creates a new directory and preserves the raw counter
exports with their clock bounds. Each stdout row pairs an export with the
following process-wide smaps rollup. Capture time adds to the interval.
The memory readings exclude other processes and do not isolate FEX.

### PICO Space Pro, 2026-12-24

Both builds passed the private execution probe with the same digest,
64 partial invalidations, 32 full invalidations, 3,435 successful IR
translations and 1,884,384 emitted bytes. Both ran the four-view D3D12
sample. The last sample reports gave 73.83 FPS and 14.46 ms P95 for
recycle, 74.13 FPS and 14.31 ms P95 for 10x.

The MSFS Steam runs used the lightweight client and WebView, with no desktop
Steam CEF. Both verified the map shim and 4096/5120 MiB DXGI limits. In the
game, select Start, enter the main menu, toggle VR and recenter. The game
requested two 960 × 888 swapchains (format 29). This does not demonstrate
four-view MSFS rendering.

| Measurement | oryon-10x | oryon-recycle |
| --- | ---: | ---: |
| Fourth VFS list, seconds | 92.0335 | 88.7327 |
| First to 900th new host draw in VR menu, seconds | 76.682 | 76.878 |
| New draws/s, 899 intervals | 11.72 | 11.69 |
| Lowest sampled menu MemAvailable, MiB | 1861 | 1684 |
| Median game PSS, MiB | 1468.8 | 2137.9 |
| Median game SwapPss, MiB | 4970.8 | 4485.7 |
| Median paired PSS + SwapPss, MiB | 6439.3 | 6623.5 |
| Successful IR translations between first and last menu samples | 443 | 40 |
| Aggregate CompileBlock timer over those samples, seconds | 1.249 | 1.150 |
| Time between those samples, seconds | 64.01 | 63.20 |

Each column is one launch, with six memory samples in the draw window.
The candidate ran first and spent longer at the Start screen. VR started
at process age 466 s vs 307 s. Different paging histories and outstanding
work confound the comparison. The paired sum represents process memory
including swapped pages. It is not physical RAM usage. CompileBlock includes
lookups and synchronization across threads. Neither run dropped counters.
Both reached the C172 free-flight map. Candidate MemAvailable briefly fell
to 1192 MiB there. These numbers exclude cockpit and flight rendering.

Keep recycle opt-in. The allocation fixture shows a benefit under repeated
link churn, but this game sample shows no observed reduction in process
footprint or improvement in draw rate. Repeat with matched launch timing
and a fixed scene before drawing conclusions about translation cost.
