# Reusing the Sedona checkpoint on PICO

Run from the repository root with ANDROID_SERIAL set to the verified headset.
The helper expects the sibling msfs2024-tuning source tree, its original
checkpoints/20261212-183252 files and LLVM (clang, llvm-dlltool, lld-link).
It verifies the source and fixture hashes before use. The desktop binaries
and drive mappings are unused. Only the isolated xuser-4 prefix is supported.

Follow the [Direct setup](DIRECT_PICO.md) and run the four-view sample.
After Wine exits, use `python3 -B scripts/xr_direct.py --game-webview` with
an already linked account and select Start. For VR go directly to the
[VR instructions](#vr-trial).
Wait for the main menu before running the 2D commands below. Keep the aircraft
stationary. Do not issue a second load while terrain is streaming.

```sh
python3 -B scripts/sedona.py read
python3 -B scripts/sedona.py load
# Wait for terrain, weather and the simulation clock to settle.
python3 -B scripts/sedona.py read
python3 -B scripts/sedona.py cockpit
python3 -B scripts/sedona.py read
```

Read prints the last S row in the sibling reader's CSV format. The load
command requires six menu samples. Cockpit checks the C172, ground position,
heading, weather, stationary simulation and clock before requesting the
parking brake, noon and camera 2. Check the returned telemetry and headset
image after each request. A successful request alone does not confirm the
scene or camera. Never count static scene frame rates as dynamic flight.

Use the in-app WinHandler path for SimConnect. In this session an independent
adb run-as Wine client returned success from Open but never delivered the
OPEN message. Calling FlightLoad prematurely faulted in the probe. The app
client received OPEN using the default pipe without a SimConnect.cfg file.
Changes to the simulator's TCP ports are unnecessary.

### Flat-screen trial

The first flat-screen load reached the KSEZ runway at 34.852886, -111.783089,
4828.80 ft and heading 225.589 degrees with motion off. About 54 seconds
after the request the PICO GPU recovery service logged GPU no-retire
(0x00A00100) and sent SIGKILL to the game. The previous MemAvailable sample
was 1140 MiB. The kill log identifies GPU recovery, not an established LMKD
event.

### VR trial

For the successful VR test the original SimConnect.xml was restored and no
client port override was used. The installed FEX was oryon-10x without the
additional profiling flags. The temporary vr_profile.py apply --light-mirror
settings changed only PrimaryScaling (1.00 to 0.70) and PrimaryScalingVR
(1.20 to 0.75). AntiAliasingVR stayed OFF. Original settings were restored
after normal shutdown. One restart exited before swapchain creation.

Start with the flat main menu visible in the headset. Wait for the view to settle before requesting telemetry again.
The camera state can remain 31 during the transition, even after the time
and parking brake change. Recheck the scene before retrying cockpit.

```sh
bash scripts/live-probe.sh toggle-vr
bash scripts/live-probe.sh center-vr
python3 -B scripts/sedona.py load --vr
# Wait for the terrain to load and at least 26 seconds of simulation time.
python3 -B scripts/sedona.py cockpit --vr
# Wait for GAME_PLAY and camera 2. This command only reads telemetry.
python3 -B scripts/sedona.py verify --vr
```

The load command started at 10:19:56 device time. The VR loading screen
showed the runway before entering the cockpit. Two cockpit requests were
accepted. At 10:23:28–36 the probe confirmed camera 2, IS IN VR 1, parking
brake 1, motion 0, 34.852886 / -111.783089, 4828.806 ft and 225.589°.
The spatial capture showed the instrument panel and runway. The new verify
predicate passed only that final read out of six captured read rows.

From 10:23:23.668 to 10:23:45.707 the host draw count rose from 965 to 984,
or **0.86 new draws/s**. The larger xrEndFrame count includes repeated
images. MemAvailable reached 400 MiB during the transition, with about
5.7 GiB game swap. The 1.2 GiB flight margin was not met. This is a
functional static cockpit check only. No takeoff was attempted.

### Quad-Views 10x profile preparation

After updating the host APK (`bash scripts/build-pico.sh --quad-xr --offline`)
and re-verifying the four-view `hello_xr` sample, apply the Quad-Views low-load
profile before launching the clean `--10x` session (which enables 3-ring AHB
buffering and 2D mirror sleep while keeping `--vfs-cache`, `--spirv-cache`,
and FEX profiling counters disabled):

```sh
python3 -B scripts/vr_profile.py apply --quad-10x
python3 -B scripts/xr_direct.py --game-webview --10x
```

Always restore `UserCfg.opt` via `python3 -B scripts/vr_profile.py restore`
after normal shutdown and `wineserver` exit.
