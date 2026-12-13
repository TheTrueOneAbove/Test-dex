#!/usr/bin/env bash
# Builds Monolith Server: scrcpy-server 5.0.1 (Apache-2.0) from source, with monolith-server.patch applied.
# Needs ANDROID_HOME with platform android-36 and build-tools 36.0.0 (CI installs them). Output: server/out/monolith-server
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
work="$here/work"
rm -rf "$work" && git clone -q --depth 1 --branch v5.0.1 https://github.com/Genymobile/scrcpy.git "$work"
git -C "$work" apply "$here/monolith-server.patch"
# the version the server checks against the client's (stream.MONOLITH_VERSION)
sed -i 's/^SCRCPY_VERSION_NAME=.*/SCRCPY_VERSION_NAME=5.0.1-monolith1/' "$work/server/build_without_gradle.sh"
BUILD_DIR="$here/out" bash "$work/server/build_without_gradle.sh"
mv "$here/out/scrcpy-server" "$here/out/monolith-server"
