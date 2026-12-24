#!/usr/bin/env bash
# Separate test package. No app permissions, Wine prefix or game data.
set -euo pipefail
cd "$(dirname "$0")/.."
sdk=${ANDROID_SDK_ROOT:-$PWD/build/android-sdk}
tools=$sdk/build-tools/34.0.0
ndk=$sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64
out=$PWD/build/waitv-app
mkdir -p "$out/lib/arm64-v8a"
"$ndk/bin/aarch64-linux-android28-clang" -Wall -Werror -fPIC -shared -O2 \
    -DSTRATOS_APP_PROBE tools/android/futex_waitv_probe.c -landroid -llog -o "$out/lib/arm64-v8a/libwaitv.so"
cd "$out"
cat >AndroidManifest.xml <<'XML'
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.stratosxr.waitvprobe">
    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="28"/>
    <application android:hasCode="false" android:allowBackup="false" android:debuggable="true">
        <activity android:name="android.app.NativeActivity" android:exported="true">
            <meta-data android:name="android.app.lib_name" android:value="waitv"/>
        </activity>
    </application>
</manifest>
XML
"$tools/aapt2" link -I "$sdk/platforms/android-34/android.jar" --manifest AndroidManifest.xml -o probe.zip
jar uf probe.zip lib/arm64-v8a/libwaitv.so
"$tools/zipalign" -f 4 probe.zip aligned.apk
"$tools/apksigner" sign --ks "$HOME/.android/debug.keystore" --ks-pass pass:android \
    --out waitv.apk aligned.apk
"$tools/apksigner" verify waitv.apk
