#!/usr/bin/env bash
# Private native-host/Qt journey. The driver owns both host generations and clients.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${1:-} == --actors ]]; then
    [[ $# == 1 && $M9_LANE == /mnt && $HOME == "$M9_TEST_HOME" && $DSH_HOME == /mnt/profile/dsh ]]
    [[ $F124_MODULES == /mnt/deps/node_modules && -x $F124_MODULES/node/bin/node ]]
    for ns in net mnt pid; do
        name="F124_OUTER_${ns^^}"
        [[ $(readlink /proc/self/ns/"$ns") != "${!name}" ]]
    done
    mkdir -m 700 -p "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$F124_STATE" "$TMPDIR" \
        "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR"
    if [[ $F124_INTEGRITY_ONLY == 1 ]]; then
        node="$F124_MODULES/node/bin/node"
        package=@deepseek-ai/dsh-storage-domain
        "$node" "$here/host.mjs" --check-integrity "$F124_MODULES" "$package" \
            >"$F124_RUN/integrity-positive.json" 2>"$F124_RUN/integrity-positive.stderr"
        # Negative control only: mutate a temporary copy, never the mounted runtime.
        negative=$(mktemp -d "$TMPDIR/integrity-XXXXXXXX")
        trap 'rm -rf -- "$negative"' EXIT
        mkdir -m 700 -p "$negative/@deepseek-ai"
        cp -a -- "$F124_MODULES/$package" "$negative/@deepseek-ai/"
        printf '\n// F124 integrity negative control\n' >>"$negative/$package/lib/index.js"
        if "$node" "$here/host.mjs" --check-integrity "$negative" "$package" \
            >"$F124_RUN/integrity-negative.stdout" 2>"$F124_RUN/integrity-negative.json"; then
            printf 'Modified storage package was incorrectly accepted\n' >&2
            exit 1
        fi
        /usr/bin/python3 - "$F124_RUN" <<'PY' >"$F124_RUN/integrity-control.json"
import json, pathlib, sys
run = pathlib.Path(sys.argv[1])
positive = json.loads((run / 'integrity-positive.json').read_text())
negative = json.loads((run / 'integrity-negative.json').read_text())
assert positive['integrity'] is True
assert positive['package']['name'] == negative['package'] == '@deepseek-ai/dsh-storage-domain'
assert positive['package']['version'] == negative['version'] == '0.2.2-rc.1'
assert negative['error'] is True and negative['stage'] == 'integrity'
assert negative['code'] == 'official-package-tree-mismatch'
assert not (run / 'integrity-negative.stdout').read_bytes()
print(json.dumps({'kind': 'integrity-negative-control', 'positive': positive, 'negative': negative}))
PY
        exit 0
    fi
    exec /usr/bin/python3 -B "$here/desktop.py"
fi
[[ $# == 0 || ( $# == 1 && $1 == --check-integrity ) ]]
integrity_only=0
if [[ ${1:-} == --check-integrity ]]; then integrity_only=1; fi
lane=$(realpath -e "${M9_LANE:?Set M9_LANE to the private lane root}")
source_root=$(cd "$here/../../.." && pwd -P)
build=$(realpath -e "${F124_BUILD_ROOT:?Set F124_BUILD_ROOT to the isolated build root}")
evidence=$(realpath -e "${M9_EVIDENCE:?Set M9_EVIDENCE to the isolated evidence root}")
[[ ${M9_TEST_HOME:?Set M9_TEST_HOME to the lane profile home} == "$lane/profile/home" ]]
[[ $source_root == "$lane/"* && $build == "$lane/build/"* && $evidence == "$lane/evidence/"* ]]
elf="${F124_DESKTOP:-$build/desktop/gxde-aios-desktop}"
if [[ $integrity_only == 0 ]]; then
    elf=$(realpath -e "$elf")
    [[ $elf == "$build/"* && -x $elf && -f $here/desktop.py ]]
fi
modules="$build/runtime/node_modules"
[[ -x $modules/node/bin/node && -f $here/host.mjs ]]
[[ $(realpath -e "$modules") == "$modules" && $(realpath -e "$modules/node/bin/node") == "$modules/"* ]]
for pkg in dsh dsh-app-boot dsh-workspace dsh-api-workspace-controller dsh-api-session-controller dsh-storage-domain; do
    [[ -f $modules/@deepseek-ai/$pkg/package.json && ! -L $modules/@deepseek-ai/$pkg ]]
done
for bin in bwrap strace; do command -v "$bin" >/dev/null; done
if [[ $integrity_only == 0 ]]; then
    for bin in xvfb-run Xvfb dbus-run-session dbus-daemon xauth openbox xdotool; do command -v "$bin" >/dev/null; done
fi
prefix=run
if [[ $integrity_only == 1 ]]; then prefix=integrity; fi
run=$(mktemp -d "$evidence/$prefix-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
name=${run##*/}
printf '%s\n' "$run"
set +e
# No argv, login URL, cookies, network buffers or environment in the process ledger.
strace -f -qq -e trace=clone,clone3,fork,vfork,wait4,waitid,exit,exit_group -e signal=none -o "$run/process-exits.strace" \
    bwrap --die-with-parent --new-session --unshare-all --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind /etc /etc --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --tmpfs /mnt \
    --dir /mnt/profile --dir /mnt/tmp --dir /mnt/evidence --dir /mnt/deps --ro-bind "$modules" /mnt/deps/node_modules \
    --ro-bind "$source_root" "$source_root" --ro-bind "$build" "$build" --bind "$run" "/mnt/evidence/$name" --chdir "$here" \
    --setenv PATH /mnt/deps/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv M9_LANE /mnt --setenv M9_TEST_HOME /mnt/profile/home --setenv M9_EVIDENCE /mnt/evidence \
    --setenv HOME /mnt/profile/home --setenv USERPROFILE /mnt/profile/home --setenv DSH_HOME /mnt/profile/dsh \
    --setenv DSH_AGENTS_HOME /mnt/profile/agents --setenv TMPDIR /mnt/tmp --setenv XDG_CONFIG_HOME /mnt/profile/config \
    --setenv XDG_STATE_HOME /mnt/profile/state --setenv XDG_DATA_HOME /mnt/profile/data --setenv XDG_CACHE_HOME /mnt/profile/cache \
    --setenv XDG_RUNTIME_DIR /mnt/profile/run --setenv F124_STATE /mnt/profile/f124 --setenv F124_RUN "/mnt/evidence/$name" \
    --setenv F124_SOURCE_ROOT "$source_root" --setenv F124_BUILD_ROOT "$build" --setenv F124_DESKTOP "$elf" \
    --setenv F124_INTEGRITY_ONLY "$integrity_only" \
    --setenv F124_MODULES /mnt/deps/node_modules --setenv F124_OUTER_NET "$(readlink /proc/self/ns/net)" \
    --setenv F124_OUTER_MNT "$(readlink /proc/self/ns/mnt)" --setenv F124_OUTER_PID "$(readlink /proc/self/ns/pid)" \
    --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 --setenv QT_QUICK_BACKEND software \
    --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv QT_ACCESSIBILITY 1 --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 \
    --setenv NO_PROXY 127.0.0.1,localhost --setenv GTK_USE_PORTAL 0 --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-f124-system-bus \
    --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1 \
    -- /bin/bash "$here/run-isolated.sh" --actors >"$run/launcher.stdout" 2>"$run/launcher.stderr"
code=$?
printf '%d\n' "$code" >"$run/launcher.exit"
printf 'F124: exit=%d evidence=%s\n' "$code" "$run"
exit "$code"
