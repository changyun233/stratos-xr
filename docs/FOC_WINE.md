# FOC host Wine lab

`scripts/build-foc-wine.sh` builds a headless ARM64 Linux Wine loader and wineserver with ARM64/ARM64EC Windows modules for the local FEX offline-cache probe. It reads Wine commit `957ac7cfa4f533fe995b3cccdddf9646b25f16f0` from `external/Proton/wine`. The source export, generated files, native tools, cross build, and prefix live in a new `build/foc-wine-XXXXXXXX` directory on each run.

Use the repo's `scripts/sync-submodules.sh --with-wine` if the pinned source is missing. The build host needs x86-64 Linux, an `aarch64-linux-gnu-gcc` toolchain with its ARM64 sysroot, llvm-mingw with AArch64 and ARM64EC support, GNU make, Autotools, Bison, Flex, Perl, Python 3, Git, tar and patch. To run on x86-64, use a host where ARM64 ELF execution already works through QEMU user-mode binfmt. The script uses the existing toolchain at `build/fibers/toolchain` unless `LLVM_MINGW_ROOT` is set.

```sh
scripts/build-foc-wine.sh
# Optional overrides
FOC_WINE_JOBS=4 LLVM_MINGW_ROOT=/path/to/llvm-mingw scripts/build-foc-wine.sh
```

The build runs the Wine protocol, spec and Vulkan generators in the export, applies the repo's current-thread patch there, and builds native host tools and NLS data before cross-compiling the probe's runtime targets. The Win32u OpenGL object gets a target-specific EGL SONAME definition for the headless Linux build. The stage logs `generate.log`, `native.log`, `arm.log` and `prefix.log` are in the printed output directory.

## Run a probe

Source the generated `env` in a separate Bash shell. It exports the paths to the ARM64 launcher and wineserver, the experiment prefix, the QEMU sysroot and CPU settings, and the settings for server-side synchronization.

```bash
source /path/to/build/foc-wine-XXXXXXXX/env
cp /path/to/libarm64ecfex.dll "$WINEPREFIX/drive_c/windows/system32/"
cp /path/to/your/probe.exe "$WINEPREFIX/drive_c/"
"$WINESERVER" -p300
"$WINELOADER" 'C:\windows\system32\wineboot.exe'
FEX_ENABLECODECACHINGWIP=0 "$WINELOADER" 'C:\probe.exe'
"$WINESERVER" -k
"$WINESERVER" -w
```

The supplied prefix has a local C: mapping, `.update-timestamp` set to `disable`, and the ARM64X DLLs and Wineboot dependencies already staged. Run Wineboot once per wineserver process for the volatile CPU registry keys that FEX reads. Keep that wineserver alive until the probe finishes. Use a fresh build directory when a test needs a fresh prefix.

For a host sandbox, bind the lab build and an isolated temporary directory, along with the read-only host runtime and `/sys/devices/system/cpu`. Wine uses the CPU topology to populate the volatile registry keys. Keep the Wineboot and probe processes in the same sandbox session so they share the wineserver.

The script builds the host Wine runtime. The FEX DLL and probe are separate experiment inputs, and the host build output is for local use.

## Run the host acceptance series

Build the paired FEX DLL and compiler and the FOC probes before running acceptance. Pass the paired build directory and the Wine lab directory printed by their build commands.

```sh
python3 -B scripts/run_foc_host.py \
    build/aot-foc-XXXXXXXX build/foc-wine-XXXXXXXX build/foc-host-result
```

Use a fresh results directory for each run. The runner uses Bubblewrap to launch the full series in one network-isolated namespace. It requires an existing ARM64 QEMU user-mode interpreter registration. The paired binaries, caller's Wine build and fixture executables are mounted read-only. The output holds per-stage logs, a copy of the Wine prefix and the parsed `report.json`. Keep these output directories under `build/`.

Pass `--wide` to use both probe executables from `build/foc-probe-wide/`. `--timeout` overrides the per-process timeout in seconds.

```sh
python3 -B -m unittest discover -s tests -p test_run_foc_host.py
```

## Check partial FXCC coverage

Use `--partial` to verify that a read-only FXCC can supply compiled entries while the same PE falls back to JIT for entries outside the training input. The build produces a separate 256-target probe. The runner uses one copy of its original PE throughout. It records a full-input JIT control, captures the half input, and generates FXCC from the half-input CodeMap. The compiler consumes pending CodeMap entries, so the runner restores those captured bytes before replay to check preservation against a nonempty CodeMap.

```sh
scripts/build-foc-probe.sh --partial
python3 -B scripts/run_foc_host.py \
    build/aot-foc-jSV74JnI build/foc-wine-6ZXsrVCo build/foc-partial-result --partial
```

With this pair, the JIT control executed 258 guest entries and half-input capture recorded 130. Both half- and full-input read-only replay installed 138 FXCC entries. Half-input replay needed zero new JIT entries. Full-input replay JIT-compiled the 128 entry addresses unique to the full-input control, and returned the expected checksum `fdb9a64370ceffdf`. The CodeMap and FXCC remained byte-identical across both replays. These results check coverage and correctness for the self-test PE. The runner does not measure timing.
