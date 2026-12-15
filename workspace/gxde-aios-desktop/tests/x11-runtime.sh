#!/usr/bin/env bash
# Shared outer mounts for the disposable Qt/X11 seats. A toolchain may ship
# just usr/; in that case supply the matching configuration tree explicitly.
set -euo pipefail
root=${GXDE_TEST_SYSROOT:-}
usr=$root/usr
etc=${GXDE_TEST_ETC:-$root/etc}
if [[ ! -d $etc ]]; then
    echo "Missing X11 configuration directory: $etc (set GXDE_TEST_ETC to the matching etc directory)" >&2
    exit 2
fi
for tool in python3 dbus-run-session dbus-daemon Xvfb xdpyinfo openbox xprop xdotool xwininfo; do
    if [[ ! -x $usr/bin/$tool ]]; then
        echo "Missing X11 dependency: $usr/bin/$tool (check GXDE_TEST_SYSROOT)" >&2
        exit 2
    fi
done

# Both installed layouts use the same import URI and Bernese SONAME. The
# flat SDK keeps the backing library in lib/ instead of beside qmldir.
if [[ ${1:-} == --gxtk7-import ]]; then
    qml=$(realpath -e "$2"); bernese=$(realpath -e "$3"); shift 3
    module=$qml/QtQuick/Controls/Gxde
    backing=$module/libgxde_style_plugin.so
    if [[ ! -f $backing && -f $qml/../share/gxde-gxtk7-cross/layout.json ]]; then
        backing=$qml/../lib/libgxde_style_plugin.so
        set -- --ro-bind "$backing" /gx/lib/libgxde_style_plugin.so "$@"
    fi
    for file in "$module/qmldir" "$module/libgxde_style_pluginplugin.so" "$backing" "$bernese"; do
        [[ -f $file ]] || { echo "Missing installed GXTK7 dependency: $file" >&2; exit 2; }
    done
    set -- --ro-bind "$module" /gx/qml/QtQuick/Controls/Gxde \
        --ro-bind "$bernese" /gx/lib/libgxde-bernese-qt6.so.0 \
        --setenv QML_IMPORT_PATH /gx/qml --setenv LD_LIBRARY_PATH /gx/lib:/gx/qml/QtQuick/Controls/Gxde "$@"
fi
exec bwrap --unshare-all --unshare-user --new-session --die-with-parent --clearenv \
    --ro-bind "$usr" /usr --ro-bind "$etc" /etc --symlink usr/bin /bin --symlink usr/sbin /sbin \
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 --proc /proc --dev /dev \
    --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run "$@"
