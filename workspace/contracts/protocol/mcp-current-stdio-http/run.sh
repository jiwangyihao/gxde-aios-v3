#!/bin/sh
# Usage: run.sh NODE_MODULES EMPTY_PRIVATE_OUTPUT preflight|stdio|streamable-http [PRIVATE_TEMP_DIR]
# A non-default temp directory must exist, be empty and owned (0700). Mounts are private to the run.
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 2; }
[ "$#" -eq 3 ] || [ "$#" -eq 4 ] || fail 'expected modules, output, mode and optionally a private temporary directory'
case "$3" in preflight|stdio|streamable-http) ;; *) fail 'unknown transport check' ;; esac
suite=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
repo=$(git -C "$suite" rev-parse --show-toplevel)
modules=$(realpath -e -- "$1" 2>/dev/null) || fail 'invalid dependency directory'
out=$(realpath -e -- "$2" 2>/dev/null) || fail 'invalid output directory'
node="$modules/node/bin/node"
[ -x "$node" ] || fail 'the retained Node executable is missing'
owner_mode="$(id -u):700"
empty_private() {
    [ -d "$1" ] && [ "$(stat -c '%u:%a' -- "$1")" = "$owner_mode" ] || return 1
    child=$(find "$1" -mindepth 1 -maxdepth 1 -printf x -quit) || return 1
    [ -z "$child" ]
}
empty_private "$out" || fail 'output must be a fresh owned directory (0700)'
# Use the platform temporary directory seen by a clean child, not ambient Node options or profile settings.
os_tmp=$(/usr/bin/env -i "$node" -p 'require("node:fs").realpathSync(require("node:os").tmpdir())')
scratch=$os_tmp
if [ "$#" -eq 4 ]; then
    scratch=$(realpath -e -- "$4" 2>/dev/null) || fail 'invalid temporary directory'
    if [ "$scratch" != "$os_tmp" ]; then empty_private "$scratch" || fail 'temporary directory must be fresh and owned (0700)'; fi
fi
case "$out/" in //|"$repo/"*|"$modules/"*) fail 'output must be outside the worktree and dependencies' ;; esac
case "$scratch/" in //|"$repo/"*|"$modules/"*|"$out/"*) fail 'temporary storage must be separate from the worktree, dependencies and output' ;; esac
for keep in "$repo" "$modules" "$out"; do
    case "$keep/" in "$scratch/"*|"$os_tmp/"*) fail 'temporary mounts must not hide inputs or output' ;; esac
done
rc=0
/usr/bin/env -i PATH="$modules/node/bin:/usr/bin:/bin" LANG=C.UTF-8 LC_ALL=C.UTF-8 NO_COLOR=1 CI=true \
    DSH_TELEMETRY_DISABLED=1 OTEL_SDK_DISABLED=true DO_NOT_TRACK=1 DSH_PERMISSION_MODE=read-only \
    F116_PARENT_NET="$(readlink /proc/self/ns/net)" F116_PARENT_MNT="$(readlink /proc/self/ns/mnt)" \
    F116_MODULES="$modules" F116_OUT="$out" F116_REPO="$repo" F116_MODE="$3" TMPDIR="$scratch" F116_OS_TMP="$os_tmp" \
    unshare --user --map-root-user --mount --propagation private --net -- /bin/sh -ec '
        umask 077
        mount -t tmpfs -o size=192m,mode=1777,nosuid,nodev tmpfs "$F116_OS_TMP"
        if [ "$TMPDIR" != "$F116_OS_TMP" ]; then
            case "$TMPDIR/" in
                "$F116_OS_TMP/"*) mkdir -p -- "$TMPDIR" ;;
                *) mount -t tmpfs -o size=192m,mode=0700,nosuid,nodev tmpfs "$TMPDIR" ;;
            esac
        fi
        ip link set lo up
        F116_ROOT=$(mktemp -d --tmpdir="$TMPDIR")
        export F116_ROOT
        cd -- "$F116_ROOT"
        mkdir -m 700 home sample host
        ln -s "$F116_MODULES" node_modules
        printf "%s\n" "export const resolve = name => import.meta.resolve(name); export const load = name => import(name);" > resolver.mjs
        cd home
        export HOME="$PWD" USERPROFILE="$PWD" DSH_HOME="$PWD/dsh" DSH_AGENTS_HOME="$PWD/agents"
        node="$F116_MODULES/node/bin/node"
        "$node" "$1/prepare.mjs"
        case "$F116_MODE" in preflight) exit 0 ;; stdio) file=stdio.mjs ;; streamable-http) file=http.mjs ;; esac
        exec "$node" "$1/$file"
    ' f116 "$suite" || rc=$?
printf '%s\n' "$rc" > "$out/run.exit"
exit "$rc"
