#!/usr/bin/env bash
# Private-seat witness: installed --chat and the explicitly selected packaged host/Qt SDK.
set -euo pipefail
umask 077
if [[ $# != 4 && ( $# != 5 || ${5-} != --reconnect ) ]]; then
    printf 'Usage: bash %s INSTALLED_ELF PACKAGED_HOST QT_SDK ARTIFACT_ROOT [--reconnect]\n' "${0##*/}" >&2
    printf 'Optional: F088_WIDTH=900..1450 (default 1450); this does not replace an independent review run.\n' >&2
    exit 2
fi
app=$(realpath -e -- "$1" 2>/dev/null) || { printf 'Invalid INSTALLED_ELF.\n' >&2; exit 2; }
runtime=$(realpath -e -- "$2" 2>/dev/null) || { printf 'Invalid PACKAGED_HOST.\n' >&2; exit 2; }
sdk=$(realpath -e -- "$3" 2>/dev/null) || { printf 'Invalid QT_SDK.\n' >&2; exit 2; }
tests=$(realpath -e -- "$(dirname -- "$0")/..")
scenario=accounting
if [[ ${5-} == --reconnect ]]; then scenario=reconnect; fi
width=${F088_WIDTH:-1450}
[[ $width =~ ^[0-9]{3,4}$ ]] && (( 10#$width >= 900 && 10#$width <= 1450 )) || {
    printf 'F088_WIDTH must be an integer from 900 through 1450.\n' >&2
    exit 2
}
[[ -f $app && -x $app && $(head -c4 -- "$app") == $'\x7fELF' &&
   -x $runtime/node_modules/node/bin/node && -f $runtime/scripts/start-host.mjs &&
   -f $runtime/gxde-host-runtime.json && -f $sdk/share/gxtk7/sdk-manifest.json &&
   -f $tests/session_accounting/host.mjs && -f $tests/session_accounting/window.py ]] || {
    printf 'Required installed runtime or witness input is unavailable.\n' >&2
    exit 2
}
mkdir -p -- "$4"
output=$(mktemp -d -- "$(realpath -e -- "$4")/$scenario-XXXXXXXX")
printf 'Private accounting receipt: %s\n' "$output"
# Public role names, never machine-local input paths, accompany the source hashes.
helpers=(session_accounting/host.mjs session_accounting/window.py session_accounting/run-isolated.sh
         balance_x11.py balance_observation.py balance_refresh.py panel_reading/window.py attachments/desktop.py)
extra_modules=()
if [[ $scenario == reconnect ]]; then
    helpers+=(session_accounting/reconnect.py session_accounting/reconnect-host.mjs)
    extra_modules+=(node_modules/@deepseek-ai/dsh-session-stats/{package.json,lib/index.js}
                    node_modules/@deepseek-ai/dsh-api-gateway/lib/{index.js,types/stream-protocol.js}
                    node_modules/@deepseek-ai/dsh-api-session-controller/lib/index.js
                    node_modules/@deepseek-ai/dsh-host-webserver/lib/index.js
                    node_modules/ws/{package.json,lib/constants.js,lib/websocket.js,lib/websocket-server.js})
fi
inputs=("$app" "$sdk/share/gxtk7/sdk-manifest.json" "${helpers[@]/#/$tests/}")
names=(desktop.elf sdk-manifest.json "${helpers[@]}")
for module in "${extra_modules[@]}" gxde-host-runtime.json scripts/start-host.mjs node_modules/node/bin/node \
    node_modules/@deepseek-ai/dsh-llm-pi-ai/package.json node_modules/@deepseek-ai/dsh-llm-pi-ai/lib/index.js \
    node_modules/@deepseek-ai/dsh-token-meter/package.json node_modules/@deepseek-ai/dsh-token-meter/lib/index.js \
    node_modules/@deepseek-ai/dsh-agent-loop/lib/index.js \
    node_modules/@earendil-works/pi-ai/package.json node_modules/@earendil-works/pi-ai/dist/api/openai-completions.js \
    node_modules/@earendil-works/pi-ai/dist/models.js; do
    inputs+=("$runtime/$module")
    names+=("runtime/$module")
done
for i in "${!inputs[@]}"; do
    if [[ ! -f ${inputs[$i]} || ! -r ${inputs[$i]} ]]; then
        printf 'Required input unavailable: %s\n' "${names[$i]}" >&2
        exit 2
    fi
    digest=$(sha256sum <"${inputs[$i]}")
    printf '%s  %s\n' "${digest%% *}" "${names[$i]}"
done >"$output/inputs.sha256"
printf '{\n  "schema": 2,\n  "scenario": "%s",\n  "width": %d,\n' "$scenario" "$((10#$width))" >"$output/input-scope.json"
cat >>"$output/input-scope.json" <<'JSON'
  "argumentRoles": ["INSTALLED_ELF", "PACKAGED_HOST", "QT_SDK", "ARTIFACT_ROOT"],
  "selection": "The supplied installation and packaged runtime are bound read-only; no fixed build digest selects them.",
  "installation": {"desktop": "desktop.elf", "runtimeManifest": "runtime/gxde-host-runtime.json", "node": "runtime/node_modules/node/bin/node", "qtSdkManifest": "sdk-manifest.json", "desktopMode": "--chat"},
  "invokedScripts": [
    {"script": "session_accounting/run-isolated.sh", "interpreter": "bash", "arguments": "argumentRoles in order"},
    {"script": "session_accounting/window.py", "interpreter": "/usr/bin/python3", "arguments": ["-B", "/tests/session_accounting/window.py"]},
    {"script": "session_accounting/host.mjs", "interpreter": "runtime/node_modules/node/bin/node", "arguments": ["/tests/session_accounting/host.mjs"]},
    {"script": "runtime/scripts/start-host.mjs", "invocation": "imported by host.mjs; startHost receives --port 0 and the owned provider configuration overlay"}
  ],
  "fingerprints": "inputs.sha256; host provenance rechecks these exact mounted bytes and records byte counts",
  "fingerprintScope": "Named witness/helper scripts, installed ELF, selected runtime manifest/interpreter/entry/accounting sources, and SDK manifest only; not a whole dependency tree or a source-to-ELF rebuild claim.",
  "pathScope": "Public roles and private-seat mount names only; original machine-local arguments are not published here."
}
JSON
seat=(bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv)
for path in /usr /bin /sbin /lib /lib64; do
    if [[ -L $path ]]; then
        seat+=(--symlink "$(readlink -- "$path")" "$path")
    elif [[ -d $path ]]; then
        seat+=(--ro-bind "$path" "$path")
    fi
done
seat+=(--dir /etc)
for path in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime /etc/alternatives; do
    if [[ -e $path ]]; then seat+=(--ro-bind "$path" "$path"); fi
done
seat+=(--proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /mnt --tmpfs /run
    --tmpfs /work --chmod 0700 /work
    --ro-bind "$app" /app/desktop --ro-bind "$runtime" /runtime --ro-bind "$sdk" /kit --bind "$output" /receipts)
# Import helpers, but never execute any old witness or frozen scenario.
for path in "${helpers[@]}"; do
    seat+=(--ro-bind "$tests/$path" "/tests/$path")
done
for namespace in net mnt pid; do
    seat+=(--setenv "GXDE_DISTRIBUTION_OUTER_${namespace^^}" "$(readlink "/proc/self/ns/$namespace")")
done
seat+=(--chdir /work --setenv PATH /runtime/node_modules/node/bin:/usr/bin:/bin:/usr/sbin:/sbin
    --setenv M9_LANE /mnt --setenv HOME /work/home --setenv USERPROFILE /work/home --setenv M9_TEST_HOME /work/home
    --setenv DSH_HOME /work/host/dsh --setenv DSH_AGENTS_HOME /work/host/agents --setenv TMPDIR /tmp
    --setenv XDG_RUNTIME_DIR /work/run --setenv XDG_CONFIG_HOME /work/config --setenv XDG_DATA_HOME /work/data
    --setenv XDG_STATE_HOME /work/state --setenv XDG_CACHE_HOME /work/cache
    --setenv LANG zh_CN.UTF-8 --setenv LC_ALL zh_CN.UTF-8 --setenv F088_WIDTH "$((10#$width))"
    --setenv GXDE_ACCOUNTING_SCENARIO "$scenario"
    --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software --setenv QT_SCALE_FACTOR 1
    --setenv QML_IMPORT_PATH /kit/lib/qt6/qml --setenv LD_LIBRARY_PATH /kit/lib
    --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv GTK_USE_PORTAL 0
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus --setenv DSH_TELEMETRY_DISABLED 1
    --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1)
rc=0
timeout --signal=TERM --kill-after=6s 240s "${seat[@]}" -- /bin/sh -ec '
    umask 077
    mkdir -m700 /work/home /work/host /work/run /work/config /work/data /work/state /work/cache
    mkdir -m1777 /tmp/.X11-unix
    exec dbus-run-session -- /usr/bin/python3 -B /tests/session_accounting/window.py
' >"$output/launcher.stdout" 2>"$output/launcher.stderr" || rc=$?
printf '%d\n' "$rc" >"$output/exit"
printf 'Accounting window exit: %d\n' "$rc"
exit "$rc"
