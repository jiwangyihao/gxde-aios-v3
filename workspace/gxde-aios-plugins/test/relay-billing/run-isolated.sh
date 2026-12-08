#!/usr/bin/env bash
# Exercise the installed web recipe and native Qt consumer with only loopback and disposable credentials.
set -euo pipefail
umask 077
if [[ $# != 6 || ! $1 =~ ^(host|window|overlap)$ || ! $2 =~ ^(token|dashboard)$ || ( $1 == overlap && $2 != dashboard ) ]]; then
    printf 'Usage: bash %s {host|window} {token|dashboard} | overlap dashboard, then: PACKAGED_HOST INSTALLED_DESKTOP GXTK7_SDK ARTIFACT_ROOT\n' "${0##*/}" >&2
    exit 2
fi
surface=$1; source=$2; runtime=$(realpath -e -- "$3"); app=$(realpath -e -- "$4"); sdk=$(realpath -e -- "$5")
case_dir=$(realpath -e -- "$(dirname -- "$0")"); plugins=$(realpath -e -- "$case_dir/../..")
tests=$(realpath -e -- "$plugins/../gxde-aios-desktop/tests"); balance=$plugins/packages/balance
package=$(realpath -e -- "$runtime/node_modules/gxde-plugin-balance")
[[ $package == "$runtime/"* && -x $runtime/node_modules/node/bin/node && -x $app && -f $balance/dist/index.js &&
   -f $sdk/share/gxtk7/sdk-manifest.json && -f $case_dir/$surface.mjs ]]
# The existing installed package registers the candidate compiled bytes; never write to the installation.
cmp -- "$balance/package.json" "$package/package.json"; cmp -- "$balance/cordis.patch.yml" "$package/cordis.patch.yml"
mkdir -p -- "$6"; output=$(mktemp -d -- "$(realpath -e -- "$6")/relay-$surface-$source-XXXXXXXX")
printf 'Private relay receipt: %s\n' "$output"
inputs=("$case_dir/fixture.mjs" "$case_dir/$surface.mjs" "$case_dir/run-isolated.sh" "$runtime/gxde-host-runtime.json"
        "$runtime/node_modules/node/bin/node" "$plugins/scripts/start-host.mjs" "$package/package.json" "$package/cordis.patch.yml"
        "$balance"/dist/*.js "$app" "$sdk/share/gxtk7/sdk-manifest.json")
if [[ $surface == window ]]; then inputs+=("$tests/relay_billing/window.py"); fi
sha256sum -- "${inputs[@]}" > "$output/inputs.sha256"
seat=(bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv)
for p in /usr /bin /sbin /lib /lib64; do
    if [[ -L $p ]]; then seat+=(--symlink "$(readlink -- "$p")" "$p"); elif [[ -d $p ]]; then seat+=(--ro-bind "$p" "$p"); fi
done
seat+=(--dir /etc)
for p in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime /etc/alternatives; do
    if [[ -e $p ]]; then seat+=(--ro-bind "$p" "$p"); fi
done
seat+=(--proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /mnt --tmpfs /run --tmpfs /work --chmod 0700 /work
       --ro-bind "$runtime" /runtime --ro-bind "$balance/dist" "/runtime/${package#"$runtime/"}/dist"
       --ro-bind "$plugins/scripts/start-host.mjs" /runtime/scripts/start-host.mjs --ro-bind "$app" /app/desktop
       --ro-bind "$sdk" /kit --ro-bind "$case_dir" /case --bind "$output" /receipts)
if [[ $surface == window ]]; then
    for path in relay_billing balance_account_x11.py balance_x11.py balance_observation.py balance_refresh.py attachments/desktop.py panel_reading/window.py; do
        seat+=(--ro-bind "$tests/$path" "/tests/$path")
    done
fi
for ns in net mnt pid; do seat+=(--setenv "GXDE_DISTRIBUTION_OUTER_${ns^^}" "$(readlink "/proc/self/ns/$ns")"); done
seat+=(--chdir /work --setenv PATH /runtime/node_modules/node/bin:/usr/bin:/bin:/usr/sbin:/sbin
       --setenv M9_LANE /mnt --setenv HOME /work/home --setenv USERPROFILE /work/home --setenv M9_TEST_HOME /work/home
       --setenv DSH_HOME /work/host/dsh --setenv DSH_AGENTS_HOME /work/host/agents --setenv TMPDIR /tmp
       --setenv XDG_RUNTIME_DIR /work/run --setenv XDG_CONFIG_HOME /work/config --setenv XDG_DATA_HOME /work/data
       --setenv XDG_STATE_HOME /work/state --setenv XDG_CACHE_HOME /work/cache --setenv LANG en_US.UTF-8 --setenv LC_ALL en_US.UTF-8
       --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software --setenv QT_SCALE_FACTOR 1
       --setenv LD_LIBRARY_PATH /kit/lib --setenv QML_IMPORT_PATH /kit/lib/qt6/qml --setenv GTK_USE_PORTAL 0
       --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv PYTHONDONTWRITEBYTECODE 1
       --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true)
rc=0
timeout --signal=TERM --kill-after=5s 100s "${seat[@]}" -- /bin/sh -ec '
    umask 077; mkdir -m700 /work/home /work/host /work/run /work/config /work/data /work/state /work/cache
    mkdir -p -m700 /mnt/run/balance; mkdir -m1777 /tmp/.X11-unix
    exec dbus-run-session -- /runtime/node_modules/node/bin/node "/case/$1.mjs" "$2" >/dev/null 2>&1
' sh "$surface" "$source" || rc=$?
printf '%d\n' "$rc" > "$output/exit"; printf 'Relay %s/%s exit: %d\n' "$surface" "$source" "$rc"; exit "$rc"
