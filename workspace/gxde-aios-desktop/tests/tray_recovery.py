"""Changing real XEmbed managers on the installed-entrypoint driver's private display."""
from contextlib import ExitStack
import ctypes as C
from pathlib import Path
import re

from attachments.desktop import _run
from attachments.verify import require
from entrypoint_tray import embedded_icons
from installed_entrypoints_x11 import installed_processes, wait


class MapEvents:
    """Observe even a momentary remap of the hidden client, between snapshots."""
    def __init__(self, xid):
        self.lib = C.CDLL('libX11.so.6')
        display, window = C.c_void_p, C.c_ulong
        for name, result, arguments in (
                ('XOpenDisplay', display, [C.c_char_p]), ('XCloseDisplay', C.c_int, [display]),
                ('XSelectInput', C.c_int, [display, window, C.c_long]),
                ('XSync', C.c_int, [display, C.c_int]),
                ('XCheckTypedWindowEvent', C.c_int, [display, window, C.c_int, C.c_void_p])):
            fn = getattr(self.lib, name)
            fn.restype, fn.argtypes = result, arguments
        self.display, self.xid = self.lib.XOpenDisplay(None), int(xid)
        require(self.display, 'Cannot observe the private X display')
        self.lib.XSelectInput(self.display, self.xid, 1 << 17)  # StructureNotifyMask
        self.lib.XSync(self.display, 0)

    def maps(self):
        self.lib.XSync(self.display, 0)
        event, count = (C.c_long * 24)(), 0  # XEvent
        while self.lib.XCheckTypedWindowEvent(self.display, self.xid, 19, C.byref(event)):  # MapNotify
            count += 1
        return count

    def close(self):
        self.lib.XCloseDisplay(self.display)


class TrayRecovery:
    def __init__(self, args, root, stack, stages, boot, owner):
        self.args, self.root, self.stack, self.stages = args, root, stack, stages
        self.boot, self.owner = boot, owner
        self.late = args.tray_recovery == 'late'
        self.manager = None
        require(not owner()[1], 'Expected a fresh display without a tray manager')
        if not self.late:
            self.start(before_application=True)

    def start(self, before_application=False):
        require(not self.owner()[1], 'Cannot start over an existing manager')
        self.lifetime = self.stack.enter_context(ExitStack())
        self.manager = self.boot(self.lifetime, self.args, self.root, before_application=before_application)
        self.stages.append({'stage': 'manager-registered', **self.manager})

    def stop(self):
        previous = self.manager
        self.lifetime.close()  # Only the specific process this driver started.
        wait('XEmbed selection released', lambda: not self.owner()[1])
        self.manager = None
        self.stages.append({'stage': 'manager-removed', 'pid': previous['pid'], 'selectionOwner': 0})

    def icons(self, ui):
        expected = 2 if self.late else 1  # Late scenario explicitly opened the separate Todo entry.
        stage = {'stage': 'docked-icons', 'expected': expected, 'primary': dict(ui.identity)}
        self.stages.append(stage)
        def observed():
            xid = self.manager['selectionOwnerXid']
            require(hex(self.owner()[1]) == xid, 'Unexpected tray owner replacement')
            icons = embedded_icons(xid)
            stage['icons'] = icons
            return len(icons) == expected and all(icon['pid'] == ui.pid and icon['map_state'] == 'IsViewable'
                and len(icon['xembed_info']) == 2 and icon['xembed_info'][1] & 1 for icon in icons)
        wait('exactly the requested mapped XEmbed icons on this manager', observed, timeout=4)
        require(installed_processes(ui.app) == {ui.pid: ui.identity}, 'Tray changed the primary process set')

    def before_close(self, ui):
        if self.late:
            require(not self.owner()[1], 'Tray arrived before the installed cold launch')
            todo = ui.launch('todo')['window']['xid']
            _run('xdotool', 'windowactivate', '--sync', todo, 'key', '--clearmodifiers', 'Escape')
            wait('explicit Todo hide', lambda: not ui.windows('todo'))
            self.stages.append({'stage': 'chat-and-todo-before-manager', 'selectionOwner': 0, 'todoXid': todo})
            _run('xdotool', 'windowactivate', '--sync', ui.window('chat')['xid'])
            ui.click('DSH 已连接')
            x, y, width, height = ui.find('引擎连接').rect
            _run('xdotool', 'mousemove', x + width // 2, y + height + 80,
                 'click', '--repeat', 12, '5')
            unavailable = '无系统托盘，可用命令行唤醒工作台、传送门和待办窗'
            ui.labels(unavailable)
            self.start()
            ui.labels('系统托盘可用')
            self.stages.append({'stage': 'open-settings-refreshed', 'before': unavailable, 'after': '系统托盘可用'})
            # Registering a dock can change keyboard focus. Click the dialog's actual standard button.
            def close_button():
                buttons = [node for node in ui.nodes() if node.enabled and 'Action' in node.interfaces
                           and node.name.replace('&', '').split('(')[0].strip() in ('关闭', 'Close')]
                require(len(buttons) <= 1, 'Ambiguous settings Close button')
                return buttons[0] if buttons else None
            x, y, width, height = wait('settings Close button', close_button).rect
            _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
            wait('settings dismissed', lambda: not any(node.name == 'DSH 启动链接' for node in ui.nodes()))
        self.icons(ui)

    def while_hidden(self, ui, xid):
        events = MapEvents(xid)
        try:
            def hidden(stage):
                mapped = events.maps()
                self.stages.append({'stage': stage, 'chatXid': xid, 'chatMapEvents': mapped,
                                    'selectionOwner': hex(self.owner()[1])})
                require(not mapped and 'Map State: IsUnMapped' in _run('xwininfo', '-id', xid)
                        and not any(ui.windows(kind) for kind in ('chat', 'todo', 'portal')),
                        'A manager transition showed a user window')
                require(installed_processes(ui.app) == {ui.pid: ui.identity}, 'Hidden primary replaced or duplicated')
            self.stop()
            hidden('hidden-without-manager')
            self.start()
            self.icons(ui)
            hidden('hidden-after-registration')
            self.stop()
            hidden('awaiting-ownerless-menu-activation')
        finally:
            events.close()

    def close_without_manager(self, ui, xid):
        require(not self.owner()[1] and not ui.windows('todo') and not ui.windows('portal'),
                'Expected chat to be the last visible window with no manager')
        _run('xdotool', 'windowactivate', '--sync', xid)
        require(int(_run('xdotool', 'getactivewindow')) == int(xid), 'Wrong last window')
        _run('xdotool', 'key', '--clearmodifiers', 'alt+F4')
        stage = {'stage': 'ownerless-last-WM-close', 'selectionOwner': 0, 'pid': ui.pid}
        self.stages.append(stage)
        def exited():
            live = installed_processes(ui.app)
            stage['remainingInstalledPids'] = sorted(live)
            return not live
        wait('ownerless last window exits without supervisor teardown', exited, timeout=4)
        trace = Path(str(ui.traces[0]) + '.' + str(ui.pid))
        wait('normal installed primary exit_group(0)', lambda: re.search(r'^exit_group\(0\)', trace.read_text(), re.M))
        stage['exitCode'] = 0
        ui.identity = None
