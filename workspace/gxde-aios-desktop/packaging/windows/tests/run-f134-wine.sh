#!/usr/bin/env bash
# Linux host, Wine x64. Prepare a clean prefix once, never from a user's profile.
# A kit contains windows-x64/ (one installed release plus its matching Qt tests)
# and observer/boot-probe.exe. No build, deployment or SDK search during a run.
set -euo pipefail
umask 077

fail() { printf 'F134: %s\n' "$*" >&2; exit 2; }
case ${1:-}:$# in
    prepare:3|run:5) ;;
    *) fail "Usage: $0 prepare WINE_ROOT NEW_PREFIX | run WINE_ROOT PREFIX KIT RUNS" ;;
esac
here=$(dirname "$(realpath -e -- "$0")")
wine=$(realpath -e -- "$2")
lib=/usr/lib/x86_64-linux-gnu/wine
[[ -x $wine$lib/wine && -x $wine$lib/wineserver && -f $wine/usr/share/wine/wine.inf ]] ||
    fail 'Expected an extracted Wine x64 distribution with wine-common'

# Never expose a writable alias into a read-only input, including via a symlink.
disjoint() {
    local output=$1 input
    shift
    for input; do
        if [[ $output/ == "$input/"* || $input/ == "$output/"* ]]; then
            fail "Overlapping output and input: $output, $input"
        fi
    done
}

# Both modes use the same Wine binaries, system data and private X server. /usr
# remains read-only; the Qt kit and cross compiler need not be staged at all.
seat=(bwrap --unshare-all --unshare-user --disable-userns --cap-drop ALL
      --die-with-parent --new-session --hostname localhost --clearenv
      --overlay-src /usr --overlay-src "$wine/usr" --ro-overlay /usr
      --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64
      --symlink usr/sbin /sbin --proc /proc --dev /dev
      --ro-bind-data 3 /etc/passwd --ro-bind-data 4 /etc/group
      --ro-bind-data 5 /etc/hosts --uid 0 --gid 0
      --setenv HOME /work/home --setenv USER root --setenv LOGNAME root
      --setenv PATH "/usr/bin:/bin:$lib" --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8
      --setenv TMPDIR /tmp --setenv XDG_RUNTIME_DIR /run/user/0
      --setenv XDG_CACHE_HOME /work/cache --setenv XDG_CONFIG_HOME /work/config
      --setenv XDG_DATA_HOME /work/data --setenv WINEPREFIX /work/prefix
      --setenv WINEARCH win64 --setenv WINELOADER "$lib/wine" --setenv WINESERVER "$lib/wineserver"
      --setenv WINEDEBUG fixme-all --setenv QT_LOGGING_TO_CONSOLE 1 --setenv LP_NUM_THREADS 3)
for path in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/xdg/openbox /etc/localtime /etc/alternatives/awk; do
    if [[ -e $path ]]; then seat+=(--ro-bind "$(realpath -e -- "$path")" "$path"); fi
done
sandbox() {
    mkdir -p "$session"/{tmp,run/user/0,work/{home,cache,config,data}}
    timeout 150s "${seat[@]}" --bind "$session/tmp" /tmp --bind "$session/run" /run \
        --bind "$session/work" /work --chdir /work "$@" \
        3<<<'root:x:0:0:F134:/work/home:/bin/bash' 4<<<'root:x:0:' 5<<<'127.0.0.1 localhost'
}
display=(/usr/bin/xvfb-run -n 77 -s '-screen 0 1440x1000x24 -nolisten tcp -dpi 96 -noreset')

if [[ $1 == prepare ]]; then
    prefix=$(realpath -m -- "$3")
    [[ ! -e $3 && ! -L $3 ]] || fail 'Prefix already exists; use run or choose a new prefix'
    disjoint "$prefix" "$wine"
    session=$(mktemp -d -- "$(dirname "$prefix")/.wine-init-XXXXXXXX")
    trap 'rm -rf -- "$session"' EXIT
    # Ubuntu packages zlib separately from Wine. Seed only the pristine template.
    for pair in x86_64:system32 i686:syswow64; do
        zlib=$wine/usr/${pair%:*}-w64-mingw32/lib/zlib1.dll
        if [[ -f $zlib ]]; then
            install -Dm600 "$zlib" "$session/work/prefix/drive_c/windows/${pair#*:}/zlib1.dll"
        fi
    done
    sandbox -- "${display[@]}" /bin/bash -ec 'wine wineboot.exe --init; wineserver -w'
    [[ -s $session/work/prefix/system.reg ]] || fail 'Wine did not initialize a registry'
    mv -T -- "$session/work/prefix" "$prefix"
    exit 0
fi

prefix=$(realpath -e -- "$3")
kit=$(realpath -e -- "$4")
release=$kit/windows-x64
probe=$kit/observer/boot-probe.exe
runs=$(realpath -e -- "$5")
[[ -d $runs && -d $release && ! -L $release && -f $probe && ! -L $probe ]] || fail 'Missing release, probe or runs directory'
disjoint "$runs" "$kit" "$wine" "$prefix" "$(realpath -e -- "$probe")"
# wineboot writes the wine.inf mtime as a Windows text line (CRLF).
stamp=$(<"$prefix/.update-timestamp")
[[ -s $prefix/system.reg && -e $prefix/drive_c/windows/system32/kernel32.dll &&
   ${stamp%$'\r'} == "$(stat -c %Y "$wine/usr/share/wine/wine.inf")" ]] ||
    fail 'Prepare a clean prefix with the same Wine version before running'
for exe in gxde-aios-desktop tst_windows_portal_product tst_shell tst_windows_portal_surface gxde_windows_application_identity; do
    [[ -f $release/$exe.exe && ! -L $release/$exe.exe ]] || fail "Missing kit executable: $exe.exe"
done

round=$(mktemp -d -- "$runs/f134-XXXXXXXX")
session=$round/session
results=$round/results
mkdir -p "$session"/{upper,overlay-work} "$results"
printf 'F134 Wine x64: %s\n' "$round"
# Only the upper layer belongs to this session. Never install, copy or hard-link
# a release or a populated prefix. The lower paths are not mounted writable.
seat+=(--ro-bind "$release" /release --ro-bind "$probe" /observer/boot-probe.exe
       --bind "$results" /evidence)
if [[ -d /usr/share/fonts/truetype/arphic-gbsn00lp && -d $release/fonts ]]; then
    seat+=(--ro-bind /usr/share/fonts/truetype/arphic-gbsn00lp /release/fonts)
fi
status=0
sandbox --overlay-src "$prefix" --overlay "$session/upper" "$session/overlay-work" /work/prefix \
    -- "${display[@]}" /bin/bash -seu >"$results/qt-run.log" 2>&1 <<'F134' || status=$?
    ulimit -c 0
    openbox --sm-disable > /evidence/openbox.log 2>&1 & wm=$!
    trap 'kill "$wm" 2>/dev/null || :; wineserver -k 2>/dev/null || :' EXIT
    wine --version
    rc=0
    qt() {
        local name=$1 exe=$2 result=0
        shift 2
        GXDE_CAPTURE_DIR="Z:\\evidence\\captures" QSG_INFO=1 timeout 28s wine "Z:\\release\\$exe.exe" \
            "$@" -v1 -o "Z:\\evidence\\$name.qt.txt,txt" >"/evidence/$name.wine.log" 2>&1 || result=$?
        echo "$name rc=$result"
        if [[ $result != 0 ]] || ! grep -q "0 failed, 0 skipped" "/evidence/$name.qt.txt"; then rc=1; fi
    }
    qt unsupported tst_windows_portal_product -platform offscreen unavailable
    qt supported tst_windows_portal_product -platform windows nativeNavigation taskbarFiltering
    qt rebind tst_shell -platform windows windowsPortalGridRebindsOnAccessChange
    qt identity gxde_windows_application_identity
    qt surface tst_windows_portal_surface -platform offscreen
    # The native probe creates temp/ under its output, so run it in /work and
    # publish only the original evidence files, not the temporary profile.
    mkdir /work/capture
    probe=0
    GXDE_BOOT_PROBE_CLEAN_ENV=1 GXDE_BOOT_PROBE_RENDERER=default timeout 65s wine \
        "Z:\\observer\\boot-probe.exe" "Z:\\release\\gxde-aios-desktop.exe" --portal \
        "Z:\\work\\capture" --data-dir "C:\\F134-Portal" >/evidence/default-probe.log 2>&1 || probe=$?
    echo "portal-default rc=$probe"
    if ((probe)); then exit "$probe"; fi
    exit "$rc"
F134
cat "$results/qt-run.log"
mkdir "$results/portal-default"
for name in receipt.json window.bmp stdout.log stderr.log; do
    file=$session/work/capture/$name
    if [[ -f $file && ! -L $file ]]; then mv -- "$file" "$results/portal-default/"; fi
done
if ((status)); then exit "$status"; fi
HOME="$session/work/home" TMPDIR="$session/tmp" XDG_CACHE_HOME="$session/work/cache" \
    python3 -B "$here/check_first_screen.py" portal "$results/portal-default/window.bmp" >"$results/portal-default.ocr.log"
