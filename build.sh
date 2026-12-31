#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
sdk=${SDK_DIR:-/tmp/opencode/songsearch-sdk}
export JAVA_HOME="$sdk/jdk"
export PATH="$JAVA_HOME/bin:$PATH"
tools=$(dirname "$(find "$sdk" -name aapt2 -type f -print -quit)")
platform=$(find "$sdk" -name android.jar -type f -print -quit)
umask 077
mkdir -p build/classes
javac --release 8 -cp "$platform" -d build/classes Player.java
"$tools/d8" --min-api 29 --lib "$platform" --output build build/classes/in/petalbit/songsearch/*.class
"$tools/aapt2" link -I "$platform" --manifest AndroidManifest.xml -o build/bare.apk
(cd build && zip -q bare.apk classes.dex)
"$tools/zipalign" -f 4 build/bare.apk build/aligned.apk
if [[ ! -e build/local.jks ]]; then
    keytool -genkeypair -alias local -keystore build/local.jks -storepass android \
        -keypass android -keyalg RSA -keysize 2048 -validity 3650 -dname "CN=Songsearch Local"
fi
"$tools/apksigner" sign --ks build/local.jks --ks-pass pass:android \
    --out build/songsearch.apk build/aligned.apk
"$tools/apksigner" verify build/songsearch.apk
