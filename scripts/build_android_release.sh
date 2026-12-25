#!/usr/bin/env bash
# Builds the signed APK of the current version, ready to attach to its GitHub release.
#
#   PANDARY_KEYSTORE=/path/to/pandary.jks scripts/build_android_release.sh [folder]
#
# It asks for the keystore's password. Nothing about the key is written anywhere. The first
# time, create the keystore and keep a copy of it somewhere safe: phones accept an update
# only from the same key, so a lost key means that everybody has to reinstall.
#
#   keytool -genkeypair -v -keystore pandary.jks -alias pandary \
#     -keyalg RSA -keysize 4096 -validity 10000 -dname "CN=Pandary"
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
out=${1:-$root/apps/android/app/build/outputs}
mkdir -p "$out"
out=$(realpath "$out")
version=$(<"$root/VERSION")
sdk=${ANDROID_HOME:?Set ANDROID_HOME to the Android SDK.}
: "${PANDARY_KEYSTORE:?Set PANDARY_KEYSTORE to the keystore file.}"
[ -f "$PANDARY_KEYSTORE" ] || { echo "There is no file $PANDARY_KEYSTORE" >&2; exit 1; }
PANDARY_KEYSTORE=$(realpath "$PANDARY_KEYSTORE")

if [ -n "$(git -C "$root" status --porcelain)" ]; then
  echo "Commit or remove local changes first; a release is built from what is in Git." >&2
  exit 1
fi
if [ -z "${PANDARY_KEYSTORE_PASSWORD:-}" ]; then
  read -rsp "Password of the keystore: " PANDARY_KEYSTORE_PASSWORD
  echo
fi
export PANDARY_KEYSTORE PANDARY_KEYSTORE_PASSWORD

cd "$root/apps/android"
# A build daemon would keep the password in memory after this, and Gradle's configuration
# cache would keep it on disk.
./gradlew --no-daemon --no-configuration-cache -Pkotlin.compiler.execution.strategy=in-process \
  --quiet clean assembleRelease

apk=$out/pandary-$version.apk
cp app/build/outputs/apk/release/app-release.apk "$apk"
apksigner=$(find "$sdk/build-tools" -name apksigner | sort -V | tail -1)
"$apksigner" verify --print-certs "$apk" | grep "certificate SHA-256"
(cd "$out" && sha256sum "$(basename "$apk")" | tee "$(basename "$apk").sha256")
echo "Attach it with: gh release upload v$version '$apk' '$apk.sha256'"
