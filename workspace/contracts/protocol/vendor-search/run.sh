#!/bin/sh
# Linux server QA: the installed host is read-only. Only the synthetic loopback receivers are reachable.
set -eu
umask 077
PATH=/usr/bin:/bin; export PATH
[ "$#" -ge 2 ] && [ "$#" -le 5 ] || { echo 'Usage: run.sh HOST NEW_OUTPUT_DIR [all|F093|F094|F095|cited-sources] [FIXED_TARBALL_DIR] [CHROMIUM_DIR]' >&2; exit 2; }
suite=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
host=$(realpath -e -- "$1")
out=$(realpath -m -- "$2")
mode=${3:-all}
case "$mode" in
    cited-sources) [ "$#" -eq 5 ] || { echo 'cited-sources requires the tarball directory and Chromium directory' >&2; exit 2; }; browser=$(realpath -e -- "$5"); test -x "$browser/chrome";;
    all|F093|F094|F095) [ "$#" -le 4 ] || exit 2;;
    *) echo 'Unknown search row' >&2; exit 2;;
esac
archives=$(realpath -e -- "${4:-$suite/tarballs}")
for p in "$suite" "$host" "$archives"; do case "$out/" in "$p/"*) echo 'Evidence must be outside source and installation' >&2; exit 2;; esac; done
set --
if [ "$mode" = cited-sources ]; then
    case "$out/" in "$browser/"*) echo 'Evidence must be outside Chromium' >&2; exit 2;; esac
    set -- --ro-bind "$browser" /browser --ro-bind-try /etc/fonts /etc/fonts
fi
mkdir -m 700 -- "$out"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
printf '%s\n' 'qa:x:1000:1000::/work:/bin/sh' > "$scratch/passwd"
printf '%s\n' 'qa:x:1000:' > "$scratch/group"
rc=0
/usr/bin/env -i PATH=/usr/bin:/bin /usr/bin/timeout -k 4s 110s /usr/bin/bwrap --unshare-all --unshare-user --new-session --die-with-parent --clearenv --uid 1000 --gid 1000 --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --dir /etc --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache \
    --ro-bind "$scratch/passwd" /etc/passwd --ro-bind "$scratch/group" /etc/group \
    --ro-bind "$host" /opt/host --ro-bind "$suite" /suite --ro-bind "$archives" /archives --tmpfs /work --bind "$out" /out --chdir /work \
    "$@" \
    --setenv SEARCH_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv SEARCH_OUTER_MNT "$(readlink /proc/self/ns/mnt)" --setenv SEARCH_OUTER_PID "$(readlink /proc/self/ns/pid)" \
    --setenv PATH /opt/host/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv DSH_PERMISSION_MODE read-only --setenv NO_COLOR 1 --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true \
    -- /usr/bin/setpriv --no-new-privs /bin/sh -ec '
        umask 077
        python3 -IB /suite/release.py install /opt/host /work/addon --archives /archives > /out/install.json
        run() {
            rc=0
            if [ "$1" = cited-sources ]; then node /suite/cited-sources.mjs || rc=$?
            else node /suite/installed-search.mjs "$1" || rc=$?; fi
            printf "%s\n" "$rc" > "/out/$1.node.exit"
            if [ "$rc" -eq 0 ]; then
                if [ "$1" = cited-sources ]; then node /suite/cited-sources.mjs --check || rc=$?
                else node /suite/stage-result.mjs "$1" "/out/$1.json" || rc=$?; fi
            fi
            printf "%s\n" "$rc" > "/out/$1.exit"
            return "$rc"
        }
        row_run() {
            row=$1; home=/work/$row-home
            mkdir -m 700 "$home"
            cd "$home"
            export HOME="$home" USERPROFILE="$home" DSH_HOME="$home/dsh" DSH_AGENTS_HOME="$home/agents"
            export XDG_RUNTIME_DIR="$home/runtime" XDG_CONFIG_HOME="$home/config" XDG_DATA_HOME="$home/data" XDG_CACHE_HOME="$home/cache" TMPDIR="$home/tmp"
            mkdir -m 700 "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$TMPDIR" "$home/workspace"
            run "$row"
            if [ "$row" = F095 ]; then run F095-cold; fi
        }
        case "$1" in all) row_run F093; row_run F094; row_run F095;; *) row_run "$1";; esac
    ' probe "$mode" </dev/null || rc=$?
printf '%s\n' "$rc" > "$out/run.exit"
exit "$rc"
