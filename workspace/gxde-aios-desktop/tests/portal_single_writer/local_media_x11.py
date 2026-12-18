#!/usr/bin/env python3
"""Run one installed Portal operation on generated media inside the private X11 seat."""
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path
import base64
import json
import os
import re
import socket
import subprocess as sp
import sys
import time
import wave

from PIL import Image, ImageDraw, ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _CHECKED, _private_environment, _run
from attachments.verify import boot_display, require
from portal_popup_x11 import WindowAccessibility
from portal_single_writer import desktop as w
from portal_single_writer.media_services_x11 import PrivateBus, until
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'packaging/linux/tests'))
from vocals_fixture import tracks, mixture, encode, decode, quality
from portal_single_writer.remove_ack_x11 import Peer
from portal_single_writer.background_cases import scene as background_scene, png, require_quality


IMAGE, ASR, VOCALS = '去除背景', '本地转写', '提取人声'
RATE = 16000


def ffmpeg(*args, data=None):
    return sp.run(['/usr/bin/ffmpeg', '-nostdin', '-v', 'error', *args, 'pipe:1'],
                  input=data, stdout=sp.PIPE, timeout=15, check=True).stdout


def fixture(scene):
    if scene == 'vocals':
        parts = tracks()
        mixed, voice, backing = mixture(parts, 'offcentre')
        return 'music-mix.wav', 'audio/wav', encode(mixed), (voice, backing, mixed)
    if scene in ('image', 'absent', 'image-missing'):
        image, truth = background_scene()
        return 'teddy.png', 'image/png', png(image), (image, truth)
    if scene == 'budget':
        pcm = bytes(8 * 1024 * 1024)
        reference = None
    else:
        speech = ffmpeg('-f', 'lavfi', '-i', 'flite=text=Welcome to the library. Please open the window.:voice=slt',
                        '-af', 'adelay=400,apad=pad_dur=0.7', '-ar', str(RATE), '-ac', '1', '-f', 's16le')
        if scene == 'video':
            movie = ffmpeg('-f', 'lavfi', '-i', 'color=c=teal:s=160x90:r=10', '-f', 's16le', '-ar', str(RATE),
                           '-ac', '1', '-i', 'pipe:0', '-shortest', '-c:v', 'mpeg4', '-c:a', 'aac',
                           '-movflags', 'frag_keyframe+empty_moov', '-f', 'mp4', data=speech)
            return 'film.mp4', 'video/mp4', movie, None
        reference = None
        pcm = speech
    data = BytesIO()
    with wave.open(data, 'wb') as output:
        output.setparams((1 if scene == 'audio' else 2, 2, RATE, 0, 'NONE', ''))
        output.writeframes(pcm)
    return 'voice.wav', 'audio/wav', data.getvalue(), reference


def read_result(peer, item, revision):
    payload = {'op': 'bytes', 'expectedRevision': revision, 'itemId': item['id']}
    peer.connection.request('POST', w.ROUTE, json.dumps(payload),
                            {'Cookie': peer.cookie, 'Content-Type': 'application/json'})
    response = peer.connection.getresponse()
    require(response.status == 200, 'Result could not be read from the service')
    row = json.loads(response.read(1024 * 1024))
    content = base64.b64decode(row['data'], validate=True)
    require(row['ok'] and w.digest(content) == row['sha256'] == item['blob']['sha256'], 'Result hash mismatch')
    return content


def verify_result(scene, content, reference):
    if scene == 'image':
        with Image.open(BytesIO(content)) as image:
            original, truth = reference
            require(image.format == 'PNG' and image.size == original.size and image.mode == 'RGBA', 'Not a transparent PNG')
            return require_quality(original, truth, image)
    voice, backing, mixed = reference
    result, shape = decode(content)
    require(shape == (2, 2, RATE, len(voice)), 'Invalid Demucs stem shape')
    metrics = quality(result, voice, backing, mixed)
    require(metrics['improvementDb'] > 4 and metrics['siSdrDb'] > 5
            and metrics['relativeMusicRejectionDb'] > 10, 'The stem did not separate off-centre vocals from centred music')
    return metrics


def run(report):
    scene = os.environ['W7_PORTAL_SCENE'].removeprefix('local-media-')
    require(scene in ('absent', 'image', 'image-missing', 'audio', 'video', 'vocals', 'budget')
            and Path(os.environ['HOME']) == w.PROFILE/'home'
            and not {'DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS'}.intersection(os.environ)
            and all(os.readlink('/proc/self/ns/'+ns) != os.environ['W3_OUTER_'+ns.upper()]
                    for ns in ('user', 'net', 'mnt', 'pid')) and {n for _, n in socket.if_nameindex()} == {'lo'},
            'Run only with the private seat launcher')
    app = Path(os.environ['W3_APP']).resolve(strict=True)
    helper = app.parent.parent / 'libexec/gxde-aios/portal-media/gxde-portal-media'
    require(helper.is_file() == (scene != 'absent'), 'Wrong install component selection')
    name, mime, content, reference = fixture(scene)
    report.update(scene=scene, elf=w.digest(app.read_bytes()), original=w.digest(content), size=len(content))
    if scene in ('image', 'image-missing'):
        (w.OUTPUT/'input.png').write_bytes(content)
    (w.OUTPUT/'snapshots').mkdir(mode=0o700)
    if scene == 'vocals':
        (w.OUTPUT / 'music-mix.wav').write_bytes(content)
        for label, samples in zip(('voice-reference', 'music-reference'), reference[:2]):
            (w.OUTPUT / (label + '.wav')).write_bytes(encode(samples))
    with ExitStack() as stack:
        PrivateBus(stack)
        boot_display(stack, w.PROFILE/'x11', isolated_socket_dir=True)
        _private_environment(w.PROFILE)
        children = w.Children(report)
        stack.callback(children.cleanup)
        host = w.Host(children, 'present', 1)
        stack.callback(host.close)
        peer = stack.enter_context(closing(Peer(host)))
        staged = peer.request({'op': 'stage', 'expectedRevision': 0, 'items': [
            {'name': name, 'kind': 'image' if mime == 'image/png' else 'file', 'mediaType': mime,
             'data': base64.b64encode(content).decode()}, {'name': 'note', 'kind': 'text', 'text': 'Private control.'}]})
        # The interaction can outlast the HTTP keep-alive interval. A later
        # binary read must open a fresh transport, not retry a failed request.
        peer.connection.close()
        original = next(item for item in staged['items'] if item['name'] == name)
        require(staged['revision'] == 1 and original['blob']['sha256'] == report['original'], 'Wrong staged original')
        desktop = children.start([app, '--portal'], env=dict(os.environ, LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8',
                                                            LANGUAGE='zh_CN', GXDE_DSH_LAUNCH_URL=host.launch_url))
        def owner():
            ids = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(desktop.pid),
                          '--name', '^'+re.escape(w.TITLE)], capture_output=True, timeout=3).stdout.split()
            require(len(ids) <= 1 and desktop.poll() is None, 'Unexpected Portal owner')
            return int(ids[0]) if ids else None
        xid = until('installed Portal', owner)
        require(Path('/proc', str(desktop.pid), 'exe').samefile(app), 'Wrong executable')
        _run('xdotool', 'windowactivate', '--sync', xid, 'mousemove', '--window', xid, 12, 12)
        access = stack.enter_context(closing(WindowAccessibility()))

        def nodes(role=None):
            return [n for n in access.nodes(desktop.pid, role=role) if n.visible]

        def find(name, role=None, timeout=15):
            return until(name, lambda: next((n for n in nodes(role) if n.name == name), None), timeout)

        def active():
            return int(_run('xdotool', 'getactivewindow'))

        def click(label, role='push button'):
            node = find(label, role)
            require(node.enabled and int(_run('xdotool', 'getwindowpid', active())) == desktop.pid,
                    'Refused a disabled or foreign control: '+label)
            x, y, width, height = node.rect
            _run('xdotool', 'mousemove', x+width//2, y+height//2, 'click', 1)

        def capture(label):
            pos = dict(s.split('=', 1) for s in _run('xdotool', 'getwindowgeometry', '--shell', active()).splitlines())
            x, y, width, height = (int(pos[k]) for k in ('X', 'Y', 'WIDTH', 'HEIGHT'))
            with ImageGrab.grab(xdisplay=os.environ['DISPLAY'], bbox=(x, y, x+width, y+height)) as img:
                img.save(w.OUTPUT/(label+'.png'))

        def select(label):
            click('选择 '+label, 'check box')
            until('checked '+label, lambda: find('选择 '+label, 'check box').states & _CHECKED)

        def unchanged(phase):
            view = host.observe(phase)
            require(view['snapshot'] == staged and view['modelRequests'] == 0, phase+': unexpected change')

        def confirm(action):
            click(action)
            find('仅处理此文件', 'push button')
            require(active() != xid and hex(xid) in _run('xprop', '-id', active(), 'WM_TRANSIENT_FOR')
                    and any(n.name == name for n in nodes('label')), 'Not a per-file confirmation')
            capture('confirmation')

        try:
            select(name)
            click('更多操作', 'check box')
            find('收起操作', 'check box')
            action = IMAGE if mime == 'image/png' else ASR if scene in ('audio', 'video') else VOCALS
            if scene in ('absent', 'image-missing'):
                find('模型提字草稿', 'push button')
                require(not {IMAGE, ASR, VOCALS}.intersection(n.name for n in nodes('push button')), 'Uninstalled processor offered')
            elif scene == 'budget':
                report['reason'] = find('提取人声：文件为 8388652 字节，超过本机处理上限 8388608 字节。', 'label').name
                require(VOCALS not in [n.name for n in nodes('push button')], 'Over-budget operation available')
                refused = sp.run([helper, 'run', 'audio', 'extract_vocals', report['original']], input=content,
                                 stdout=sp.PIPE, timeout=10)
                require(refused.returncode == 75 and not refused.stdout, 'Processor did not enforce its limit')
                report['processorExit'] = refused.returncode
            else:
                find(action, 'push button', 30)
            capture('factory')
            unchanged('before-consent')
            if scene not in ('budget', 'absent', 'image-missing'):
                confirm(action)
                click('取消')
                until('return to Portal', lambda: active() == xid)
                unchanged('cancel')
                if scene == 'image':
                    select('note')
                    require(IMAGE not in [n.name for n in nodes('push button')], 'Offered for multiple files')
                    click('选择 note', 'check box')
                if scene == 'audio':
                    confirm(action)
                    click('仅处理此文件')
                    click('取消处理')
                    until('no running operation', lambda: '取消处理' not in [n.name for n in nodes('push button')])
                    unchanged('cancel-running')
                confirm(action)
                click('仅处理此文件')
                if action == ASR:
                    editor = find('本地处理结果', timeout=60)
                    report['text'] = editor.text
                    require('library' in editor.text.lower() and 'window' in editor.text.lower(), 'Incorrect transcript')
                    capture('transcript')
                    unchanged('transcript-preview')
                    click('保存到暂存区')
                find('3 项', timeout=25)
                saved_view = host.observe('saved')['snapshot']
                added = [item for item in saved_view['items'] if item['id'] not in {row['id'] for row in staged['items']}]
                require(saved_view['revision'] == 2 and original in saved_view['items'] and len(added) == 1,
                        'Expected exactly one new item, preserving the original')
                item = added[0]
                if action == ASR:
                    require(item['kind'] == 'text' and item['text'] == report['text'], 'Saved a different transcript')
                else:
                    result = read_result(peer, item, 2)
                    if scene == 'image':
                        (w.OUTPUT/'background-removed.png').write_bytes(result)
                    if scene == 'vocals':
                        (w.OUTPUT / 'separated-vocals.wav').write_bytes(result)
                    report.update(result=w.digest(result), properties=verify_result(scene, result, reference))
                until('back to Portal', lambda: active() == xid)
                capture('result')
            view = host.observe('final')
            require(original in view['snapshot']['items'] and not view['modelRequests'], 'Original modified or prompt sent')
            report.update(revision=view['snapshot']['revision'], modelRequests=view['modelRequests'])
        except Exception:
            if desktop.poll() is None:
                capture('failure')
                report['visible'] = [n.name for n in nodes() if n.name]
            raise
        require(active() == xid, 'Refusing to close a different window')
        _run('xdotool', 'key', '--clearmodifiers', 'alt+F4')
        report['desktopExit'] = children.finish(desktop, 'native-portal-wm-close')
        require(report['desktopExit'] == 0, 'Portal did not exit normally')
        host.close()
        report['hostExit'] = host.child.returncode


if __name__ == '__main__':
    os.umask(0o077)
    report = {'test': 'portal_local_media_x11', 'status': 'failed', 'children': []}
    try:
        run(report)
        report.update(status='passed', driverExit=0)
    except Exception as error:
        report.update(error=str(error), driverExit=1)
        raise
    finally:
        w.save(w.OUTPUT/'result.json', report)
