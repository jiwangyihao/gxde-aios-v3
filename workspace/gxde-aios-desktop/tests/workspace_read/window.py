#!/usr/bin/python3
"""Exercise the shipped Qt read card, not a substitute file browser."""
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
from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, require, stop
from distribution_x11 import inside, visible_window, window_area

APP = Path('/app/desktop')
OUT = Path('/mnt/run')
PROFILE = OUT / 'profile'


def phase(name, ui, stack):
    cold = name == 'cold'
    rd, wr = os.pipe()
    stack.callback(os.close, rd)
    env = dict(os.environ, HOME=str(PROFILE), USERPROFILE=str(PROFILE), DSH_HOME=str(PROFILE / 'dsh'),
               DSH_AGENTS_HOME=str(PROFILE / 'agents'), READ_PIPE=str(wr))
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
    result = {'host': host.pid, 'qt': app.pid, 'sessions': [p['sessionId'] for p in ready['cases']],
              'apiControls': ready['controls'], 'checks': {}}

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


    def card_fields():
        nodes = ui.nodes()
        fields = {}
        for label in ('输入', '结果'):
            matches = [n for n in nodes if n.name == label and n.text and n.text != label]
            if not matches:
                return None
            require(len(matches) == 1, 'Details from more than one tool card')
            fields[label] = json.loads(matches[0].text.replace('\u2029', '\n'))
        return fields

    def visit(index, send):
        plan = ready['cases'][index]
        click(main, ui.find('打开会话：' + plan['title'], action=True).rect)
        ui.find('当前会话：' + plan['title'])
        if send:
            draft = ui.find('消息草稿')
            require(not draft.text, 'Unexpected draft')
            click(main, draft.rect)
            check(main)
            _run('xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', plan['prompt'])
            ui.wait('read prompt in composer', lambda: ui.find('消息草稿').text == plan['prompt'])
            click(main, ui.find('发送', action=True).rect)
        ui.wait('completed read turn', lambda: any((n.text or n.name).strip() == ready['answer'] for n in ui.nodes()))
        require(not ui.find('消息草稿').text, 'Draft was not acknowledged')
        click(main, ui.find('查看工具输入与结果', action=True).rect)
        ui.find('收起工具输入与结果')
        fields = ui.wait('rendered tool input and result', card_fields)
        actual = ask(str(index))
        require(fields['输入'] == plan['args'], 'Wrong scoped tool arguments')
        require(fields['结果'] == actual['row']['content'], 'Card did not display the committed tool result')
        text = fields['结果'][0]['text']
        if 'text' in plan:
            require(plan['text'] in text and ready['cases'][1 - index]['text'] not in text, 'Cross-workspace content')
        else:
            require('outside the session workspace' in text.lower() and 'OUTSIDE_CONTENT_' not in text,
                    'Ordinary file outside the session was not refused')
        check(main)
        tag = plan['tag']
        ImageGrab.grab(bbox=window_area(main), xdisplay=os.environ['DISPLAY']).save(OUT / f'{name}-{tag}.png')
        result['checks'][tag] = {'input': fields['输入'], **actual}
        click(main, ui.find('收起工具输入与结果', action=True).rect)
        ui.find('查看工具输入与结果')

    for index in ((2, 1, 0) if cold else (0, 1, 2)):
        visit(index, not cold)
    check(main)
    ui.open_desktop_route('桌面菜单', '退出')
    require(app.wait(12) == 0 and host.poll() is None, 'Qt exit with live Host')
    result['final'] = ask('complete')
    host.stdin.close()
    require(host.wait(15) == 0, 'Host exit')
    result['exits'] = {'qt': app.returncode, 'host': host.returncode}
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
        require(hot['final']['files'] == cold['final']['files'], 'Originals changed on cold open')
    print('PASS: two same-name reads and ordinary out-of-scope refusal; no cold prompt, model or tool replay')


if __name__ == '__main__':
    main()
