#!/bin/bash
# Linux server only. Run the installed F096/F145 Host in a private user, mount,
# PID and loopback namespace. Only the observations outlive the two processes.
set -euo pipefail
umask 077
[[ $# == 2 ]] || { echo 'Usage: file-checkpoint-scope.sh INSTALLED_HOST NEW_OUTPUT' >&2; exit 2; }
host=$(realpath -e -- "$1")
out=$(realpath -m -- "$2")
here=$(dirname -- "$(realpath -e -- "$0")")
plugins=$(realpath -e -- "$here/../../..")
[[ $out != "$host" && $out != "$host/"* && $out != "$plugins" && $out != "$plugins/"* ]]
mkdir -m700 -- "$out"
printf '%s\n' 'qa:x:1000:1000::/mnt/run/profile:/bin/sh' > "$out/passwd"
printf '%s\n' 'qa:x:1000:' > "$out/group"
rc=0
/usr/bin/timeout -k 3s 90s /usr/bin/bwrap --unshare-all --unshare-user --new-session --die-with-parent --clearenv \
  --uid 1000 --gid 1000 --cap-drop ALL --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin \
  --symlink usr/lib /lib --symlink usr/lib64 /lib64 --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --dir /etc \
  --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache --ro-bind "$out/passwd" /etc/passwd --ro-bind "$out/group" /etc/group \
  --dir /mnt --ro-bind "$host" /mnt/host --dir /mnt/plugins/test --dir /mnt/plugins/packages/workspace/test \
  --ro-bind "$plugins/test/context-host.mjs" /mnt/plugins/test/context-host.mjs \
  --ro-bind "$plugins/test/file-tool-turns.mjs" /mnt/plugins/test/file-tool-turns.mjs \
  --ro-bind "$here/file-checkpoint-scope.mjs" /mnt/plugins/packages/workspace/test/file-checkpoint-scope.mjs \
  --symlink /mnt/host/node_modules /mnt/plugins/node_modules --symlink /mnt/host/scripts /mnt/plugins/scripts \
  --bind "$out" /mnt/run --perms 0700 --tmpfs /mnt/run/profile --chdir /mnt/run/profile \
  --setenv PATH /mnt/host/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
  --setenv HOME /mnt/run/profile --setenv USERPROFILE /mnt/run/profile --setenv DSH_HOME /mnt/run/profile/dsh \
  --setenv DSH_AGENTS_HOME /mnt/run/profile/agents --setenv TMPDIR /tmp --setenv TZ UTC \
  --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv GIT_CONFIG_NOSYSTEM 1 \
  --setenv OUTER_pid "$(readlink /proc/self/ns/pid)" --setenv OUTER_mnt "$(readlink /proc/self/ns/mnt)" \
  --setenv OUTER_net "$(readlink /proc/self/ns/net)" -- /usr/bin/setpriv --no-new-privs /bin/bash -eu \
  >"$out/launcher.log" 2>&1 <<'INSIDE' || rc=$?
# These pins identify the ordinary ae11b394 installation, not a source checkout.
(cd /mnt/host && sha256sum -c --quiet <<'PINS'
c634ac645825294b908079faea473ed98081b95c34baaeb824b9fafa195698d7  gxde-host-runtime.json
16143bdaa79716e871d3d9b2f50ce680bca293eba7f0c3fc1d004ed2258fc839  node_modules/node/bin/node
60388e6763dcfd669bad858a0cc82d95fb6f72817ab257923653e237bd89abe9  scripts/local-profile.mjs
5b8b90afccd8511f3cbc30b82351ff597072e5457568b869407b2dc0cdb7196a  node_modules/@deepseek-ai/dsh-agent-loop/lib/index.js
586cbcc374efe2733c394cd776ac041ea63a4f4d6e5e27a1bb8c2d4063311806  node_modules/@deepseek-ai/dsh-tool-fs/lib/index.js
b749b4d67d0249d7416a8a409ee171c453f928f7920a9bc26a23451369280761  node_modules/@deepseek-ai/dsh-fs/lib/index.js
4c9bd87399f5b7b6fab6c4e69545121c25ae73be0fedeb6491949e7dde0dbfa1  node_modules/@deepseek-ai/dsh-workspace-changes/lib/index.js
4d20385df46cf37ca3897eb6ca23430d09a989105d23207740dd71e03f6a3bcf  packages/workspace/dist/checkpoint-panel.js
b8d5c4072f21a380bd198ac5425d3bd8478ff1b468eae7f04ee0ce67ef9a9f15  packages/workspace/dist/index.js
PINS
)
for phase in hot cold; do
  code=0
  /mnt/host/node_modules/node/bin/node /mnt/plugins/packages/workspace/test/file-checkpoint-scope.mjs "$phase" \
    </dev/null >"/mnt/run/$phase.log" 2>&1 || code=$?
  printf '%d\n' "$code" >"/mnt/run/$phase.exit"
  [[ $code == 0 ]] || exit "$code"
  test -s "/mnt/run/$phase.json"
  sha256sum workspace/note.txt second/note.txt /mnt/run/independent-receipt.json >"/mnt/run/$phase.files"
done
cmp /mnt/run/hot.files /mnt/run/cold.files
INSIDE
printf '%d\n' "$rc" >"$out/outer.exit"
printf 'F145 isolated workspace restore: exit=%d, evidence=%s\n' "$rc" "$out"
exit "$rc"
