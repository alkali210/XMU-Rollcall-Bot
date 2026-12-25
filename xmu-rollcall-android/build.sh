#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:?set ANDROID_HOME}}"
B="$SDK/build-tools/35.0.0"
JAR="$SDK/platforms/android-35/android.jar"
D="$PWD/out"; S="$PWD/app/src/main"
mkdir -p "$D/deps"; rm -rf "$D/compiled" "$D/dex" "$D/gen" "$D/pack"
mkdir -p "$D"/{compiled,dex,gen,pack}
L=()
while read -r sum path; do
  f="$D/deps/$(basename "$path")"
  if [ ! -e "$f" ]; then curl --fail --retry 2 -sSL "https://repo.maven.apache.org/maven2/$path" -o "$f"; fi
  echo "$sum  $f" | sha256sum -c - >/dev/null
  if [[ $path == org/json/* ]]; then JSON="$f"; else L+=("$f"); fi
done < build-tools/dependencies.txt
CP=$(IFS=:; echo "${L[*]}")
# AGP supplies the application ID from build.gradle. Set it explicitly for direct aapt2 builds.
sed 's/<manifest /<manifest package="app.kedian.mobile" /' "$S/AndroidManifest.xml" >"$D/AndroidManifest.xml"
"$B/aapt2" compile --dir "$S/res" -o "$D/res.zip"
"$B/aapt2" link -o "$D/base.apk" --manifest "$D/AndroidManifest.xml" -I "$JAR" --min-sdk-version 26 --target-sdk-version 35 --version-code 1 --version-name 1.0.0 -A "$S/assets" --java "$D/gen" "$D/res.zip"
mapfile -t SRC < <(find "$S/java" "$D/gen" -name '*.java' |sort)
java build-tools/Compile.java -source 8 -target 8 -Xlint:-options -encoding UTF-8 -g:source,lines -cp "$JAR:$CP" -d "$D/compiled" "${SRC[@]}"
if [[ -f tests/Check.java ]]; then
  java build-tools/Compile.java -source 8 -target 8 -Xlint:-options -encoding UTF-8 -cp "$JSON:$D/compiled:$JAR:$CP" -d "$D/test" tests/Check.java
  java -ea -cp "$D/test:$JSON:$D/compiled:$JAR:$CP" app.kedian.mobile.Check
fi
if [[ ${1:-} == check ]]; then exit 0; fi
(cd "$D/compiled"; zip -qr "$D/code.jar".tmp.zip .; mv "$D/code.jar".tmp.zip "$D/code.jar")
"$B/d8" --release --min-api 26 --lib "$JAR" --output "$D/dex" "$D/code.jar" "${L[@]}"
cp "$D/base.apk" "$D/plain.apk"
(cd "$D/pack"; unzip -oq "${L[0]}" 'okhttp3/internal/publicsuffix/*'; cp "$D"/dex/*.dex .; zip -q -r "$D/plain.apk" .)
"$B/zipalign" -f -p 4 "$D/plain.apk" "$D/aligned.apk"
: "${SIGN_FILE:=$D/local.p12}" "${SIGN_ALIAS:=kedian}"
if [[ -z ${SIGN_PASSWORD:-} ]]; then
  umask 077
  if [ ! -f "$D/.password" ]; then openssl rand -hex 24 > "$D/.password"; fi
  SIGN_PASSWORD=$(cat "$D/.password")
fi
export SIGN_PASSWORD
if [ ! -e "$SIGN_FILE" ]; then
  keytool -genkeypair -storetype PKCS12 -keystore "$SIGN_FILE" -alias "$SIGN_ALIAS" -storepass:env SIGN_PASSWORD -keypass:env SIGN_PASSWORD -keyalg RSA -keysize 3072 -validity 9900 -dname "CN=Kedian Mobile, O=Personal Build"
fi
"$B/apksigner" sign --ks "$SIGN_FILE" --ks-key-alias "$SIGN_ALIAS" --ks-pass env:SIGN_PASSWORD --v4-signing-enabled false --out "$D/Kedian.apk" "$D/aligned.apk"
"$B/apksigner" verify --verbose --print-certs "$D/Kedian.apk"
"$B/zipalign" -c -p 4 "$D/Kedian.apk"
