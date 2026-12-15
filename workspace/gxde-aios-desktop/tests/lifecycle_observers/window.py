#!/usr/bin/python3
"""Four real sends through an installed Qt chat, with a private loopback model."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
from urllib.parse import urlsplit

from PIL import ImageGrab

sys.path.insert(0, '/tests')
from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require, stop
from distribution_x11 import inside, visible_window, window_area

APP = Path('/app/desktop')
ROOT = Path('/work')
OUT = Path('/mnt/run')
PROFILE = OUT / 'profile'


def exercise(stack):
    require(os.getuid() == 1000 and {name for _, name in socket.if_nameindex()} == {'lo'}, 'Not isolated')
    require(not os.getenv('DISPLAY') and not os.getenv('WAYLAND_DISPLAY') and not Path('/dev/input').exists(), 'Shared seat')
    for ns in ('net', 'pid', 'mnt'):
        require(os.readlink('/proc/self/ns/' + ns) != os.environ['OUTER_' + ns.upper()], 'Shared namespace')
    display = ROOT / 'display'
    display.mkdir(mode=0o700)
    boot_display(stack, display, isolated_socket_dir=True, screen_size=(1600, 1000))
    _private_environment(display)
    registry = sp.Popen(['/usr/libexec/at-spi2-registryd'], stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                        env=dict(os.environ, DBUS_SESSION_BUS_ADDRESS=os.environ['AT_SPI_BUS_ADDRESS']))
    stack.callback(stop, registry)
    rd, wr = os.pipe()
    stack.callback(os.close, rd)
    env = dict(os.environ, HOME=str(PROFILE), USERPROFILE=str(PROFILE), DSH_HOME=str(PROFILE / 'dsh'),
               DSH_AGENTS_HOME=str(PROFILE / 'agents'), OBSERVER_PIPE=str(wr))
    for key in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS', 'QML_IMPORT_PATH', 'LD_LIBRARY_PATH'):
        env.pop(key, None)
    try:
        host = sp.Popen(['node', '/mnt/plugins/test/host.mjs'], env=env, cwd=PROFILE,
                        pass_fds=(wr,), stdin=sp.PIPE, stdout=sp.DEVNULL)
    finally:
        os.close(wr)
    stack.callback(stop, host)
    ready = json.loads(line(rd, 25))
    link = ready.pop('launchUrl')
    address = urlsplit(link)
    require(address.scheme == 'http' and address.hostname == '127.0.0.1' and address.port, 'Not loopback')
    ui = _Desktop(APP, APP, ROOT, {}, {}, OUT)
    stack.callback(ui.close)
    ui.main = app = sp.Popen([APP, '--chat'], cwd=ROOT, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                              env=dict(ui.env, GXDE_DSH_LAUNCH_URL=link, USERPROFILE=str(ui.home),
                                       DSH_HOME=str(ui.home / 'dsh'), DSH_AGENTS_HOME=str(ui.home / 'agents')))
    main = ui.wait('chat window', lambda: visible_window(ui, '小埃同学'))
    require(Path('/proc', str(app.pid), 'exe').samefile(APP), 'Unexpected desktop executable')
    title = ready['title']

    def check():
        require(host.poll() is None and app.poll() is None and _run('xdotool', 'getactivewindow') == main
                and int(_run('xdotool', 'getwindowpid', main)) == app.pid, 'Lost owned chat window')

    def inspect(command):
        host.stdin.write((command + '\n').encode())
        host.stdin.flush()
        return json.loads(line(rd, 12))

    def click(label, action=True):
        node = ui.find(label, action=action)
        check()
        require(node.enabled and inside(node.rect, window_area(main)), 'Unreachable control: ' + label)
        x, y, w, h = node.rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', 1, 'mousemove', 5, 5)

    def visible_reply(prompt):
        check()
        bounds = window_area(main)
        nodes = [node for node in ui.nodes() if inside(node.rect, bounds)]
        for node in nodes:
            require(not any(tag in (node.name + node.text) for tag in ('owned-sync-observer', 'owned-async-observer',
                        'session/event listener')), 'Native observer diagnostic leaked into the chat')
        draft = next((n for n in nodes if n.name == '消息草稿' and n.enabled and not n.text), None)
        question = next((n for n in nodes if (n.text or n.name).strip() == prompt), None)
        if not draft or not question or not any(n.name == '当前会话：' + title for n in nodes):
            return None
        # All replies have the same text. Never count an earlier turn's bubble.
        reply = next((n for n in nodes if (n.text or n.name).strip() == 'ok'
                      and question.rect[1] + question.rect[3] <= n.rect[1] < draft.rect[1]), None)
        if reply and not any(n.name == '停止' and n.enabled for n in nodes):
            return {'question': question.rect, 'reply': reply.rect, 'composer': draft.rect}

    click('打开会话：' + title)
    ui.find('当前会话：' + title)
    report = {'qt': app.pid, 'host': host.pid, 'turns': []}
    for number, prompt in enumerate(ready['prompts'], 1):
        click('消息草稿', False)
        check()
        _run('xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', prompt)
        ui.wait('typed prompt', lambda: any(n.name == '消息草稿' and n.text == prompt for n in ui.nodes()))
        click('发送')
        visible = ui.wait('visible question and answer ' + str(number), lambda: visible_reply(prompt))
        state = inspect('observe')
        require(state['prompts'] == state['models'] == number, 'Prompt or model request duplicated')
        require(state['pending'] == (number >= 3), 'Wrong pending observer state')
        report['turns'].append({'number': number, 'visible': visible, **state})
        check()
        ImageGrab.grab(bbox=window_area(main), xdisplay=os.environ['DISPLAY']).save(OUT / f'turn-{number}.png')
    require(len(report['turns']) == 4, 'Missing foreground turns')
    # Only now allow the held third observer to return; no timeout is synthesized.
    settled = inspect('release')
    require(not settled['pending'] and settled['history'] == report['turns'][-1]['history'], 'History changed at release')
    report['settled'] = settled
    check()
    ui.open_desktop_route('桌面菜单', '退出')
    require(app.wait(12) == 0 and host.poll() is None, 'Qt did not exit cleanly with the Host still running')
    host.stdin.close()
    require(host.wait(15) == 0, 'Unclean Host exit')
    report['exits'] = {'qt': app.returncode, 'host': host.returncode}
    (OUT / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
    print('PASS: four sends and completions; sync and async failures isolated; next turn completed with observer pending')


if __name__ == '__main__':
    with ExitStack() as cleanup:
        exercise(cleanup)
