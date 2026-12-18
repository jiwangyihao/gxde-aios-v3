#!/bin/sh
# Run only against an explicitly supplied binary/runtime and a new synthetic root.
set -eu
if [ "$#" -lt 4 ]; then
    echo "usage: sh mcp_startup_stock.sh TEST_BINARY PREPARED_HOST GXTK7_SDK NEW_OUTPUT [QtTest options]" >&2
    exit 2
fi
binary=$(realpath "$1")
runtime=$(realpath "$2")
sdk=$(realpath "$3")
output=$4
shift 4
[ -x "$binary" ]
[ -f "$runtime/gxde-host-runtime.json" ]
[ ! -e "$output" ]
mkdir -m 700 -p "$output"
output=$(realpath "$output")
mkdir -m 700 "$output/home" "$output/tmp" "$output/run"
exec bwrap --unshare-all --die-with-parent --new-session \
    --ro-bind / / --bind "$output" "$output" --bind "$output/tmp" /tmp \
    --tmpfs /run --proc /proc --dev /dev --chdir "$output" --clearenv \
    --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 \
    --setenv HOME "$output/home" --setenv XDG_RUNTIME_DIR "$output/run" --setenv TMPDIR /tmp \
    --setenv GXDE_MCP_TEST_ROOT "$output" \
    --setenv GXDE_MCP_TEST_NODE "$runtime/node_modules/node/bin/node" \
    --setenv GXDE_DSH_NODE "$runtime/node_modules/node/bin/node" \
    --setenv GXDE_DSH_CLI "$runtime/scripts/start-host.mjs" \
    --setenv GXDE_TEST_QML_IMPORT "$sdk/lib/qt6/qml" \
    --setenv QML_IMPORT_PATH "$sdk/lib/qt6/qml" --setenv LD_LIBRARY_PATH "$sdk/lib" \
    --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion \
    --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv NO_PROXY '*' \
    xvfb-run -a -s "-screen 0 1280x900x24 -nolisten tcp" \
    "$binary" "$@"
