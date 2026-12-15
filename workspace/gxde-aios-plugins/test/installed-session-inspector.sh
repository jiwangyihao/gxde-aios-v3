#!/bin/sh
# Linux: sh installed-session-inspector.sh PACKAGED_HOST CHROME NEW_OUTPUT
set -eu
umask 077
host=$(realpath -e -- "$1")
chrome=$(realpath -e -- "$2")
tests=$(realpath -e -- "$(dirname -- "$0")")
out=$(realpath -m -- "$3")
test -x "$host/node_modules/node/bin/node" && test -f "$host/gxde-host-runtime.json" || exit 2
test -x "$chrome" && test "$(basename -- "$chrome")" = chrome || exit 2
mkdir -- "$out"
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
printf 'qa:x:1000:1000::/tmp/home:/bin/sh\n' > "$scratch/passwd"
printf 'qa:x:1000:\n' > "$scratch/group"
timeout -k 3s 65s bwrap --unshare-all --die-with-parent --new-session --cap-drop ALL --clearenv \
  --uid 1000 --gid 1000 --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dir /etc --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache --ro-bind-try /etc/fonts /etc/fonts \
  --ro-bind "$scratch/passwd" /etc/passwd --ro-bind "$scratch/group" /etc/group \
  --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --ro-bind "$host" /mnt/host \
  --ro-bind "$(dirname -- "$chrome")" /mnt/browser --bind "$out" /mnt/out \
  --ro-bind "$tests/installed-session-inspector.mjs" /case/installed-session-inspector.mjs \
  --ro-bind "$tests/context-host.mjs" /case/context-host.mjs \
  --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 --setenv HOME /tmp/home --setenv RELAY false \
  --setenv DSH_HOME /tmp/home/dsh --setenv DSH_AGENTS_HOME /tmp/home/agents --chdir /tmp \
  -- /usr/bin/setpriv --no-new-privs /bin/sh -ec '
    mkdir -m700 home; cd home
    /mnt/host/node_modules/node/bin/node /case/installed-session-inspector.mjs >/dev/null 2>&1
    /mnt/host/node_modules/node/bin/node -e "const r = require(\"/mnt/out/result.json\");
      if (r.failure || r.stage !== \"complete\") process.exit(1)"
  '
