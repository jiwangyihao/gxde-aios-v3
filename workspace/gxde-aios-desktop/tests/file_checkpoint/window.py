#!/usr/bin/python3
"""Hot and cold installed Qt sessions; only the visible panel initiates restores."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import select
import socket
import subprocess as sp
import sys
from urllib.parse import urlsplit

from PIL import ImageGrab

sys.path.insert(0, '/tests')
from attachments.desktop import _CHECKED, _Desktop, _private_environment, _run
from attachments.verify import boot_display, require, stop
from distribution_x11 import inside, visible_window, window_area

APP = Path('/app/desktop')
OUT = Path('/mnt/run')
PROFILE = OUT / 'profile'
FOCUSED = 1 << 12
RESTORE = '恢复此文件'
LIMIT = '每次只恢复所选的小型 UTF-8 文件的内容。其他文件、工作区外的效果和会话历史会保留。'


def phase(name, ui, stack):
    cold = name == 'cold'
    rd, wr = os.pipe()
    stack.callback(os.close, rd)
    env = dict(os.environ, HOME=str(PROFILE), USERPROFILE=str(PROFILE), DSH_HOME=str(PROFILE / 'dsh'),
               DSH_AGENTS_HOME=str(PROFILE / 'agents'), F145_PIPE=str(wr))
    for key in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS', 'QML_IMPORT_PATH', 'LD_LIBRARY_PATH'):
        env.pop(key, None)
    try:
        host = sp.Popen(['node', '/mnt/plugins/test/host.mjs', name], env=env, cwd=PROFILE,
                        pass_fds=(wr,), stdin=sp.PIPE, stdout=sp.DEVNULL)
    finally:
        os.close(wr)
    stack.callback(stop, host)
    stream = stack.enter_context(os.fdopen(rd, 'rb', buffering=0, closefd=False))

    def ask(command=None):
        if command:
            host.stdin.write((command + '\n').encode())
            host.stdin.flush()
        require(select.select([rd], [], [], 25)[0], 'Timed out waiting for installed Host')
        line = stream.readline(65536)
        require(line.endswith(b'\n'), 'Host closed the observation pipe')
        return json.loads(line)

    ready = ask()
    link = ready.pop('launchUrl')
    address = urlsplit(link)
    require(address.scheme == 'http' and address.hostname == '127.0.0.1' and address.port, 'Not private loopback')
    app = ui.main = sp.Popen([APP, '--chat'], cwd='/work', stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                             env=dict(ui.env, GXDE_DSH_LAUNCH_URL=link, USERPROFILE=str(ui.home),
                                      DSH_HOME=str(ui.home / 'dsh'), DSH_AGENTS_HOME=str(ui.home / 'agents')))
    stack.callback(stop, app)
    result = {'host': host.pid, 'qt': app.pid, 'sessions': ready['session'], 'checks': {}}

    def check(xid):
        require(app.poll() is None and host.poll() is None and _run('xdotool', 'getactivewindow') == xid
                and int(_run('xdotool', 'getwindowpid', xid)) == app.pid, 'Target is not the owned foreground window')

    def active(title):
        xid = visible_window(ui, title)
        return xid if xid and _run('xdotool', 'getactivewindow') == xid else None

    def click(xid, rect):
        check(xid)
        require(inside(rect, window_area(xid)), 'Control outside active window')
        x, y, w, h = rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', 1, 'mousemove', 5, 5)

    main = ui.wait('chat', lambda: active('小埃同学'))
    require(Path('/proc', str(app.pid), 'exe').samefile(APP), 'Wrong installed executable')

    def select_session(index):
        title = ready['titles'][index]
        click(main, ui.find('打开会话：' + title, action=True).rect)
        ui.find('当前会话：' + title)

    select_session(0 if cold else 1)
    check(main)
    ui.key('ctrl+comma')
    settings = ui.wait('settings', lambda: active('工作台设置'))
    section = ui.wait('extension section', lambda: next((n for n in ui.accessibility.nodes(app.pid, role='list item')
                      if n.name == '社区扩展' and n.visible and n.enabled and inside(n.rect, window_area(settings))), None))
    click(settings, section.rect)

    def switch():
        return next((n for n in ui.accessibility.nodes(app.pid, role='check box')
                     if n.name in ('Workspace', '工作区') and n.enabled), None)

    if not ui.wait('Workspace switch', switch).states & _CHECKED:
        for _ in range(80):
            check(settings)
            control = switch()
            if control and control.states & FOCUSED:
                ui.key('space')
                break
            ui.key('Tab')
        ui.wait('Workspace enabled', lambda: (n := switch()) and n.states & _CHECKED)
    ui.key('Escape')
    ui.wait('settings closed', lambda: active('小埃同学') == main)

    def entry():
        bounds = window_area(main)
        return next((n for n in ui.nodes() if n.name == '恢复工作区文件' and n.enabled and 'Action' in n.interfaces
                     and inside(n.rect, bounds) and n.rect[0] < (bounds[0] + bounds[2]) // 2), None)

    def open_panel(index):
        if not entry():
            check(main)
            ui.open_desktop_route('更多操作', '桌面扩展')
        click(main, ui.wait('checkpoint route', entry).rect)
        xid = ui.wait('checkpoint panel', lambda: active('扩展'))
        ui.wait('correct session view', lambda: view(index, 0))
        return xid

    def view(index, count):
        views = ask('wire')['views']
        return len(views) > count and views[-1] == {'session': ready['session'][index], 'status': 200}

    def nodes(label):
        bounds = window_area(panel)
        return [n for n in ui.nodes() if n.name == label and inside(n.rect, bounds)]

    def button(label):
        rects = {n.rect for n in nodes(label) if n.enabled and 'Action' in n.interfaces}
        if not rects:
            return None
        # A style can expose both an action and its inner content; only their overlap is a safe hit.
        x = max(r[0] for r in rects)
        y = max(r[1] for r in rects)
        width = min(r[0] + r[2] for r in rects) - x
        height = min(r[1] + r[3] for r in rects) - y
        require(min(width, height) > 0, 'Ambiguous panel action')
        return x, y, width, height

    def frame(tag, labels, actionable=False):
        check(panel)
        for label in [LIMIT, *labels]:
            ui.wait(tag + ': ' + label, lambda: nodes(label))
        require(bool(button(RESTORE)) == actionable, 'Wrong restore availability: ' + tag)
        ImageGrab.grab(bbox=window_area(panel), xdisplay=os.environ['DISPLAY']).save(OUT / f'{name}-{tag}.png')
        check(panel)

    def invoke(index):
        prior = ask('wire')
        click(panel, ui.wait('restore button', lambda: button(RESTORE)))
        ui.wait('one settled invocation', lambda: len((rows := ask('wire')['actions'])) == len(prior['actions']) + 1
                and rows[-1]['status'] == 200 and rows[-1]['index'] == index)
        ui.wait('automatic refresh', lambda: view(index, len(prior['views'])))

    def close_panel():
        check(panel)
        ui.key('Escape')
        ui.wait('return to chat', lambda: active('小埃同学') == main)

    checks = result['checks']
    if not cold:
        panel = open_panel(1)
        frame('preview-B', ready['labels'][1], True)
        checks['edit'] = ask('edit')
        invoke(1)
        frame('stale-B', ['文件或检查点已更新。已保留较新的内容，请重新查看。'])
        checks['stale'] = ask('stale')
        close_panel()
        select_session(0)
    panel = open_panel(0)
    final = '此会话当前没有可用的本机文件检查点。' if cold else '已恢复文件 "note.txt"'
    if not cold:
        frame('preview-A', ready['labels'][0], True)
        invoke(0)
    frame('result', [final])
    checks['result'] = ask('cold' if cold else 'restored')
    count = len(ask('wire')['views'])
    click(panel, ui.wait('refresh', lambda: button('刷新扩展')))
    ui.wait('manual refresh', lambda: view(0, count))
    ui.wait('reload complete', lambda: button('刷新扩展'))
    frame('refreshed', [final])
    checks['refresh'] = ask('refresh')
    close_panel()
    check(main)
    ui.open_desktop_route('桌面菜单', '退出')
    require(app.wait(12) == 0, 'Qt failed to exit normally')
    checks['complete'] = ask('complete')
    host.stdin.close()
    require(host.wait(15) == 0, 'Host failed to exit normally')
    return result


def main():
    require(os.getuid() == 1000 and {name for _, name in socket.if_nameindex()} == {'lo'}, 'Not isolated')
    require(not os.getenv('DISPLAY') and not os.getenv('WAYLAND_DISPLAY') and not Path('/dev/input').exists(), 'Shared seat')
    for ns in ('net', 'pid', 'mnt'):
        require(os.readlink('/proc/self/ns/' + ns) != os.environ['OUTER_' + ns.upper()], 'Shared namespace')
    with ExitStack() as stack:
        display = Path('/work/display')
        display.mkdir(mode=0o700)
        boot_display(stack, display, isolated_socket_dir=True, screen_size=(1600, 1000))
        registry = sp.Popen(['/usr/libexec/at-spi2-registryd'], stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                            env=dict(os.environ, DBUS_SESSION_BUS_ADDRESS=os.environ['AT_SPI_BUS_ADDRESS']))
        stack.callback(stop, registry)
        work = Path('/work/desktop')
        work.mkdir(mode=0o700)
        _private_environment(work)
        ui = _Desktop(APP, APP, work, {}, {}, OUT)
        stack.callback(ui.close)
        phases = []
        for name in ('hot', 'cold'):
            with ExitStack() as cycle:
                result = phase(name, ui, cycle)
            (OUT / f'{name}.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
            phases.append(result)
        hot, cold = phases
        require(hot['host'] != cold['host'] and hot['qt'] != cold['qt'] and hot['sessions'] == cold['sessions'], 'Not cold')
    print('PASS: stale B preserved; A restored once; unchanged receipt and histories; refresh and cold open read-only')


if __name__ == '__main__':
    main()
