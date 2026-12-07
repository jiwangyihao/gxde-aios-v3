#!/usr/bin/env bash
# Private Linux seat for the installed Chat queue editor. No personal display or Host profile.
set -euo pipefail
umask 077
scenario=window.py; prefix=queue
if [[ ${1:-} == --dialog-focus ]]; then
    scenario=dialog_focus_x11.py; prefix=queue-focus; shift
fi
if [[ $# != 6 ]]; then
    printf 'Usage: %s [--dialog-focus] INSTALLED_APP RUNTIME CLIPBOARD_HELPER QML_ROOT BERNESE_SONAME ARTIFACT_ROOT\n' "$0" >&2
    exit 2
fi
app=$(realpath -e -- "$1"); runtime=$(realpath -e -- "$2"); clip=$(realpath -e -- "$3")
module=$(realpath -e -- "$4/QtQuick/Controls/Gxde"); bernese=$(realpath -e -- "$5"); soname=$(basename -- "$5")
tests=$(realpath -e -- "$(dirname -- "$0")/..")
mkdir -p -- "$6"; output=$(mktemp -d -- "$(realpath -e -- "$6")/$prefix-XXXXXXXX")
printf 'Private queue evidence: %s\n' "$output"
seat=(bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv)
for path in /usr /bin /lib /lib64 /sbin; do
    if [[ -L $path ]]; then seat+=(--symlink "$(readlink -- "$path")" "$path"); elif [[ -d $path ]]; then seat+=(--ro-bind "$path" "$path"); fi
done
seat+=(--dir /etc)
for path in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime; do
    if [[ -e $path ]]; then seat+=(--ro-bind "$(realpath -e -- "$path")" "$path"); fi
done
seat+=(--proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --tmpfs /work --chmod 0700 /work
       --ro-bind "$app" /app/gxde-aios-desktop --ro-bind "$clip" /app/clipboard
       --ro-bind "$module" /gx/qml/QtQuick/Controls/Gxde --ro-bind "$bernese" "/gx/lib/$soname"
       --ro-bind "$tests/chat_queue" /tests/chat_queue --ro-bind "$tests/attachments" /tests/attachments
       --bind "$output" /receipts --chdir /work)
if [[ $scenario == dialog_focus_x11.py ]]; then
    seat+=(--ro-bind "$tests/d1_native_controls.py" /tests/d1_native_controls.py
           --ro-bind "$tests/portal_popup_x11.py" /tests/portal_popup_x11.py)
fi
for member in node_modules scripts packages package.json gxde-host-runtime.json bin/gxde-computer-use; do
    if [[ -e $runtime/$member ]]; then seat+=(--ro-bind "$runtime/$member" "/runtime/$member"); fi
done
for ns in net mnt pid; do seat+=(--setenv "QUEUE_OUTER_${ns^^}" "$(readlink "/proc/self/ns/$ns")"); done
seat+=(--setenv PATH /usr/bin:/bin --setenv HOME /work/home --setenv USERPROFILE /work/home --setenv TMPDIR /tmp
       --setenv XDG_RUNTIME_DIR /work/run --setenv XDG_CONFIG_HOME /work/config --setenv XDG_DATA_HOME /work/data
       --setenv XDG_STATE_HOME /work/state --setenv XDG_CACHE_HOME /work/cache --setenv XDG_CONFIG_DIRS /work/empty-config
       --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software
       --setenv QML_IMPORT_PATH /gx/qml --setenv LD_LIBRARY_PATH /gx/lib:/gx/qml/QtQuick/Controls/Gxde
       --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv GTK_USE_PORTAL 0
       --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus)
seat+=(--setenv QUEUE_SCENARIO "$scenario")
rc=0
"${seat[@]}" -- /bin/sh -ec 'umask 077; mkdir -m700 /work/home /work/run /work/data /work/config /work/cache /work/state /work/empty-config; mkdir -m1777 /tmp/.X11-unix; exec dbus-run-session -- /usr/bin/python3 -B "/tests/chat_queue/$QUEUE_SCENARIO"' || rc=$?
printf '%s\n' "$rc" > "$output/exit"
exit "$rc"
