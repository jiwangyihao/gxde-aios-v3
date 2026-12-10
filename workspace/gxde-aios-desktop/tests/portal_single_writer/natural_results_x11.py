#!/usr/bin/env python3
"""Capture real native result windows without sizing, positioning or populating the Portal through a test API."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re
import sys
import time
import wave

from PIL import ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _run
from attachments.verify import boot_display
from portal_single_writer import desktop as w
from portal_single_writer.png_idle_x11 import center, owned_window, read_json, wait
from todo_compact_surface import _X11, _format_info, _png, start_compositor


def capture(x, owner, child, label):
    parent_rect, child_rect = x.rect(owner), x.rect(child)
    a, b, cw, ch = child_rect
    px, py, pw, ph = parent_rect
    union = (min(a, px), min(b, py), max(a + cw, px + pw), max(b + ch, py + ph))
    assert min(union[:2]) >= 0 and pw == 420
    time.sleep(.25)
    with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
        assert union[2] <= screen.width and union[3] <= screen.height
        screen.crop(union).save(w.OUTPUT / (label + '-with-portal.png'))
    visual = _format_info(x.render.XRenderFindVisualFormat(x.display, x.attributes(child).visual))
    raw = x.image(child, [0, 0, cw, ch], visual)
    _png(w.OUTPUT / (label + '-child.png'), raw)
    mid = ch // 2
    edge = [raw.rgba(i, mid)[3] for i in range(cw // 2)]
    left = next(i for i, alpha in enumerate(edge) if alpha >= 245)
    cx = cw // 2
    top = next(i for i in range(ch // 2) if raw.rgba(cx, i)[3] >= 245)
    bottom = next(i for i in reversed(range(ch // 2, ch)) if raw.rgba(cx, i)[3] >= 245)
    bands = {name: raw.rgba(left + 8, yy, straight=True) for name, yy in (
        ('title', top + 16), ('body', top + 44), ('actions', bottom - 17))}
    assert len(set(bands.values())) == 3, (label, bands)
    has_compositor = bool(x.owner()[1])
    assert (left > 0) == has_compositor and raw.rgba(cx, mid)[3] == 255, (label, left, edge[:22])
    shadow = [alpha for alpha in edge[:left] if 0 < alpha < 245]
    if has_compositor:
        assert shadow and raw.rgba(left + 1, top + 1)[3] < 200, 'Missing native shadow or rounded corner'
    return {'portal': parent_rect, 'child': child_rect, 'capture': list(union), 'portalXid': owner,
            'childXid': child, 'bands': bands, 'opaqueBody': True, 'shadowAlpha': shadow,
            'cornerAlpha': raw.rgba(left + 1, top + 1)[3], 'solidFrameInset': [left, top],
            'childFile': label + '-child.png', 'pairFile': label + '-with-portal.png'}


def run(theme, composited, report):
    assert theme in ('light', 'dark') and 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ
    assert os.environ['HOME'] == '/mnt/profile/home' and not Path('/dev/snd').exists()
    for ns in ('user', 'mnt', 'net', 'pid'):
        assert os.readlink('/proc/self/ns/' + ns) != os.environ['W3_OUTER_' + ns.upper()]
    for name in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
        Path(os.environ[name]).mkdir(mode=0o700, parents=True, exist_ok=True)
    (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
    pref = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
    pref.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pref.write_text('[ChatAppearance]\nscheme=' + theme + '\nuseBackdrop=false\n')
    pcm = w.PROFILE / 'frame-clock.wav'
    with wave.open(str(pcm), 'wb') as out:
        out.setparams((1, 3, 24000, 9000, 'NONE', 'not compressed'))
        out.writeframes(b'\x01\x02\x03' * 9000)
    app = Path(os.environ['W3_APP']); source = Path(os.environ['W3_CLIPBOARD'])
    report.update(elf=hashlib.sha256(app.read_bytes()).hexdigest(), theme=theme, scale=os.environ.get('QT_SCALE_FACTOR', '1'))
    with ExitStack() as stack:
        boot_display(stack, w.PROFILE / 'x11', isolated_socket_dir=True)
        _private_environment(w.PROFILE)
        report['compositor'] = start_compositor(stack, '/mnt/xcompmgr' if composited else None)
        x = stack.enter_context(_X11())
        kids = w.Children(report); stack.callback(kids.cleanup)
        host = w.Host(kids, 'present', 1); stack.callback(host.close)
        access = _Accessibility(); stack.callback(access.close)
        qt = kids.start([app, '--portal'], env=dict(os.environ, GXDE_DSH_LAUNCH_URL=host.launch_url))
        owner = int(wait('manual Portal', lambda: owned_window(qt.pid, '^传送门')))
        assert os.path.samefile('/proc/' + str(qt.pid) + '/exe', app)

        def node(name, pid=qt.pid):
            return wait('visible ' + name, lambda: next((n for n in access.nodes(pid) if n.visible and n.name == name), None))

        def click(name):
            button = node(name); assert button.enabled
            _run('xdotool', 'mousemove', *center(button), 'click', 1)

        def key(sequence):
            _run('xdotool', 'key', '--clearmodifiers', sequence)

        def active_dialog(title):
            xid = int(wait('owned child ' + title, lambda: owned_window(qt.pid, '^' + re.escape(title))))
            assert xid != owner and x.property(xid, 'WM_TRANSIENT_FOR') == [owner]
            assert int(_run('xdotool', 'getactivewindow')) == xid
            return xid

        def restored(name):
            wait('active Portal', lambda: int(_run('xdotool', 'getactivewindow')) == owner)
            wait('keyboard returned to ' + name, lambda: node(name).states & (1 << 12))

        wait('acknowledged empty', lambda: node('0 项') and x.rect(owner)[2:] == [420, 184])
        drag = kids.start([source, '--drag-file', pcm], protocol=True)
        assert read_json(drag)['event'] == 'source-ready'
        drag_xid = wait('independent drag source', lambda: owned_window(drag.pid, 'W4 attachment drag source'))
        _run('xdotool', 'windowmove', drag_xid, 20, 60, 'windowactivate', '--sync', drag_xid)
        sx, sy = center(node('拖入原始文件', drag.pid)); dx, dy = center(node('暂存区放置区'))
        _run('xdotool', 'mousemove', sx, sy, 'mousedown', 1)
        try:
            _run('xdotool', 'mousemove', sx + 38, sy); assert read_json(drag)['formats'] == ['text/uri-list']
            _run('xdotool', 'mousemove', dx, dy - 65); time.sleep(.08)
            _run('xdotool', 'mousemove', dx, dy); time.sleep(.18)
        finally:
            _run('xdotool', 'mouseup', 1)
        assert read_json(drag)['dropAction'] == 'copy'
        node('选择 ' + pcm.name); kids.terminate(drag, 'source-finished')
        original = host.observe('dropped')['snapshot']
        assert len(original['items']) == original['revision'] == 1
        for checked in (False, True):
            if checked: click('选择 ' + pcm.name)
            assert bool(node('选择 ' + pcm.name).states & _CHECKED) == checked
            click('读取音频属性'); child = active_dialog('音频详情')
            node('时长：0.375 s'); node('音频码率：576.0 kbit/s'); close = node('关闭')
            assert close.states & (1 << 12)
            label = 'audio-checked' if checked else 'audio-unchecked'
            report[label] = capture(x, owner, child, label)
            (click('关闭') if checked else key('Escape'))
            restored('读取音频属性'); assert host.observe(label)['snapshot'] == original

        key('ctrl+n'); active_dialog('添加文本或链接'); node('待暂存文本')
        sample = 'https://example.invalid/morning https://example.invalid/notes'
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 3, sample); click('保存')
        node('提取链接与邮箱'); click('提取链接与邮箱'); child = active_dialog('提取的链接与邮箱')
        assert node('本地处理结果').text.replace('\u2029', '\n') == sample.replace(' ', '\n')
        report['links'] = capture(x, owner, child, 'links')
        rect = x.rect(child); left, top = report['links']['solidFrameInset']; ox, oy = rect[:2]
        # Drag the genuine title bar. Never reposition the Portal to manufacture a pose.
        _run('xdotool', 'mousemove', ox + rect[2] // 2, oy + top + 16, 'mousedown', 1)
        try:
            for delta in (8, 24, 42):
                _run('xdotool', 'mousemove', ox + rect[2] // 2 + delta, oy + top + 16 + delta); time.sleep(.08)
        finally:
            _run('xdotool', 'mouseup', 1)
        moved = x.rect(child); assert moved[:2] != rect[:2] and moved[2:] == rect[2:]
        _run('xdotool', 'mousemove', moved[0] + moved[2] - left - 18, moved[1] + top + 16, 'click', 1)
        restored('提取链接与邮箱'); assert not owned_window(qt.pid, '^提取的链接与邮箱')
        report['nativeTitleMoveAndClose'] = [rect, moved]
        report['finalRevision'] = host.observe('dismissed')['snapshot']['revision']; assert report['finalRevision'] == 2
        report['status'] = 'passed'


if __name__ == '__main__':
    os.umask(0o077)
    report = {'status': 'failed', 'children': []}
    try:
        run(sys.argv[1], {'composited': True, 'plain': False}[sys.argv[2]], report)
    finally:
        w.save(w.OUTPUT / 'result.json', report)
