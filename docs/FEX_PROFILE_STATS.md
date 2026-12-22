# ARM64EC ProfileStats for the Bionic window build

The lifetime and core-lto DLLs retain FEX's low-overhead SHM statistics,
including raw architectural timer reads. Their separate Tracy/GPUVis
profiler is disabled. The bundled Proton 11 Bionic WCP, its prefix, and the
Winlator FEX asset contain no `libarm64ecfex.so`. The FEX asset contains the
two PE DLLs. The upstream Unixlib's POSIX shared-memory functions
`shm_open` and `shm_unlink` were also absent from the local NDK r27 API 28
Bionic libc exports. This is why enabling the existing `FEX_PROFILESTATS`
setting on this packaging gives no output.

Without the Unixlib, the original allocator returns an empty result and
FEX leaves the thread's statistics pointer null. Null slots are supported
in the counter and deallocation paths. The legacy growth path also has a
separate failure mode with a functioning Unixlib, where a failed resize
reports zero and the existing allocator can mistake the reduction for
successful growth. The private variant uses a single mapped file with
fixed capacity, so that growth path is irrelevant to it.

## Opt-in and output

- Environment variable `STRATOS_FEX_PROFILE_STATS=1` uses the private
  adapter on Wine only, on exact basenames `StratosFexProfileProbe.exe`
  and `FlightSimulator2024.exe`.
- Output is `C:\stratos-xr\window-profile-stats-v1.bin`. It uses
  exclusive `FILE_CREATE` under the already private experiment directory.
  Existing files are untouched and disable the adapter for that run.
  Successful initialization publishes its ready marker last. Mapping
  failure leaves the run without a statistics pointer and attempts to
  remove only the file created for this attempt using its owned handle.
- Each initialized adapter maps 64 KiB read/write, with room for 547 live
  emulated threads. Existing thread-creation/termination synchronization
  guards registration and retirement. An exhausted table counts the dropped
  registration and leaves that thread's statistics pointer null. A normal
  thread teardown copies its final counters into process totals before
  releasing its slot. Retired slots can be reused. The view remains owned
  by the process so it cannot be unmapped during a counter update. No new
  Java or Wine thread, code-generation hook, cache condition, exception
  handler, or per-event I/O is used.
- The private output is left behind for collection when Wine stops. A
  process killed mid-update may leave an odd epoch. Its earlier valid
  snapshot is still usable. Threads without a normal termination remain
  in the live set if the last membership snapshot completed, and a timer
  whose measured scope was still open may never have added its duration.
  Remove the temporary opt-in and restore the distinct lifetime DLL through
  the existing controller to exit the experiment.

## Private file ABI

All integers are little endian. No addresses, cache keys, account
information, application paths, or guest bytes are emitted. The on-disk
linked-list fields are offsets relative to the FEX statistics subregion.

| Offset | Contents |
| ---: | --- |
| 0 | 8-byte ready marker `STFXPRF1` |
| 8 | Six 32-bit fields: private version 1, header bytes 192, file bytes 65536, FEX header offset 4096, Windows PID, live slot capacity 547 |
| 32 | Seven 64-bit fields: timer Hz, membership epoch, started, retired, dropped, live, peak live |
| 88 | Twelve 64-bit counters accumulated from normally retired threads, in the same order as the live slots |
| 184 | Zero reserved field |
| 4096 | Stock FEX `ThreadStatsHeader` version 2 and AppType WIN_ARM64EC |
| 4160 | First stock slot, 112 bytes per slot, numbered 0 through 546 |

The membership epoch makes the reader reject torn membership snapshots.
Live counts within a registered slot continue to change while it is read,
so cross-counter totals are approximate while the target runs. The reader
verifies file size, optional Windows PID, format version, list bounds and
link cycles without opening process memory. The extracted per-thread
section contains only numeric TIDs and counters. Its totals combine
retired sums with the current live slots.

```sh
python3 -B tools/probes/fex-profile-stats/read.py /path/to/window-profile-stats-v1.bin --pid 834
```

## Identify the thread before interpreting a sample

- The file records Wine/Windows IDs. FEX registers a slot using
  `GetCurrentThreadId()` and puts `GetCurrentProcessId()` in the file header.
  For an owned application, record both from its initial guest thread
  before starting workers. To identify the GUI thread of an existing
  window, use the Wine/Windows `GetWindowThreadProcessId()` result and
  confirm the returned PID matches the file. The existing idle-window
  probe already verifies the window's owner PID and TID internally,
  although its ordinary CSV omits the IDs. A window-owning thread may
  differ from the initial guest thread or from a compute-heavy startup
  thread. [Idle-window probe](../tools/probes/idle-window.c)
- Android `/proc` and Perfetto use the kernel PID and TID. Wine's server
  keeps a distinct Unix TID alongside its Windows thread ID, and its
  `GetThreadTimes` implementation uses the Unix task to retrieve Linux
  scheduler CPU time. Compare clocks or counters only after identifying
  the same thread in both namespaces during the same process lifetime.
  Process start time and an explicit identity from the owned probe are
  preferable to matching the numeric IDs, choosing the largest counter,
  or assuming the earliest occupied slot is the same thread across
  samples. `scripts/live-probe.sh` uses `/proc/<pid>/schedstat` for the
  Android thread-group leader. `scripts/window_trace.py --main-tid`
  accepts an already identified kernel TID. If the cross-namespace join is
  unavailable, keep the Windows TID series and the Android series separate.
  [Window sampler](../scripts/live-probe.sh) · [Trace processor](../scripts/window_trace.py)

## What the counter measures

The ARM64EC tool reads `CNTVCT_EL0` with an `ISB`. Convert a ticks delta
to seconds using the recorded `CNTFRQ_EL0` frequency. This is a fixed-rate
elapsed-time counter, including descheduling and lock waits. It does not
measure retired CPU cycles. One raw tick is `1 / counter_hz` seconds.
The actual duration precision also includes the cost of the timestamp
reads and barriers, especially in the lock scopes. At 19.2 MHz a raw tick
would be about 52 ns. No frequency is assumed for the target.

The existing JIT timer measures the whole `CompileBlock` scope, including
the lookup, lock and cache work it performs. Signal, lock, and disk-lookup
timers may overlap JIT time and may overlap across threads. Do not sum
them as elapsed startup time. The existing JIT event is an attempt before
backend compilation, including retries and races. Disk hit/miss count
their original FEX lookup/install branches. The statistics do not
classify every dispatcher hit or provide per-symbol CPU attribution.

## Offline reproduction and tests

```sh
bash tools/probes/fex-profile-stats/build.sh
bash tools/probes/fex-profile-stats/test.sh
```

The build script verifies the pinned lifetime PE, copies its source into an
independent `build/profile-stats-*` directory and applies the supplied
patch. It compares PE headers, imports, exports, and alignment with lifetime,
and verifies the fixed candidate SHA-256, Wine builtin stamp and private
marker. The host test applies the same patch to a temporary overlay and compiles
the actual FEX slot allocator with Clang ASan and UBSan. It verifies the
allowlist, all 547 slots, overflow, retirement and reuse, and feeds the
generated samples to the extractor. LeakSanitizer was disabled for the
host sandbox. Test inputs cover wrong PID, truncated file, symlink, invalid
version, epoch and slot bounds, and cyclic slot links. On PICO, the isolated Wine Bionic worker test produced all 48 expected
x86-64 results. Of 49 started threads, 48 retired and one remained live.
The counter reported 28 JIT attempts and 385,297 ticks at 19.2 MHz, or 20.07 ms
accumulated in the measured scope. The test completed in 30.22 ms. Its
`enabled: false` field refers to rpmalloc exit collection. This single run
verifies mapping and collection, and does not estimate instrumentation overhead.

## Reproducing a capture

Use the idle isolated window prefix with the lifetime build installed and a
verified device selected via ANDROID_SERIAL. No other device uses this Steam
session during a run.

```sh
python3 -B scripts/window_fex.py install-profile-stats
python3 -B scripts/fex_collect_probe.py profile-stats
# Once the worker has exited and Wine is idle, use the PID returned by the probe.
python3 -B scripts/fex_profile_device.py --wine-pid "$probe_pid" archive
python3 -B scripts/window_1080.py install --fex-profile-stats --pace --wsi
python3 -B scripts/window_1080.py launch --steam-tray --fex-profile-stats --pace --wsi --gpu-color --conversion-meta
python3 -B scripts/pico_boot.py --pid "$android_pid" --cache-state warm --expect-build 27379955 --record "$run"
python3 -B scripts/fex_profile_device.py --wine-pid "$wine_pid" capture "$run" "$dir/s001.bin"
# Repeat capture using new numbered filenames, then compare within one run.
python3 -B scripts/profile_stats_delta.py "$dir"/s*.bin
# After game exit, cloud sync, Steam exit and an idle prefix
python3 -B scripts/fex_profile_device.py --wine-pid "$wine_pid" archive
python3 -B scripts/window_fex.py install-lifetime
```

The Windows PID is a little-endian uint32 at byte 24 of the newly created
file. Cross-check it with the current window-present filename and chain
creation clock before using samples as game results. A newly launched
process may exit before the first swapchain. The adapter never reuses an
existing output, so archive it before another attempt. Capture checks the
app-private file, candidate DLL, device epoch before, within and after the
read, and Android PID, start tick and build around it. The two local files
are staged in a private directory and linked without overwriting existing
results. Delta analysis checks the sidecar, clock bounds and digest. It
rejects discontinuities and flags lost registrations. Exclude any interval
with incomplete coverage from performance conclusions. Neither a Wine PID nor a
Windows TID should be treated as an Android TID.

[Private adapter patch](../patches/fex/window-profile-stats.patch) ·
[Reader](../tools/probes/fex-profile-stats/read.py) ·
[Host checks](../tools/probes/fex-profile-stats/test.sh)

`build/profile-stats-current` points to a checked candidate with SHA-256
`b4553cf045e194830f7cd78a4c26e34de8c283286b347967c5d539bd32d35092`.
