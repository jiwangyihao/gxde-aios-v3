#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Native SDK + installed-module consumer only; no product, GUI or signing run.
set -euo pipefail

usage() {
    cat <<'USAGE'
Usage: build-native.sh QT_PREFIX GXTK7_REPO BERNESE_REPO NEW_WORK_DIR ARCHITECTURES [CMAKE_ARGUMENT ...]

Run on an authorized macOS/Xcode runner with an existing Qt 6.10+ macOS kit,
matching private development headers and runnable host tools. No downloads.
Ninja is preferred; otherwise the existing Xcode make uses Unix Makefiles.
Quote path arguments, including any path containing spaces.
ARCHITECTURES is arm64, x86_64, or 'arm64;x86_64'; it is never inferred from
uname or from a universal Qt kit. The managed Desktop product remains arm64.
NEW_WORK_DIR must have an existing parent and must not exist itself.

Each REPO may be a checkout or a bare Git repository containing the exact
tree pinned by sources.json. No commit history or working files are needed.
The build first compiles the AppKit translation unit (gx7-appkit), then links Bernese (bernese),
then builds/installs the complete genuine QML SDK. Finally it builds/installs
the independent Qt consumer as a .app and inspects the installed SDK images.
No consumer, product window, macdeployqt or signing tool is executed.

Extra CMake arguments apply to both builds, e.g. an existing matching
-DQT_HOST_PATH=... or compiler flags required by that specific authorized kit.
Outputs and commands.log stay under NEW_WORK_DIR. The installed consumer uses
the selected Qt kit's lib directory; it is NOT a self-contained distribution.
USAGE
}

if [[ ${1-} == --help ]]; then
    usage
    exit 0
fi
if (( $# < 5 )); then
    usage >&2
    exit 2
fi
if [[ $(uname -s) != Darwin ]]; then
    echo 'Native macOS with an authorized Apple SDK is required; Linux objects are not a substitute.' >&2
    exit 2
fi
for tool in xcrun cmake python3 git; do
    command -v "$tool" >/dev/null || { echo "Required native build tool missing: $tool" >&2; exit 2; }
done
if build_tool=$(command -v ninja); then
    generator=Ninja
elif build_tool=$(xcrun --sdk macosx --find make); then
    generator='Unix Makefiles'
else
    echo 'Neither installed Ninja nor Xcode make is available.' >&2
    exit 2
fi

build_jobs=$(sysctl -n hw.logicalcpu 2>/dev/null) || build_jobs=
if [[ ! $build_jobs =~ ^[1-9][0-9]*$ ]]; then
    build_jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null) || build_jobs=
fi
[[ $build_jobs =~ ^[1-9][0-9]*$ ]] || build_jobs=1

source_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
qt=$(cd "$1" && pwd -P)
gxtk7=$(cd "$2" && pwd -P)
bernese=$(cd "$3" && pwd -P)
work_parent=$(cd "$(dirname "$4")" && pwd -P)
work="$work_parent/$(basename "$4")"
architectures=$5
shift 5
case "$architectures" in
    arm64|x86_64|'arm64;x86_64'|'x86_64;arm64') ;;
    *) echo 'Use explicit arm64 and/or x86_64 macOS slices.' >&2; exit 2 ;;
esac
case "$work/" in
    "$source_root/"*|"$qt/"*|"$gxtk7/"*|"$bernese/"*)
        echo 'Use an output directory outside the source repositories and Qt kit.' >&2
        exit 2 ;;
esac

# xcrun selects the existing licensed SDK/compiler; never fetch or fabricate one.
sysroot=$(xcrun --sdk macosx --show-sdk-path)
cc=$(xcrun --sdk macosx --find clang)
cxx=$(xcrun --sdk macosx --find clang++)
[[ -f "$qt/lib/cmake/Qt6/Qt6Config.cmake" ]] || {
    echo "Qt6Config.cmake is missing from the supplied macOS Qt prefix: $qt" >&2
    exit 2
}
mkdir "$work"
run() {
    printf '%q ' "$@" | tee -a "$work/commands.log"
    printf '\n' | tee -a "$work/commands.log"
    "$@" 2>&1 | tee -a "$work/commands.log"
}
printf 'SDK: %s\nCompiler: %s\nQt prefix: %s\nTarget slices: %s\nGenerator: %s\nBuild tool: %s\n' \
    "$sysroot" "$cxx" "$qt" "$architectures" "$generator" "$build_tool" | tee "$work/commands.log"

native=(-G "$generator" "-DCMAKE_MAKE_PROGRAM=$build_tool" -DCMAKE_BUILD_TYPE=Release
    "-DCMAKE_OSX_ARCHITECTURES=$architectures" "-DCMAKE_OSX_SYSROOT=$sysroot"
    "-DCMAKE_CXX_COMPILER=$cxx" "-DQt6_DIR=$qt/lib/cmake/Qt6"
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON)
run cmake -S "$source_root" -B "$work/build-sdk" "$@" "${native[@]}" \
    "-DCMAKE_C_COMPILER=$cc" "-DCMAKE_OBJCXX_COMPILER=$cxx" \
    "-DCMAKE_PREFIX_PATH=$qt" "-DGX7_GXTK7_SOURCE=$gxtk7" \
    "-DGX7_BERNESE_SOURCE=$bernese" "-DCMAKE_INSTALL_PREFIX=$work/sdk" \
    -DCMAKE_INSTALL_LIBDIR=lib
run cmake --build "$work/build-sdk" --target gx7-appkit --parallel "$build_jobs"
run cmake --build "$work/build-sdk" --target bernese --parallel "$build_jobs"
run cmake --build "$work/build-sdk" --parallel "$build_jobs"
run cmake --install "$work/build-sdk" --config Release

# Resolve real images from layout.json: Qt MODULE plugins have .dylib names,
# while versioned shared libraries also have install-name aliases to preserve.
arch_args=()
IFS=';' read -r -a slices <<< "$architectures"
for arch in "${slices[@]}"; do
    arch_args+=(--arch "$arch")
done
run python3 -B "$source_root/tests/inspect-installed.py" \
    --qml-root "$work/sdk/qml" --platform macos "${arch_args[@]}" \
    --evidence "$work/installed-images.json"

run cmake -S "$source_root/tests" -B "$work/build-consumer" "$@" "${native[@]}" \
    "-DCMAKE_PREFIX_PATH=$work/sdk;$qt" "-DGX7_QML_ROOT=$work/sdk/qml" \
    "-DGX7_EVIDENCE_DIR=$work/consumer-evidence" \
    "-DCMAKE_INSTALL_PREFIX=$work/consumer" "-DCMAKE_INSTALL_RPATH=$qt/lib" \
    -DBUILD_TESTING=ON
run cmake --build "$work/build-consumer" --target gx7-installed-consumer --parallel "$build_jobs"
run cmake --install "$work/build-consumer" --config Release

printf '\nCompiled and installed; no GUI, native-behavior or packaging acceptance claimed.\n'
printf 'Installed consumer (run only in an authorized private GUI session):\n'
printf '  %q --qml-root %q --mode inventory\n' \
    "$work/consumer/gx7-installed-consumer.app/Contents/MacOS/gx7-installed-consumer" "$work/sdk/qml"
case ";$architectures;" in
    *';arm64;'*)
        printf 'Formal Desktop/Portal CMake inputs (not built or deployed here):\n'
        printf '  %q %q %q %q\n' "-DCMAKE_PREFIX_PATH=$work/sdk;$qt" \
            "-DGxdeBerneseQt6_DIR=$work/sdk/lib/cmake/GxdeBerneseQt6" \
            "-DGXDE_GXTK7_QML_ROOT=$work/sdk/qml" '-DCMAKE_OSX_ARCHITECTURES=arm64'
        printf 'The managed product also requires an approved arm64 Host, ICU and qrencode.\n'
        ;;
    *) printf 'This Intel-only SDK cannot be used for the managed arm64 desktop.\n' ;;
esac
printf 'Deploy from the installed SDK layout.json files/links, not guessed dylib names.\n'
