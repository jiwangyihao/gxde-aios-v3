#!/usr/bin/env bash
# Real installed Qt + stock DSH. No personal X11, home, D-Bus or network is mounted.
set -euo pipefail
umask 077
usage() {
    cat <<'USAGE'
Usage: bash tests/question_card/run-isolated.sh APP RUNTIME SDK SYSROOT ARTIFACT_ROOT

APP: installed gxde-aios-desktop with W4's ChatQuestionDock mount.
RUNTIME: installed stock DSH 0.2.2-rc.1, packaged Node 24.12.0 and workspace plugin.
SDK: matching GX Qt kit (lib/qt6/qml and share/gxtk7/sdk-manifest.json).
SYSROOT: Linux system root with matching Qt libraries and Python 3, python3-dbus,
  python3-pil, Xvfb, openbox, xdotool, xauth, xdpyinfo, xprop, xwininfo, iproute2
  and D-Bus. Only system program/library directories and selected /etc files are mounted.
ARTIFACT_ROOT: writable directory; a new private question-card-* child is made.
Outer host: bash, realpath, mktemp, timeout, sha256sum, bubblewrap; user namespaces.
No inherited environment or credentials are used. The launcher sets private HOME,
DSH_HOME, XDG_*, DISPLAY/XAUTHORITY, AT_SPI_BUS_ADDRESS and D-Bus; xcb/software,
Qt scale 1, zh_CN.UTF-8, telemetry off; only namespace-local loopback is available.
Receipts: result.json, exit, inputs.sha256 and four allowlisted card PNGs.
Coverage: blocking/foreground only, not timed/continued answers or GXDE hardware.
The controller cannot answer: only Qt keyboard/mouse input can produce responses.
USAGE
}
if [[ ${1:-} == --help ]]; then usage; exit 0; fi
if [[ $# != 5 ]]; then usage >&2; exit 2; fi
app=$(realpath -e -- "$1"); runtime=$(realpath -e -- "$2"); sdk=$(realpath -e -- "$3"); sysroot=$(realpath -e -- "$4")
tests=$(realpath -e -- "$(dirname -- "$0")/..")
plugins=$(realpath -e -- "$tests/../../gxde-aios-plugins")
[[ -x $app && -d $sysroot/usr && -x $runtime/node_modules/node/bin/node &&
   -f $runtime/gxde-host-runtime.json && -f $sdk/share/gxtk7/sdk-manifest.json &&
   -f $plugins/test/context-host.mjs ]]
mkdir -p -- "$5"
receipt=$(mktemp -d -- "$(realpath -e -- "$5")/question-card-XXXXXXXX")
printf 'Private question-card receipt: %s\n' "$receipt"
# Hash inputs, not source-tree status; no build or test is run by the launcher setup.
for file in "$app" "$runtime/gxde-host-runtime.json" "$sdk/share/gxtk7/sdk-manifest.json"; do
    sha256sum -- "$file" | cut -d' ' -f1
 done >"$receipt/inputs.sha256"
seat=(bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv)
for path in /usr /bin /sbin /lib /lib64; do
    input=${sysroot%/}$path
    if [[ -L $input ]]; then seat+=(--symlink "$(readlink -- "$input")" "$path"); elif [[ -d $input ]]; then seat+=(--ro-bind "$input" "$path"); fi
done
seat+=(--dir /etc)
for path in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime; do
    if [[ -e ${sysroot%/}$path ]]; then seat+=(--ro-bind "${sysroot%/}$path" "$path"); fi
done
seat+=(--proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run
       --tmpfs /work --chmod 0700 /work --tmpfs /mnt --ro-bind "$app" /app/desktop
       --ro-bind "$runtime" /runtime --ro-bind "$sdk" /kit --bind "$receipt" /receipts --tmpfs /fixture)
for file in question_card panel_reading/window.py attachments/desktop.py balance_x11.py balance_observation.py balance_refresh.py; do
    seat+=(--ro-bind "$tests/$file" "/tests/$file")
done
for member in node_modules packages package.json gxde-host-runtime.json; do
    seat+=(--ro-bind "$runtime/$member" "/fixture/$member")
done
seat+=(--ro-bind "$plugins/scripts" /fixture/scripts
       --ro-bind "$plugins/test/context-host.mjs" /fixture/test/context-host.mjs --remount-ro /fixture)
for ns in net mnt pid; do seat+=(--setenv "GXDE_DISTRIBUTION_OUTER_${ns^^}" "$(readlink "/proc/self/ns/$ns")"); done
seat+=(--chdir /work --setenv PATH /runtime/node_modules/node/bin:/usr/bin:/bin:/usr/sbin:/sbin
       --setenv M9_LANE /mnt --setenv HOME /work/home --setenv M9_TEST_HOME /work/home --setenv USERPROFILE /work/home
       --setenv TMPDIR /tmp --setenv XDG_RUNTIME_DIR /work/run --setenv XDG_CONFIG_HOME /work/config
       --setenv XDG_DATA_HOME /work/data --setenv XDG_STATE_HOME /work/state --setenv XDG_CACHE_HOME /work/cache
       --setenv GXDE_CHAT_HOST_FIXTURE /fixture --setenv LANG zh_CN.UTF-8 --setenv LC_ALL zh_CN.UTF-8
       --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software --setenv QT_SCALE_FACTOR 1
       --setenv QML_IMPORT_PATH /kit/lib/qt6/qml --setenv LD_LIBRARY_PATH /kit/lib
       --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv GTK_USE_PORTAL 0
       --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1
       --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus)
rc=0
timeout --signal=TERM --kill-after=8s 180s "${seat[@]}" -- /bin/sh -ec '
    umask 077; mkdir -m700 /work/home /work/run /work/config /work/data /work/state /work/cache /work/host
    mkdir -m1777 /tmp/.X11-unix
    exec dbus-run-session -- /usr/bin/python3 -B /tests/question_card/window.py
' >"$receipt/result.json" 2>/dev/null || rc=$?
printf '%d\n' "$rc" >"$receipt/exit"
printf 'Question-card exit: %d\n' "$rc"
exit "$rc"
