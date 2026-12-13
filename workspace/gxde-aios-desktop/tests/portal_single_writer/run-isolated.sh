#!/usr/bin/env bash
# Consumes existing build targets. All writable state is namespace-private or evidence-only.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${1:-} == --inside ]]; then
    [[ $# == 1 && $HOME == /mnt/profile/home && $DSH_HOME == /mnt/profile/dsh ]]
    for ns in user net mnt pid; do key=W3_OUTER_${ns^^}; [[ $(readlink /proc/self/ns/"$ns") != "${!key}" ]]; done
    if [[ $W7_PORTAL_SCENE == row-menu-* || $W7_PORTAL_SCENE == global-drag* || $W7_PORTAL_SCENE == drag-consume* || $W7_PORTAL_SCENE == staging-order* || $W7_PORTAL_SCENE == remove-ack-normal || $W7_PORTAL_SCENE == remove-ack-lost || $W7_PORTAL_SCENE == save-ack-* || $W7_PORTAL_SCENE == copy-feedback-* ]]; then
        # The Qt legacy-store check reads data beneath this verified private HOME.
        export XDG_DATA_HOME="$HOME/data"
    fi
    mkdir -p -m 700 "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" \
        "$XDG_STATE_HOME" "$XDG_CACHE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR" /mnt/profile/host /mnt/profile/x11
    if [[ $W7_GEOMETRY == 1 ]]; then
        exec /usr/bin/python3 -B "$here/geometry_bootstrap.py"
    fi
    if [[ $W7_PORTAL_SCENE == live-displays || $W7_PORTAL_SCENE == cold-outputs || $W7_PORTAL_SCENE == mixed-dpi || $W7_PORTAL_SCENE == explicit-placement || $W7_PORTAL_SCENE == open-item-output || $W7_PORTAL_SCENE == fullscreen-* ]]; then
        mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
        driver=live_display_x11.py
        if [[ $W7_PORTAL_SCENE == fullscreen-* ]]; then driver=fullscreen_dual_x11.py; fi
        if [[ $W7_PORTAL_SCENE == mixed-dpi || $W7_PORTAL_SCENE == explicit-placement ]]; then driver=mixed_dpi_x11.py; fi
        exec timeout --signal=TERM --kill-after=5s 100s dbus-run-session -- \
            /usr/bin/python3 -B "$here/$driver"
    fi
    if [[ $W7_PORTAL_SCENE == draft-consumer ]]; then
        exec dbus-run-session -- timeout --signal=TERM --kill-after=8s 240s /usr/bin/python3 -B "$here/../portal_draft_consumer/receipts.py"
    elif [[ $W7_PORTAL_SCENE == dialog-focus-close || $W7_PORTAL_SCENE == dialog-focus-wm-close ]]; then
        screen=800x600
        if [[ $W7_PORTAL_SCENE == dialog-focus-wm-close ]]; then screen=760x620; fi
        exec timeout --signal=TERM --kill-after=8s 150s dbus-run-session -- \
            xvfb-run -a -s "-screen 0 ${screen}x24 -dpi 96 -nolisten tcp -noreset" \
            /usr/bin/python3 -B "$here/dialog_focus_x11.py"
    elif [[ $W7_PORTAL_SCENE == row-menu-* ]]; then
        exec timeout --signal=TERM --kill-after=8s 120s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset -r' \
            /usr/bin/python3 -B "$here/row_menu_identity_x11.py"
    elif [[ $W7_PORTAL_SCENE == manual-frame-* || $W7_PORTAL_SCENE == manual-edge-* || $W7_PORTAL_SCENE == staging-row-* ]]; then
        screen=1520x1100
        driver=manual_frame_x11.py
        if [[ $W7_PORTAL_SCENE == staging-row-* ]]; then driver=staging_row_x11.py; fi
        if [[ $W7_PORTAL_SCENE == *-narrow ]]; then screen=560x920; fi
        if [[ $W7_PORTAL_SCENE == manual-edge-* ]]; then
            mkdir -p "$XDG_CONFIG_HOME/openbox"
            printf '%s\n' '<openbox_config xmlns="http://openbox.org/3.4/rc"><margins><left>24</left><top>24</top><right>12</right><bottom>12</bottom></margins></openbox_config>' > "$XDG_CONFIG_HOME/openbox/rc.xml"
        fi
        exec timeout --signal=TERM --kill-after=8s 120s dbus-run-session -- \
            xvfb-run -a -s "-screen 0 ${screen}x24 -dpi 96 -nolisten tcp -noreset" \
            /usr/bin/python3 -B "$here/$driver"
    elif [[ $W7_PORTAL_SCENE == result-surface-* ]]; then
        exec timeout --signal=TERM --kill-after=8s 105s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1200x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/result_surface_x11.py"
    elif [[ $W7_PORTAL_SCENE == global-drag-connected ]]; then
        export W8_OUTER_NET="$W3_OUTER_NET" W8_OUTER_MNT="$W3_OUTER_MNT" W8_OUTER_PID="$W3_OUTER_PID"
        exec timeout --signal=TERM --kill-after=8s 150s dbus-run-session -- \
            /usr/bin/python3 -B "$here/../connected_transfer/scene.py" --app "$W3_APP" \
            --source "$W3_CLIPBOARD" --runtime /mnt/runtime --work "$HOME" --artifacts /mnt/evidence
    elif [[ $W7_PORTAL_SCENE == global-drag* ]]; then
        driver=global_drag_x11.py
        if [[ $W7_PORTAL_SCENE == global-drag-nonempty ]]; then driver=nonempty_drag_x11.py; fi
        exec timeout --signal=TERM --kill-after=8s 130s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/$driver"
    elif [[ $W7_PORTAL_SCENE == wayland-drop ]]; then
        # F135's standalone v1 receiver insists on these paths; both resolve into the private lane.
        ln -s "$XDG_RUNTIME_DIR" /run/f135
        ln -s "$M9_TEST_HOME" /tmp/f135-home
        exec timeout --signal=TERM --kill-after=8s 125s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/wayland_drop.py"
    elif [[ $W7_PORTAL_SCENE == drag-consume* ]]; then
        exec timeout --signal=TERM --kill-after=8s 130s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/drag_consume_x11.py"
    elif [[ $W7_PORTAL_SCENE == staging-order* ]]; then
        exec timeout --signal=TERM --kill-after=8s 120s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/staging_order_x11.py"
    elif [[ $W7_PORTAL_SCENE == remove-ack-normal || $W7_PORTAL_SCENE == remove-ack-lost ]]; then
        exec timeout --signal=TERM --kill-after=8s 150s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/remove_ack_x11.py"
    elif [[ $W7_PORTAL_SCENE == copy-feedback-* ]]; then
        exec timeout --signal=TERM --kill-after=8s 120s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/copy_feedback_x11.py"
    elif [[ $W7_PORTAL_SCENE == save-ack-* ]]; then
        exec timeout --signal=TERM --kill-after=8s 150s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/save_ack_x11.py"
    elif [[ $W7_PORTAL_SCENE == cancel-download || $W7_PORTAL_SCENE == confirm-keys ]]; then
        exec timeout --signal=TERM --kill-after=8s 150s dbus-run-session -- \
            xvfb-run -a -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
            /usr/bin/python3 -B "$here/download_cancel_x11.py"
    elif [[ $W7_PORTAL_SCENE == media-services ]]; then
        exec timeout --signal=TERM --kill-after=5s 100s /usr/bin/python3 -B "$here/media_services_x11.py"
    elif [[ $W7_PORTAL_SCENE == voice-bundle ]]; then
        exec timeout --signal=TERM --kill-after=5s 115s /usr/bin/python3 -B "$here/voice_bundle_x11.py"
    elif [[ $W7_PORTAL_SCENE == audio-details ]]; then
        exec dbus-run-session -- timeout --signal=TERM --kill-after=5s 90s /usr/bin/python3 -B "$here/audio_details_x11.py"
    elif [[ ${W5_FULLSCREEN:-0} == 1 ]]; then
        exec dbus-run-session -- timeout --signal=TERM --kill-after=5s 90s /usr/bin/python3 -B "$here/fullscreen_x11.py"
    fi
    exec dbus-run-session -- timeout --signal=TERM --kill-after=8s 240s /usr/bin/python3 -B "$here/desktop.py"
fi
usage() {
    printf 'Usage: bash %s --app APP --source HELPER --runtime RUNTIME --artifacts DIR [--plugins-source ROOT] [--gxtk7-prefix SDK] [--copy-feedback [--scene reset|reconcile|all] [--locale zh_CN|en_US|en_GB] | --dialog-focus [--scene close|wm-close|all] | --staging-row roomy|narrow | --manual-frame roomy|narrow | --manual-edge roomy|narrow | --row-menu keyboard|pointer | --result-surface light|dark | --global-drag [--scene nonempty|connected] | --save-ack [--scene text|result followed by -normal|-local|-refused|-lost] [--locale zh_CN|en_US|en_GB] | --cancel-download | --confirm-keys | --remove-ack | --drag-receipt TARGET [--scene text|image] | --wayland-drop SEAT RECEIVER | --staging-order [--scene order|concurrent|all] | --draft-consumer | --fullscreen [--scene manual-intent] | --audio-details | --live-displays X11_PREFIX --screen-probe OBSERVER [--scene all|cold-outputs|open-item-output] | --geometry --screen-probe PROBE [--scene edge|roomy|limited|all] [--preview]]\n' "$0" >&2
    printf 'Optional media service states: --media-services [--locale zh_CN|en_US|en_GB] (installed --app required).\n' >&2
    printf 'Enabled voice input after a cold start: --voice-bundle (installed --app, ffmpeg and ffprobe required).\n' >&2
    printf 'Geometry requires M9_LANE, M9_TEST_HOME under its profile, and artifacts under its evidence directory. No build or dependency download is performed.\n' >&2
    exit 2
}
app= source= runtime= artifacts= probe= scene=all geometry=0 preview=0 draft_consumer=0 fullscreen=0 audio=0 remove_ack=0 cancel_download=0 confirm_keys=0 save_ack=0
staging_order=0 global_drag=0 copy_feedback=0 dialog_focus=0
media_services=0 voice_bundle=0
result_scheme=
frame_scene=
frame_suite=
drag_target=
wl_seat= wl_receiver=
display_prefix=
locale=zh_CN
sdk=
plugins_source=
while [[ $# -gt 0 ]]; do
    case $1 in
        --wayland-drop)
            [[ $# -ge 3 ]] || usage
            wl_seat=$(realpath -e "$2"); wl_receiver=$(realpath -e "$3")
            shift 3; continue ;;
        --draft-consumer) draft_consumer=1; shift; continue ;;
        --dialog-focus) dialog_focus=1; shift; continue ;;
        --row-menu)
            [[ -z $frame_scene && ( ${2:-} == keyboard || ${2:-} == pointer ) ]] || usage
            frame_suite=row-menu; frame_scene=$2; shift 2; continue ;;
        --manual-frame|--manual-edge|--staging-row)
            [[ -z $frame_scene && ( ${2:-} == roomy || ${2:-} == narrow ) ]] || usage
            frame_suite=${1#--}; frame_scene=$2; shift 2; continue ;;
        --result-surface)
            [[ ${2:-} == light || ${2:-} == dark ]] || usage
            result_scheme=$2; shift 2; continue ;;
        --global-drag) global_drag=1; shift; continue ;;
        --fullscreen) fullscreen=1; shift; continue ;;
        --audio-details) audio=1; shift; continue ;;
        --media-services) media_services=1; shift; continue ;;
        --voice-bundle) voice_bundle=1; shift; continue ;;
        --cancel-download) cancel_download=1; shift; continue ;;
        --confirm-keys) confirm_keys=1; shift; continue ;;
        --remove-ack) remove_ack=1; shift; continue ;;
        --staging-order) staging_order=1; shift; continue ;;
        --save-ack) save_ack=1; shift; continue ;;
        --copy-feedback) copy_feedback=1; shift; continue ;;
        --geometry) geometry=1; shift; continue ;;
        --preview) preview=1; shift; continue ;;
    esac
    [[ $# -ge 2 ]] || usage
    case $1 in
        --app) app=$(realpath -e "$2") ;;
        --source) source=$(realpath -e "$2") ;;
        --runtime) runtime=$(realpath -e "$2") ;;
        --plugins-source) plugins_source=$(realpath -e "$2") ;;
        --gxtk7-prefix) sdk=$(realpath -e "$2") ;;
        --drag-receipt) drag_target=$(realpath -e "$2") ;;
        --live-displays) display_prefix=$(realpath -e "$2") ;;
        --artifacts) artifacts=$(realpath -e "$2") ;;
        --screen-probe) probe=$(realpath -e "$2") ;;
        --scene) scene=$2 ;;
        --locale) locale=$2 ;;
        *) usage ;;
    esac
    shift 2
done
modes=$(( geometry + draft_consumer + fullscreen + audio + media_services + voice_bundle + remove_ack + cancel_download + confirm_keys + save_ack + copy_feedback + staging_order + global_drag + dialog_focus + (${#frame_scene} != 0) + (${#result_scheme} != 0) + (${#drag_target} != 0) + (${#wl_seat} != 0) ))
(( modes <= 1 )) && [[ -z $display_prefix || $modes == 0 ]] || usage
[[ $locale == zh_CN || ( ( $save_ack == 1 || $copy_feedback == 1 || $media_services == 1 ) && ( $locale == en_US || $locale == en_GB ) ) ]] || usage
[[ -x $app && -x $source && -d $artifacts && -d $runtime/node_modules ]] || usage
[[ -x $runtime/node_modules/node/bin/node && -f $runtime/node_modules/@deepseek-ai/dsh/lib/bin.js ]] || usage
extra=()
scale=1
scenes=(single-writer)
prefix=w3-portal-single-writer
if [[ $geometry == 1 ]]; then
    [[ -x $probe && -n ${M9_LANE:-} && -n ${M9_TEST_HOME:-} ]] || usage
    lane=$(realpath -e "$M9_LANE"); home=$(realpath -e "$M9_TEST_HOME")
    [[ $home == "$lane/profile/"* && ( $artifacts == "$lane/evidence" || $artifacts == "$lane/evidence/"* ) ]] || usage
    [[ $scene == all || $scene == edge || $scene == roomy || $scene == limited ]] || usage
    # Every actor, including the bounded directory-mode controller, is capless.
    extra=(--cap-drop ALL --ro-bind "$(dirname "$probe")" /mnt/probes
           --setenv W7_SCREEN_PROBE "/mnt/probes/$(basename "$probe")")
    scale=1.75
    scenes=("$scene")
    if [[ $scene == all ]]; then scenes=(edge roomy limited); fi
    prefix=w7-portal-released
elif [[ -n $display_prefix ]]; then
    [[ -f $probe && -x $display_prefix/lib/xorg/Xorg && -x $display_prefix/bin/xrandr && -f $display_prefix/lib/xorg/modules/drivers/dummy_drv.so && $preview == 0 ]] || usage
    extra=(--cap-drop ALL --ro-bind "$display_prefix" /mnt/x11 --ro-bind "$probe" /mnt/placement-observer.so)
    case $scene in
        all) scenes=(live-displays); prefix=portal-live-displays ;;
        open-item-output|fullscreen-pinned|fullscreen-staged)
            install_root=$(dirname "$(dirname "$app")")
            [[ -d $install_root/share && $app == "$install_root/bin/"* ]] || usage
            extra+=(--ro-bind "$install_root" /mnt/installation --setenv W3_APP "/mnt/installation/bin/$(basename "$app")")
            scenes=("$scene"); prefix="portal-$scene" ;;
        mixed-dpi|explicit-placement)
            reader=$(dirname "$probe")/portal_placement_read
            install_root=$(dirname "$(dirname "$app")")
            [[ -x $reader && -d $install_root/share && $app == "$install_root/bin/"* ]] || usage
            extra+=(--ro-bind "$reader" /mnt/placement-read --ro-bind "$install_root" /mnt/installation
                    --setenv W3_APP "/mnt/installation/bin/$(basename "$app")")
            if [[ -L $runtime/node_modules/node ]]; then
                deps=$(dirname "$(realpath -e "$runtime/node_modules/node")")
                [[ ${deps##*/} == node_modules && -f $deps/@deepseek-ai/dsh/lib/bin.js ]] || usage
                extra+=(--ro-bind "$deps" "$deps")
            fi
            scenes=("$scene"); prefix="portal-$scene" ;;
        cold-outputs)
            reader=$(dirname "$probe")/portal_placement_read
            [[ -x $reader ]] || usage
            extra+=(--ro-bind "$reader" /mnt/placement-read)
            scenes=(cold-outputs); prefix=portal-cold-outputs ;;
        *) usage ;;
    esac
else
    [[ -z $probe && ( $scene == all || -n $drag_target || ( $global_drag == 1 && ( $scene == nonempty || $scene == connected ) ) || ( $fullscreen == 1 && $scene == manual-intent ) || $save_ack == 1 || $copy_feedback == 1 || $staging_order == 1 || $dialog_focus == 1 ) && $preview == 0 ]] || usage
    if [[ $draft_consumer == 1 ]]; then
        scenes=(draft-consumer)
        prefix=portal-draft-consumer
        # Load the current test supervisor against the selected runtime, not source-tree node_modules.
        extra=(--cap-drop ALL --dir /mnt/consumer-host
               --ro-bind "$here/../../../gxde-aios-plugins/test" /mnt/consumer-host/test
               --symlink /mnt/runtime/scripts /mnt/consumer-host/scripts
               --symlink /mnt/runtime/node_modules /mnt/consumer-host/node_modules)
    elif [[ $dialog_focus == 1 ]]; then
        install_root=$(dirname "$(dirname "$app")")
        [[ -d $install_root/share && $app == "$install_root/bin/"* ]] || usage
        extra=(--cap-drop ALL --ro-bind "$install_root" /mnt/installation
               --setenv W3_APP "/mnt/installation/bin/$(basename "$app")")
        case $scene in
            close) scenes=(dialog-focus-close) ;;
            wm-close) scenes=(dialog-focus-wm-close) ;;
            all) scenes=(dialog-focus-close dialog-focus-wm-close) ;;
            *) usage ;;
        esac
        prefix=portal-dialog-focus
    elif [[ -n $result_scheme || -n $frame_scene ]]; then
        install_root=$(dirname "$(dirname "$app")")
        [[ -d $install_root/share && $app == "$install_root/bin/"* ]] || usage
        extra=(--cap-drop ALL --ro-bind "$install_root" /mnt/installation
               --setenv W3_APP "/mnt/installation/bin/$(basename "$app")")
        if [[ -n $frame_scene ]]; then
            scenes=("$frame_suite-$frame_scene")
            prefix="portal-${scenes[0]}"
            if [[ $frame_scene == roomy ]]; then scale=1.5; elif [[ $frame_scene == narrow ]]; then scale=2; fi
        else
            prefix="portal-result-surface-$result_scheme"
            scenes=("result-surface-$result_scheme")
        fi
    elif [[ $global_drag == 1 ]]; then
        extra=(--cap-drop ALL)
        scenes=(global-drag)
        prefix=portal-global-drag
        if [[ $scene == nonempty || $scene == connected ]]; then
            install_root=$(dirname "$(dirname "$app")")
            [[ -d $install_root/share && $app == "$install_root/bin/"* ]] || usage
            extra+=(--ro-bind "$install_root" /mnt/installation --setenv W3_APP "/mnt/installation/bin/$(basename "$app")")
            scenes=("global-drag-$scene")
            prefix="portal-global-drag-$scene"
        fi
    elif [[ $fullscreen == 1 ]]; then
        extra=(--cap-drop ALL --setenv W5_FULLSCREEN 1)
        prefix=portal-fullscreen
        if [[ $scene == manual-intent ]]; then
            install_root=$(dirname "$(dirname "$app")")
            [[ -d $install_root/share && $app == "$install_root/bin/"* ]] || usage
            extra+=(--ro-bind "$install_root" /mnt/installation --setenv W3_APP "/mnt/installation/bin/$(basename "$app")")
            scenes=(manual-intent); prefix=portal-fullscreen-manual-intent
        fi
    elif [[ $media_services == 1 || $voice_bundle == 1 ]]; then
        install_root=$(dirname "$(dirname "$app")")
        [[ -d $install_root/share && $app == "$install_root/bin/"* ]] || usage
        extra=(--cap-drop ALL --ro-bind "$install_root" /mnt/installation
               --setenv W3_APP "/mnt/installation/bin/$(basename "$app")" --setenv W7_MEDIA_LOCALE "$locale")
        if [[ $voice_bundle == 1 ]]; then
            [[ -f $runtime/scripts/start-host.mjs && -f $runtime/gxde-host-runtime.json ]] || usage
            extra+=(--ro-bind "$runtime" /mnt/installation/libexec/gxde-aios/host)
            scenes=(voice-bundle)
        else
            scenes=(media-services)
        fi
        prefix=portal-${scenes[0]}
    elif [[ $audio == 1 ]]; then
        extra=(--cap-drop ALL)
        scenes=(audio-details)
        prefix=portal-audio-details
    elif [[ $confirm_keys == 1 ]]; then
        extra=(--cap-drop ALL)
        scenes=(confirm-keys)
        prefix=portal-confirm-keys
    elif [[ $cancel_download == 1 ]]; then
        extra=(--cap-drop ALL)
        scenes=(cancel-download)
        prefix=portal-cancel-download
    elif [[ $copy_feedback == 1 ]]; then
        install_root=$(dirname "$(dirname "$app")")
        [[ -d $install_root/share && $app == "$install_root/bin/"* ]] || usage
        extra=(--cap-drop ALL --ro-bind "$install_root" /mnt/installation
               --setenv W3_APP "/mnt/installation/bin/$(basename "$app")" --setenv W7_SAVE_LOCALE "$locale")
        case $scene in
            reset|reconcile) scenes=("copy-feedback-$scene") ;;
            all) scenes=(copy-feedback-reset copy-feedback-reconcile) ;;
            *) usage ;;
        esac
        prefix=portal-copy-feedback
    elif [[ $save_ack == 1 ]]; then
        extra=(--cap-drop ALL --setenv W7_SAVE_LOCALE "$locale")
        scenes=(save-ack-text-normal save-ack-text-local save-ack-text-refused save-ack-text-lost
                save-ack-result-normal save-ack-result-local save-ack-result-refused save-ack-result-lost)
        if [[ $scene != all ]]; then
            [[ $scene =~ ^(text|result)-(normal|local|refused|lost)$ ]] || usage
            scenes=("save-ack-$scene")
        fi
        prefix=portal-save-ack
    elif [[ -n $wl_seat ]]; then
        [[ -f $wl_seat && -x $wl_seat && -f $wl_receiver && -x $wl_receiver ]] || usage
        extra=(--cap-drop ALL --ro-bind "$wl_seat" /mnt/wl-seat --ro-bind "$wl_receiver" /mnt/wl-receiver)
        scenes=(wayland-drop)
        prefix=portal-wayland-drop
    elif [[ -n $drag_target ]]; then
        [[ -f $drag_target && -x $drag_target ]] || usage
        extra=(--cap-drop ALL --ro-bind "$drag_target" /mnt/drag-target)
        case $scene in
            all) scenes=(drag-consume) ;;
            text|image) scenes=("drag-consume-$scene") ;;
            *) usage ;;
        esac
        prefix=portal-drag-consume
    elif [[ $staging_order == 1 ]]; then
        extra=(--cap-drop ALL)
        case $scene in
            order) scenes=(staging-order) ;;
            concurrent) scenes=(staging-order-concurrent) ;;
            all) scenes=(staging-order staging-order-concurrent) ;;
            *) usage ;;
        esac
        prefix=portal-staging-order
    elif [[ $remove_ack == 1 ]]; then
        extra=(--cap-drop ALL)
        scenes=(remove-ack-normal remove-ack-lost)
        prefix=portal-remove-ack
    fi
fi
if [[ -n $sdk ]]; then
    # Preserve the sandbox's clean environment. Only the supplied installed SDK is visible.
    qml_roots=()
    for path in "$sdk/qml" "$sdk/lib/qt6/qml" "$sdk"/lib/*/qt6/qml; do
        [[ ! -f $path/QtQuick/Controls/Gxde/qmldir ]] || qml_roots+=("$path")
    done
    [[ ${#qml_roots[@]} == 1 && -d $sdk/lib ]] || usage
    extra+=(--ro-bind "$sdk" /mnt/gxtk7 --setenv LD_LIBRARY_PATH /mnt/gxtk7/lib
            --setenv QML_IMPORT_PATH "/mnt/gxtk7/${qml_roots[0]#"$sdk"/}")
fi
if [[ -n $plugins_source ]]; then
    [[ -f $plugins_source/packages/portal/test/portal-window-single-writer-host.mjs ]] || usage
    extra+=(--ro-bind "$plugins_source" /mnt/source/gxde-aios-plugins)
fi
for tool in bwrap dbus-run-session dbus-daemon Xvfb openbox xdotool xdpyinfo xwininfo xprop timeout; do command -v "$tool" >/dev/null; done
if (( remove_ack || cancel_download || confirm_keys || save_ack || copy_feedback || staging_order || global_drag || dialog_focus )) || [[ -n $drag_target || -n $wl_seat || -n $result_scheme || -n $frame_scene ]]; then
    for tool in xvfb-run xauth; do command -v "$tool" >/dev/null; done
fi
source_root=$(cd "$here/../../.." && pwd -P)
output=$(mktemp -d "$artifacts/$prefix-XXXXXXXX")
printf '%s\n' "$output"
overall=0
report_test=portal_save_ack_x11
if [[ $copy_feedback == 1 ]]; then report_test=portal_copy_feedback_x11; fi
for current in "${scenes[@]}"; do
    destination=$output
    if [[ $geometry == 1 || $remove_ack == 1 || $save_ack == 1 || $copy_feedback == 1 || $staging_order == 1 || $dialog_focus == 1 ]]; then destination=$output/$current; mkdir -m 700 "$destination"; fi
    if [[ $current == voice-bundle ]]; then
        ffmpeg -nostdin -loglevel error -f lavfi -i color=c=teal:s=64x48:r=10 -f lavfi -i sine=frequency=440 \
            -t 0.3 -c:v mpeg4 -c:a aac -threads 1 "$destination/sample.mp4"
        ffprobe -v error -show_entries stream=codec_type,codec_name,duration -of json "$destination/sample.mp4" >"$destination/video-probe.json"
    fi
    set +e
    bwrap --die-with-parent --new-session --unshare-all --unshare-user --clearenv \
        --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
        --ro-bind /etc /etc --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --tmpfs /mnt \
        --ro-bind "$source_root" /mnt/source --ro-bind "$runtime" /mnt/runtime \
        --ro-bind "$(dirname "$app")" /mnt/qt --ro-bind "$(dirname "$source")" /mnt/helpers \
        --bind "$destination" /mnt/evidence --dir /mnt/profile --dir /mnt/tmp --chdir /mnt/profile \
        --setenv PATH /mnt/runtime/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
        --setenv HOME /mnt/profile/home --setenv USERPROFILE /mnt/profile/home \
        --setenv M9_LANE /mnt --setenv M9_TEST_HOME /mnt/profile/home \
        --setenv DSH_HOME /mnt/profile/dsh --setenv DSH_AGENTS_HOME /mnt/profile/agents --setenv TMPDIR /mnt/tmp \
        --setenv XDG_RUNTIME_DIR /mnt/profile/run --setenv XDG_CONFIG_HOME /mnt/profile/config \
        --setenv XDG_CACHE_HOME /mnt/profile/cache --setenv XDG_STATE_HOME /mnt/profile/state --setenv XDG_DATA_HOME /mnt/profile/data \
        --setenv W3_APP "/mnt/qt/$(basename "$app")" --setenv W3_CLIPBOARD "/mnt/helpers/$(basename "$source")" \
        --setenv GXDE_DSH_NODE /mnt/runtime/node_modules/node/bin/node \
        --setenv GXDE_DSH_CLI /mnt/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js \
        --setenv W3_OUTER_USER "$(readlink /proc/self/ns/user)" --setenv W3_OUTER_NET "$(readlink /proc/self/ns/net)" \
        --setenv W3_OUTER_MNT "$(readlink /proc/self/ns/mnt)" --setenv W3_OUTER_PID "$(readlink /proc/self/ns/pid)" \
        --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR "$scale" --setenv QT_FONT_DPI 96 \
        --setenv QT_SCALE_FACTOR_ROUNDING_POLICY PassThrough \
        --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv QT_ACCESSIBILITY 1 \
        --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv GTK_USE_PORTAL 0 --setenv NO_PROXY localhost,127.0.0.1 \
        --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-w3-system-bus --setenv DSH_TELEMETRY_DISABLED 1 \
        --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1 \
        --setenv W7_GEOMETRY "$geometry" --setenv W7_PORTAL_SCENE "$current" --setenv W7_PREVIEW "$preview" \
        "${extra[@]}" -- /bin/bash /mnt/source/gxde-aios-desktop/tests/portal_single_writer/run-isolated.sh --inside \
        >"$destination/launcher.stdout" 2>"$destination/launcher.stderr"
    code=$?
    set -e
    printf '%d\n' "$code" >"$destination/launcher.exit"
    printf 'Portal %s: exit=%d evidence=%s\n' "$current" "$code" "$destination"
    if [[ ( $save_ack == 1 || $copy_feedback == 1 ) && ! -f $destination/result.json ]]; then
        /usr/bin/python3 -B - "$destination" "$current" "$code" "$report_test" <<'PY'
import json, pathlib, sys
directory, scene, code = pathlib.Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
(directory / 'result.json').write_text(json.dumps({
    'test': sys.argv[4], 'scene': scene, 'status': 'failed', 'launcherExitCode': code,
    'error': {'type': 'LauncherFailure', 'message': 'Launcher exited before the witness wrote result.json'},
}, indent=2) + '\n')
PY
        if (( code == 0 )); then overall=1; fi
    fi
    if (( code > overall )); then overall=$code; fi
done
if [[ $save_ack == 1 || $copy_feedback == 1 ]]; then
    /usr/bin/python3 -B - "$output" "$overall" "$report_test" "${scenes[@]}" <<'PY'
import json, pathlib, sys
root, code = pathlib.Path(sys.argv[1]), int(sys.argv[2])
rows = []
for scene in sys.argv[4:]:
    report = json.loads((root / scene / 'result.json').read_text())
    rows.append({'scene': scene, 'status': report['status'],
                 'launcherExitCode': int((root / scene / 'launcher.exit').read_text()),
                 'result': scene + '/result.json'})
(root / 'result.json').write_text(json.dumps({
    'test': sys.argv[3], 'status': 'passed' if code == 0 and all(row['status'] == 'passed' for row in rows) else 'failed',
    'launcherExitCode': code, 'scenes': rows,
}, indent=2) + '\n')
PY
fi
if [[ $geometry == 1 && $scene == all ]]; then
    set +e
    /usr/bin/python3 -B "$here/compare_scenes.py" "$output"
    code=$?
    set -e
    if (( code > overall )); then overall=$code; fi
fi
exit "$overall"
