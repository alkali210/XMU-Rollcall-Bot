#!/usr/bin/env bash
# Build the isolated test runner. Use only with a fresh emulator installed from build.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:?set ANDROID_HOME}}"; B="$SDK/build-tools/35.0.0"
JAR="$SDK/platforms/android-35/android.jar"; D="$PWD/out"
mkdir -p "$D/runner"/{classes,dex}
cat > "$D/runner/AndroidManifest.xml" <<'XML'
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="app.kedian.mobile.probes">
    <application android:label="Kedian checks" android:allowBackup="false"/>
    <instrumentation android:name="app.kedian.mobile.DeviceChecks" android:targetPackage="app.kedian.mobile"/>
</manifest>
XML
"$B/aapt2" link -o "$D/runner/test.apk" --manifest "$D/runner/AndroidManifest.xml" -I "$JAR" --min-sdk-version 26 --target-sdk-version 35
CP=$(printf ":%s" "$D"/deps/*.jar)
java build-tools/Compile.java -source 8 -target 8 -Xlint:-options -encoding UTF-8 -cp "$JAR:$D/compiled$CP" -d "$D/runner/classes" tests/*.java
(cd "$D/runner/classes"; zip -qr "$D/runner/test.jar" .)
"$B/d8" --min-api 26 --lib "$JAR" --classpath "$D/code.jar" --output "$D/runner/dex" "$D/runner/test.jar"
(cd "$D/runner/dex"; zip -q "$D/runner/test.apk" classes.dex)
"$B/zipalign" -f 4 "$D/runner/test.apk" "$D/runner/aligned.apk"
if [[ -z ${SIGN_PASSWORD:-} ]]; then SIGN_PASSWORD=$(cat "$D/.password");fi
export SIGN_PASSWORD
"$B/apksigner" sign --ks "${SIGN_FILE:-$D/local.p12}" --ks-key-alias "${SIGN_ALIAS:-kedian}" --ks-pass env:SIGN_PASSWORD --v4-signing-enabled false --out "$D/test.apk" "$D/runner/aligned.apk"
