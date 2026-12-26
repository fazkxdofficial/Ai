#!/usr/bin/env bash
# Builds a signed, installable APK using only JDK + Android SDK build tools.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
BUILD="$HERE/build"
ANDROID_JAR="${ANDROID_JAR:-/data/data/com.termux/files/usr/tmp/opencode/android-sdk/android.jar}"
AAPT2="${AAPT2:-aapt2}"
APKSIGNER_JAR="${APKSIGNER_JAR:-/data/data/com.termux/files/usr/share/java/apksigner.jar}"

if [ ! -f "$ANDROID_JAR" ]; then
  echo "ANDROID_JAR not found at $ANDROID_JAR" >&2
  echo "Download platform-36_r02.zip from https://dl.google.com/android/repository/ and set ANDROID_JAR" >&2
  exit 1
fi

rm -rf "$BUILD"
mkdir -p "$BUILD/obj" "$BUILD/dex" "$BUILD/gen"

echo "[1/6] Compiling resources"
"$AAPT2" compile --dir "$HERE/res" -o "$BUILD/resources.zip"

echo "[2/6] Linking manifest and generating R.java"
"$AAPT2" link \
  -I "$ANDROID_JAR" \
  --manifest "$HERE/AndroidManifest.xml" \
  --java "$BUILD/gen" \
  --auto-add-overlay \
  -o "$BUILD/base.apk" \
  "$BUILD/resources.zip"

echo "[3/6] Compiling Java"
{
  find "$BUILD/gen" -name '*.java'
  find "$HERE/src" -name '*.java'
} > "$BUILD/sources.txt"
javac -source 8 -target 8 -cp "$ANDROID_JAR" -d "$BUILD/obj" @"$BUILD/sources.txt"

echo "[4/6] Dexing"
find "$BUILD/obj" -name '*.class' > "$BUILD/classes.txt"
d8 --lib "$ANDROID_JAR" --output "$BUILD/dex" @"$BUILD/classes.txt"

echo "[5/6] Packaging APK"
cp "$BUILD/base.apk" "$BUILD/unsigned.apk"
(cd "$BUILD/dex" && zip -q "$BUILD/unsigned.apk" classes.dex)
(cd "$HERE/assets" && zip -q -r "$BUILD/unsigned.apk" .)
zipalign -f -p 4 "$BUILD/unsigned.apk" "$BUILD/aligned.apk"

echo "[6/6] Signing APK"
KEYSTORE="$HERE/debug.keystore"
if [ ! -f "$KEYSTORE" ]; then
  keytool -genkeypair -keystore "$KEYSTORE" \
    -storepass android -keypass android -alias androiddebugkey \
    -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Layer Studio, OU=Dev, O=Personal, L=NA, ST=NA, C=US" >/dev/null 2>&1
fi
java -jar "$APKSIGNER_JAR" sign \
  --ks "$KEYSTORE" \
  --ks-pass pass:android \
  --key-pass pass:android \
  --out "$HERE/layer-studio.apk" \
  "$BUILD/aligned.apk"
java -jar "$APKSIGNER_JAR" verify --verbose "$HERE/layer-studio.apk"

echo "APK ready: $HERE/layer-studio.apk"
