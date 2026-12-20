#!/bin/bash
# Chromium 153.0.8010.12, Linux x64, source commit 971a7443b0c9b0a9b2860529b33331b76077ec62.
# chrome SHA256: e48a487db868c65fb213bc8be821e17bc03ba3aa5f4ef5d4d9afbc5f6efb7c93
# libffmpeg.so SHA256: b4e802db966d9f26ce2208de5fe74291a77408c077797f6440318183fd399547
# Run with bash in an empty directory (GNU tar/coreutils, xz, curl). For offline
# use, place chromium-153.0.8010.12.tar.xz there first. No build or install is run.
set -euo pipefail
archive=chromium-153.0.8010.12.tar.xz
if [[ ! -e $archive ]]; then
    curl -fL 'https://storage.googleapis.com/chromium-browser-official/chromium-153.0.8010.12.tar.xz?generation=1787776857784663' -o "$archive" --remove-on-error
fi
echo "ec0000939c222665e412c54e84ed8283a0eef179c0ce557a1b4c2ac6f4fdd963  $archive" | sha256sum -c -
mkdir src
xz -dc -T4 "$archive" | tar -xf - -C src --no-same-owner --no-same-permissions --strip-components=1
cd src
# The outer release archive has a blank Clang stamp. Restore just that file
# from the DEPS-pinned object already inside it. No Chromium or FFmpeg patches.
llvm=third_party/llvm-build/Release+Asserts
object=$llvm/.Linux_x64_clang-llvmorg-24-init-3796-g20e97c4b-2.tar.xz
echo "86d53b33007a35695645e3867589a20f6f8aeedd146331e1a2ec8fd371e05ea2  $object" | sha256sum -c -
tar -xJOf "$object" cr_build_revision > "$llvm/cr_build_revision"
mkdir -p out/Chromium
cat > out/Chromium/args.gn <<'GN'
is_debug = false
is_component_build = false
target_os = "linux"
target_cpu = "x64"
is_chrome_branded = false
is_chrome_for_testing = false
is_chrome_for_testing_branded = false
enable_widevine = false
bundle_widevine_cdm = false
proprietary_codecs = false
ffmpeg_branding = "Chromium"
is_component_ffmpeg = true
generate_about_credits = true
use_official_google_api_keys = false
use_remoteexec = false
symbol_level = 0
GN
# From src on a Chromium Linux x64 build host (see docs/linux/build_instructions.md):
# buildtools/linux64/gn gen out/Chromium --fail-on-unused-args --threads=6
# third_party/ninja/ninja -C out/Chromium -j4 chrome chrome_sandbox
# For the shared library alone use the libffmpeg.so target. See third_party/ffmpeg
# for source, chromium/config/Chromium/linux/x64 and COPYING.LGPLv2.1. To test a
# modified ABI-compatible library, replace libffmpeg.so beside chrome in a private
# copy of chrome-linux. The desktop package omits MEIPreload and
# PrivacySandboxAttestationsPreloaded from runtime files, not from upstream source.
