#!/bin/bash
# Usage: bash test/f121-companion.sh VSCODE_DIR INSTALLED_HOST OUTPUT_PARENT
set -euo pipefail
umask 077
[[ $# == 3 ]] || { echo 'Expected VS Code 1.151.0, installed GXDE Host and output parent' >&2; exit 2; }
code=$(realpath -e -- "$1")
host=$(realpath -e -- "$2")
here=$(dirname "$(realpath -e -- "$0")")
printf '%s  %s\n' d63bd6ee75ac73ec5941bd9ae43b3b418e8dc1eb5b58595e2d6445b6d3cce56b "$code/code" | sha256sum -c -
[[ -f $host/gxde-host-runtime.json && -x $host/node_modules/node/bin/node ]]
mkdir -p -- "$3"
out=$(mktemp -d "$(realpath -e -- "$3")/f121-companion-XXXXXXXX")
echo "$out"
printf 'qa:x:1000:1000::/work/home:/bin/sh\n' > "$out/passwd"
printf 'qa:x:1000:\n' > "$out/group"
app=/opt/gxde-aios/libexec/gxde-aios/host
exec timeout -k 4s 90s bwrap --unshare-all --unshare-user --new-session --die-with-parent --clearenv \
  --uid 1000 --gid 1000 --cap-drop ALL --ro-bind /usr /usr --ro-bind /etc /etc \
  --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --tmpfs /var \
  --perms 0700 --tmpfs /work --chdir /work --ro-bind "$out/passwd" /etc/passwd --ro-bind "$out/group" /etc/group \
  --ro-bind "$code" /ide --ro-bind "$host" "$app" --ro-bind "$here/../optional/vscode" /source \
  --ro-bind "$here/f121-companion.mjs" /driver.mjs --bind "$out" /out \
  --setenv PATH /usr/bin:/bin:/usr/sbin:/sbin --setenv HOME /work/home --setenv TMPDIR /tmp \
  --setenv USER qa --setenv LOGNAME qa --setenv SHELL /bin/bash --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
  --setenv XDG_CONFIG_HOME /work/config --setenv XDG_DATA_HOME /work/data --setenv XDG_STATE_HOME /work/state \
  --setenv XDG_CACHE_HOME /work/cache --setenv XDG_RUNTIME_DIR /work/runtime --setenv GTK_USE_PORTAL 0 \
  --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus --setenv DSH_TELEMETRY_DISABLED 1 \
  --setenv OTEL_SDK_DISABLED true --setenv DSH_HOME /work/dsh --setenv DSH_AGENTS_HOME /work/agents \
  --setenv GIT_CONFIG_NOSYSTEM 1 --setenv NO_PROXY 127.0.0.1,localhost \
  --setenv F121_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F121_OUTER_PID "$(readlink /proc/self/ns/pid)" \
  -- /usr/bin/setpriv --no-new-privs /bin/bash -ec '
    umask 077
    mkdir -m700 home config data state cache runtime dsh agents extensions user user/User A B
    mkdir -m1777 /tmp/.X11-unix
    cp -R /source extensions/gxde.gxde-aios-companion-0.1.0
    exec dbus-run-session -- xvfb-run -a -s "-screen 0 1550x1000x24 -dpi 96 -nolisten tcp -noreset" \
      /bin/bash -ec "openbox >/dev/null 2>&1 & exec $1/node_modules/node/bin/node /driver.mjs"
  ' -- "$app" </dev/null
