# Direct GAME_LOADING prototype

This is an optional WinlatorXR overlay for API 33 and later. The existing APK build does not include it. The overlay reports loading for WinlatorXR's own UID using `GameManager.setGameState(new GameState(loading, MODE_UNKNOWN))`. It leaves the user's game mode alone.

To build the optional debug APK using the cached SDK and Gradle dependencies, run:

```sh
bash scripts/build-pico.sh --quad-xr --game-loading --offline
```

The APK is written to `build/wxr-quad-xr-game-loading/app/build/outputs/apk/debug/app-debug.apk`. The standard quad build uses its existing directory. `scripts/build-direct-game-loading.sh` also builds a standalone validation DEX with SDK Build Tools 35.0.0.

On a test device with the patched APK, run the normal Direct game flow in container 4. The resumed XR activity for the game shortcut `StratosSteam.desktop` watches its private `files/imagefs/home/xuser-4` directory. Create the start marker using write-and-close during the target stage, such as VFS 3/4. For an early reset, create the stop marker the same way.

```sh
adb -s "$ANDROID_SERIAL" shell -T 'run-as com.winlator.cmod sh -ec ": > files/imagefs/home/xuser-4/.stratos-direct-game-loading-once"'
adb -s "$ANDROID_SERIAL" logcat -s StratosGameLoading:I
adb -s "$ANDROID_SERIAL" shell -T 'run-as com.winlator.cmod sh -ec ": > files/imagefs/home/xuser-4/.stratos-direct-game-loading-stop"'
```

Each marker is consumed once and expires after two minutes. A report ends on explicit stop, activity pause, exit, destroy or the 30-second app timeout. An abrupt process kill can prevent the app reset callback. AOSP's loading boost has its own timeout. [GameManagerService implementation](https://android.googlesource.com/platform/frameworks/base/+/05f6991e621ff65a784ddf286691d9e4acd8a9ea/services/core/java/com/android/server/app/GameManagerService.java)

The log confirms the app submitted a state report. AOSP gates the power boost on performance mode and the vendor Power HAL controls the hardware effect. PICO OS support and any clock or load-time effect require a device trace. [Android Game State API](https://developer.android.com/games/optimize/adpf/gamemode/gamestate-api) · [AOSP loading boost](https://source.android.com/docs/core/perf/boost)
