#!/bin/sh
# Run with: sh deepseek-installed.sh /path/to/packaged/host
set -eu
host=$(realpath -e -- "$1")
fixture=$(realpath -e -- "$(dirname -- "$0")/deepseek-installed.mjs")
test -f "$host/gxde-host-runtime.json" && test -x "$host/node_modules/node/bin/node" || exit 2
exec timeout -k 3s 90s bwrap --unshare-all --die-with-parent --new-session --cap-drop ALL --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dir /etc --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache --proc /proc --dev /dev \
  --tmpfs /tmp --tmpfs /run --ro-bind "$host" /runtime --ro-bind "$fixture" /case.mjs \
  --setenv PATH /runtime/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 \
  --setenv HOME /tmp/home --setenv USERPROFILE /tmp/home --setenv DSH_HOME /tmp/home/dsh \
  --setenv DSH_AGENTS_HOME /tmp/home/agents --setenv TMPDIR /tmp --setenv BROWSER /bin/false \
  --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --chdir /tmp \
  -- /bin/sh -ec '
    umask 077; mkdir home; cd home
    # Only the fixture writes to fd 3. Host diagnostics may contain authenticated URLs.
    for phase in warm cold; do
      /runtime/node_modules/node/bin/node /case.mjs "$phase" 3>&1 >/dev/null 2>&1
    done
  '
