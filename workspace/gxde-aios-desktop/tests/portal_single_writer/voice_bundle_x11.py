#!/usr/bin/env python3
"""Installed Portal after a cold start with the official voice input bundle selected."""
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path
import base64
import json
import os
import re
import socket
import subprocess as sp
import wave

from media_services_x11 import (Image, ImageGrab, Peer, PrivateBus, WindowAccessibility,
                                _CHECKED, _private_environment, _run, boot_display, require, until, w)

AUDIO, VIDEO, IMAGE = 'sample.wav', 'sample.mp4', 'sample.png'
UNAVAILABLE = re.compile(r'转写|转录|语音识别|[音声]频?转文|提取字幕|去除?背景|移除背景|抠图|'
                         r'transcri|speech.to.text|background|cutout|rembg', re.I)


def samples(report):
    wav = BytesIO()
    with wave.open(wav, 'wb') as audio:
        audio.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        audio.writeframes((b'\x00\x10' * 20 + b'\x00\xf0' * 20) * 120)
    video = (w.OUTPUT / VIDEO).read_bytes()
    streams = json.loads((w.OUTPUT / 'video-probe.json').read_bytes())['streams']
    require(video[4:8] == b'ftyp' and {s['codec_type'] for s in streams if float(s['duration']) > 0} == {'audio', 'video'},
            'Expected a generated MP4 with an audio track')
    png = BytesIO()
    tile = Image.new('RGBA', (36, 24), (0, 0, 0, 0))
    tile.paste((0, 128, 128, 255), (4, 4, 32, 20))
    tile.save(png, format='PNG')
    with Image.open(BytesIO(png.getvalue())) as image:
        alpha = image.getchannel('A').getextrema()
    require(alpha == (0, 255), 'Expected both transparent and opaque pixels')
    report.update(videoStreams=streams, pngAlpha=alpha)
    return {AUDIO: ('file', 'audio/wav', wav.getvalue()), VIDEO: ('file', 'video/mp4', video),
            IMAGE: ('image', 'image/png', png.getvalue())}


class InstalledPortal:
    def __init__(self, access, child):
        self.access, self.child = access, child

        def mapped():
            windows = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(child.pid),
                              '--name', '^' + re.escape(w.TITLE)], capture_output=True, timeout=3).stdout.split()
            require(len(windows) <= 1 and child.poll() is None, 'Ambiguous or closed Portal')
            return int(windows[0]) if windows else None

        self.xid = until('installed Portal', mapped)
        _run('xdotool', 'windowactivate', '--sync', self.xid, 'mousemove', '--window', self.xid, 12, 12)

    def nodes(self, role=None):
        return [n for n in self.access.in_window(self.child.pid, w.TITLE, role=role) if n.visible]

    def find(self, name, role='push button'):
        return until(name, lambda: next((n for n in self.nodes(role) if n.name == name), None))

    def active(self):
        require(self.child.poll() is None and int(_run('xdotool', 'getactivewindow')) == self.xid,
                'Input target is not the installed Portal')

    def click(self, name, role='check box'):
        button = self.find(name, role)
        self.active()
        require(button.enabled, 'Disabled input target: ' + name)
        x, y, width, height = button.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)

    def selected(self):
        return [n.name for n in self.nodes('check box') if n.name.startswith('选择 ') and n.states & _CHECKED]

    def thumbnail(self):
        x, y, width, height = self.find('预览 ' + IMAGE).rect
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY'], bbox=(x, y, x + width, y + height)) as sample:
            return (0, 128, 128) in sample.convert('RGB').getdata()

    def capture(self, name):
        self.active()
        geometry = dict(line.split('=', 1) for line in _run('xdotool', 'getwindowgeometry', '--shell', self.xid).splitlines())
        x, y, width, height = (int(geometry[k]) for k in ('X', 'Y', 'WIDTH', 'HEIGHT'))
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY'], bbox=(x, y, x + width, y + height)) as window:
            window.save(w.OUTPUT / (name + '.png'))
        for n in self.nodes():
            if n.enabled and 'Action' in n.interfaces:
                require(not UNAVAILABLE.search(n.name), 'Unexpected executable media action: ' + n.name)
        return [width, height]

    def menu(self):
        return {n.name: n.enabled for n in self.access.nodes(self.child.pid, role='menu item') if n.visible}

    def inspect(self, row):
        name = row['name']
        selection = '选择 ' + name
        self.click(selection)
        until('single selected file', lambda: self.selected() == [selection])
        local = {'复制原件', '复制名称', '复制文件路径'}
        drafts = {'请模型总结', '请模型翻译'}
        if name == IMAGE:
            local.update(['图片另存为', '用默认应用打开', '预览图片'])
            drafts = {'模型总结草稿', '模型翻译草稿', '模型提字草稿', '模型描述草稿'}
        else:
            local.add('用默认应用播放')
            if name == AUDIO:
                local.add('读取音频属性')
        row.update(local=sorted(local), modelDrafts=sorted(drafts))
        for state in ('collapsed', 'expanded'):
            if state == 'expanded':
                self.click('更多操作')
                require(self.find('收起操作', 'check box').states & _CHECKED, 'Drawer not expanded')
            expected = local | {'送入聊天', '问问小埃同学'}
            if state == 'expanded':
                expected |= drafts
            def ready():
                buttons = {n.name: n.enabled for n in self.nodes('push button')}
                return buttons if all(buttons.get(label) for label in expected) else None
            buttons = until(name + ' ' + state, ready)
            require(('读取音频属性' in buttons) == (name == AUDIO) and ('预览图片' in buttons) == (name == IMAGE),
                    'Stale media selection')
            if state == 'collapsed':
                require(drafts.isdisjoint(buttons), 'Unexpected draft in collapsed factory')
            row[state] = {'buttons': buttons, 'window': self.capture(name + '-' + state)}
        self.click('内容操作 ' + name, 'push button')
        until('row menu', lambda: '移除暂存记录' in self.menu())
        actions = row['menu'] = self.menu()
        expected = {'复制名称', '问小埃', '请模型总结', '请模型翻译', '移除暂存记录'}
        expected |= {'图片另存为', '请模型提取文字', '请模型描述图片'} if name == IMAGE else {'用默认应用播放'}
        require(all(actions.get(key) for key in expected), 'Missing selected file menu controls')
        require(not any(UNAVAILABLE.search(key) and enabled for key, enabled in actions.items()), 'Executable media in row menu')
        self.capture(name + '-menu')
        _run('xdotool', 'key', '--clearmodifiers', 'Escape')
        until('menu dismissed', lambda: not self.menu())
        require(self.selected() == [selection], 'Menu changed selection')
        self.click('收起操作')
        self.find('更多操作', 'check box')
        self.click(selection)
        until('selection cleared', lambda: not self.selected())


def run(report):
    require(os.environ.get('W7_PORTAL_SCENE') == 'voice-bundle' and Path(os.environ['HOME']) == w.PROFILE / 'home'
            and not any(k in os.environ for k in ('DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS')),
            'Use the private voice-bundle launcher')
    require(all(os.readlink('/proc/self/ns/' + ns) != os.environ['W3_OUTER_' + ns.upper()]
                for ns in ('user', 'net', 'mnt', 'pid')) and {n for _, n in socket.if_nameindex()} == {'lo'},
            'Refusing an inherited display or network namespace')
    app = Path(os.environ['W3_APP']).resolve(strict=True)
    runtime = app.parent.parent / 'libexec/gxde-aios/host'
    require(runtime.samefile('/mnt/runtime') and (runtime / 'gxde-host-runtime.json').is_file(), 'Wrong installed Host')
    data = samples(report)
    report.update(elfSha256=w.digest(app.read_bytes()), manifestSha256=w.digest((runtime / 'gxde-host-runtime.json').read_bytes()),
                  samples={name: {'bytes': len(b), 'sha256': w.digest(b), 'mime': mime} for name, (_, mime, b) in data.items()})
    (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
    with ExitStack() as stack:
        bus = PrivateBus(stack)
        boot_display(stack, w.PROFILE / 'x11', isolated_socket_dir=True)
        _private_environment(w.PROFILE)
        children = w.Children(report)
        stack.callback(children.cleanup)
        report['phase'] = 'enable-voice'
        setup = w.Host(children, 'present', 1, env=dict(os.environ, W7_PORTAL_SCENE='voice-bundle-enable'))
        setup.close()
        report.update(activation=setup.initial['activation'], activationExit=setup.child.returncode)
        report['phase'] = 'cold-open'
        host = w.Host(children, 'present', 2)
        stack.callback(host.close)
        runtime_info = host.initial['runtime']
        require(setup.child.pid != host.child.pid and setup.initial['runtime'] == runtime_info
                and runtime_info['hostEntrySha256'] == w.digest((runtime / 'scripts/start-host.mjs').read_bytes())
                and runtime_info['portalEntrySha256'] == w.digest((runtime / 'packages/portal/dist/index.js').read_bytes()),
                'Not a cold start of the same installed Host')
        voice = host.initial['voice']
        require(voice['enabled'] and voice['bundle'] == report['activation']['bundle'] and voice['phase'] == 'unprepared',
                'Expected the active, unprepared local voice provider')
        report.update(runtime=runtime_info, voice=voice, coldHostPid=host.child.pid)
        with closing(Peer(host)) as peer:
            staged = peer.request({'op': 'stage', 'expectedRevision': 0, 'items': [
                {'kind': kind, 'name': name, 'mediaType': mime, 'data': base64.b64encode(b).decode('ascii')}
                for name, (kind, mime, b) in data.items()]})
        items = {item['name']: item for item in staged['items']}
        require(staged['revision'] == 1 and len(staged['items']) == len(data) and items.keys() == data.keys(), 'Bad staging set')
        for name, (kind, mime, b) in data.items():
            item = items[name]
            require(item['kind'] == kind and item['mediaType'] == mime and item['blob']['sha256'] == w.digest(b), 'Wrong staged bytes')
        storage = w.business_storage()
        before = host.observe('after-staging')
        require(storage and before['snapshot'] == staged and len(before['originals']) == 3, 'Missing durable originals')
        report['phase'] = 'open-portal'
        locale = os.environ['W7_MEDIA_LOCALE']
        env = dict(os.environ, LANG=locale + '.UTF-8', LC_ALL=locale + '.UTF-8', LANGUAGE=locale,
                   GXDE_DSH_LAUNCH_URL=host.launch_url)
        desktop = children.start([app, '--portal'], env=env)
        ui = InstalledPortal(stack.enter_context(closing(WindowAccessibility())), desktop)
        require(Path('/proc', str(desktop.pid), 'exe').samefile(app), 'Wrong installed Portal executable')
        report.update(desktopPid=desktop.pid, portalXid=ui.xid)
        for name in data:
            ui.find('选择 ' + name, 'check box')
        until('transparent PNG thumbnail painted', ui.thumbnail)

        # Catalog reads and the automatic thumbnail fetch use POST at startup.
        def startup_complete():
            view = host.observe('startup')
            calls = view['requests'][len(before['requests']):]
            catalogs = [r['order'] for r in calls if r['path'] == '/api/permissionPresets/catalog']
            return (catalogs and all('status' in r for r in calls) and
                    any(r['order'] > catalogs[-1] and r['path'] == '/api/settings/describe'
                        and r.get('status') == 200 for r in calls))

        until('completed startup settings read', startup_complete)
        baseline = host.observe('before-selection')
        require(not ui.selected() and baseline['snapshot'] == staged, 'Unexpected initial selection or mutation')
        for name in data:
            report['phase'] = name
            row = {'name': name, 'id': items[name]['id']}
            report['observations'].append(row)
            ui.inspect(row)
        report['phase'] = 'effects'
        report['bus'] = bus.audit(desktop.pid)
        ui.active()
        _run('xdotool', 'key', '--clearmodifiers', 'alt+F4')
        report['desktopExit'] = children.finish(desktop, 'native-portal-wm-close')
        require(report['desktopExit'] == 0, 'Desktop did not close normally')
        end = host.observe('after-qt-close')
        later = end['requests'][len(baseline['requests']):]
        report['requestsAfterSetup'] = [{'method': r['method'], 'path': r['path']} for r in later]
        require(all(r['method'] == 'GET' for r in later), 'Unexpected submission after startup')
        require(end['voice'] == voice and end['pid'] == host.child.pid and end['modelRequests'] == 0 and
                not any(r['path'].startswith(('/api/session/prompt', '/api/speech/')) for r in end['requests']),
                'Unexpected model or speech activity')
        require(end['snapshot'] == staged and end['originals'] == before['originals'] and w.business_storage() == storage,
                'Opening or browsing the Portal changed the original data')
        report.update(revision=end['snapshot']['revision'], originalsUnchanged=True, modelRequests=end['modelRequests'],
                      promptPosts=0, speechRequests=0, nonGetAfterSetup=0)
        host.close()
        report['hostExit'] = host.child.returncode


if __name__ == '__main__':
    os.umask(0o077)
    result = {'scene': 'voice-bundle', 'status': 'failed', 'children': [], 'observations': []}
    try:
        run(result)
        result.update(status='passed', phase='complete', driverExit=0)
    except Exception as exc:
        result.update(driverExit=1, error=type(exc).__name__)
        if isinstance(exc, AssertionError):
            result['reason'] = str(exc)
        raise
    finally:
        w.save(w.OUTPUT / 'result.json', result)
