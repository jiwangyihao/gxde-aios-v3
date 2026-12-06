#!/usr/bin/env bash
# Only the installed Host and the test executable are admitted, never the operator's display or profile.
set -euo pipefail
umask 077
app=$(realpath -- "$1"); runtime=$(realpath -- "$2"); driver=$(realpath -- "$3")
# Run from outside the build sandbox. Bind only the runtime OS files, even when using a separate build root.
sysroot=$(realpath -- "${GXDE_CATALOG_TEST_SYSROOT:-/}"); sysroot=${sysroot%/}
sandbox=(bwrap --die-with-parent --new-session --unshare-all --clearenv)
for dir in /usr /bin /sbin /lib /lib64; do
    if [[ -L $sysroot$dir ]]; then sandbox+=(--symlink "$(readlink "$sysroot$dir")" "$dir"); elif [[ -d $sysroot$dir ]]; then sandbox+=(--ro-bind "$sysroot$dir" "$dir"); fi
done
sandbox+=(--dir /etc)
for path in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime; do
    [[ ! -e $sysroot$path ]] || sandbox+=(--ro-bind "$sysroot$path" "$path")
done
if [[ -L $sysroot/etc/alternatives/awk ]]; then
    sandbox+=(--dir /etc/alternatives --symlink "$(readlink "$sysroot/etc/alternatives/awk")" /etc/alternatives/awk)
fi
sandbox+=(--dev /dev --proc /proc --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --dir /qa --dir /runtime
    --ro-bind "$app" /qa/test --ro-bind "$driver" /qa/host.mjs)
for member in node_modules packages scripts package.json gxde-host-runtime.json; do
    sandbox+=(--ro-bind "$runtime/$member" "/runtime/$member")
done
# An explicit trusted SDK prefix, if the desktop was built against a non-system GXTK7 installation.
if [[ -n ${GXDE_CATALOG_TEST_SDK:-} ]]; then
    sandbox+=(--ro-bind "$(realpath "$GXDE_CATALOG_TEST_SDK")" /sdk --setenv LD_LIBRARY_PATH /sdk/lib
        --setenv QML_IMPORT_PATH /sdk/lib/qt6/qml:/sdk/qml)
fi
exec "${sandbox[@]}" --setenv PATH /usr/bin:/bin --setenv HOME /tmp/home --setenv LANG C.UTF-8 \
    --setenv XDG_RUNTIME_DIR /tmp/run --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software \
    --setenv GXDE_CATALOG_TEST_RUNTIME /runtime --setenv GXDE_CATALOG_TEST_HOST /qa/host.mjs \
    --chdir /tmp -- /bin/sh -ec 'umask 077; mkdir "$HOME" "$XDG_RUNTIME_DIR"; exec dbus-run-session -- xvfb-run -a -s "-screen 0 1100x800x24 -nolisten tcp" /qa/test'
