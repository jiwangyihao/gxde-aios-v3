#!/bin/sh
# Usage: sh installed-host.sh PROVIDER.tgz HOST_NODE_MODULES REGISTRY_NODE_MODULES INSTALLED_HELPER OWNED_WINDOW AT_SPI_ROOT
# All desktop actions happen in a new PID/network/IPC namespace with a fresh Xvfb and session bus.
set -eu
[ "$#" = 6 ] || { echo 'expected: tarball host-node_modules registry-node_modules installed-helper fixture at-spi-root' >&2; exit 2; }
tarball=$(realpath "$1"); modules=$(realpath "$2"); registry=$(realpath "$3/@deepseek-ai/dsh-computer-use")
helper=$(realpath "$4"); fixture=$(realpath "$5"); runtime=$(realpath "$6"); tests=$(dirname "$(realpath "$0")")
[ -x "$helper" ] && [ -x "$fixture" ] && [ -x "$modules/node/bin/node" ] || exit 2
stage=$(mktemp -d); trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/home" "$stage/host"
printf '%s\n' '{"name":"private-n06-host","private":true,"type":"module"}' > "$stage/host/package.json"
cp "$tests/installed-host.mjs" "$stage/host/installed-host.mjs"
# Install only the selected tarball. Supply the official peers from the specified DSH installation.
(cd "$stage/home" && env -i PATH="$PATH" HOME="$stage/home" npm_config_cache="$stage/home/cache" \
  npm install --prefix "$stage/host" --offline --ignore-scripts --no-package-lock --no-audit --no-fund --legacy-peer-deps "$tarball")
scope="$stage/host/node_modules/@deepseek-ai"; mkdir -p "$scope/dsh-computer-use"
for pkg in cordis dsh dsh-app-boot dsh-brand dsh-session dsh-session-projection dsh-llm dsh-attachment-local dsh-system-prompt dsh-tools dsh-tool-executor-native dsh-agent dsh-agent-loop; do
  ln -s "/runtime/node_modules/@deepseek-ai/$pkg" "$scope/$pkg"
done
set -- bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
  --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
  --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives \
  --tmpfs /usr/libexec --tmpfs /usr/share \
  --ro-bind /usr/share/X11 /usr/share/X11 --ro-bind-try /usr/share/xkeyboard-config-2 /usr/share/xkeyboard-config-2 \
  --ro-bind /usr/share/fonts /usr/share/fonts --ro-bind /usr/share/fontconfig /usr/share/fontconfig \
  --ro-bind /usr/share/glib-2.0 /usr/share/glib-2.0 --ro-bind /usr/share/dbus-1/session.conf /usr/share/dbus-1/session.conf \
  --ro-bind "$stage/host" /host --ro-bind "$modules" /runtime/node_modules \
  --ro-bind "$registry" /host/node_modules/@deepseek-ai/dsh-computer-use \
  --ro-bind "$helper" /opt/gxde/bin/gxde-computer-use --ro-bind "$fixture" /fixture/window
for rel in usr/libexec/at-spi-bus-launcher usr/libexec/at-spi2-registryd usr/share/defaults/at-spi2/accessibility.conf usr/share/dbus-1/services/org.a11y.Bus.service usr/share/dbus-1/accessibility-services/org.a11y.atspi.Registry.service; do
  set -- "$@" --ro-bind "$runtime/$rel" "/$rel"
done
"$@" --chdir /tmp --setenv PATH /usr/bin:/bin --setenv HOME /tmp/home --setenv DSH_HOME /tmp/home/dsh \
  --setenv XDG_RUNTIME_DIR /run/n06 --setenv XDG_SESSION_TYPE x11 --setenv XDG_CURRENT_DESKTOP GXDE-W3-N06 \
  --setenv QT_QPA_PLATFORM xcb --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv GSETTINGS_BACKEND memory \
  --setenv LC_ALL C.UTF-8 --setenv DSH_TELEMETRY_DISABLED 1 \
  --setenv W5_PARENT_PIDNS "$(readlink /proc/self/ns/pid)" --setenv W5_PARENT_NET "$(readlink /proc/self/ns/net)" \
  /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; exec xvfb-run -n 93 -e /dev/stderr -s "-screen 0 900x650x24 -nolisten tcp" dbus-run-session -- /runtime/node_modules/node/bin/node /host/installed-host.mjs'
