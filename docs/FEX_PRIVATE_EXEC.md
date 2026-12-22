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
