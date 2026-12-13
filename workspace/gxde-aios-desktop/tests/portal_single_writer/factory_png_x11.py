#!/usr/bin/env python3
"""Installed --portal, private Xvfb only. Drag one PNG and expand without selecting.

Mount the desktop and its Host at /mnt/installation and /mnt/runtime, the
workspace at /mnt/source, portal_drag_source at /mnt/portal_drag_source and a
360x240 synthetic PNG at /mnt/input/portal-reference.png. Pass light or dark.
Use direct for More before leaving, or return for a leave/re-entry before More.
"""
from contextlib import ExitStack, closing
import ctypes as C
import os
from pathlib import Path
import socket
import sys
import time

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer.media_services_x11 import (
    NAMES, PrivateBus, WindowAccessibility, _CHECKED, _private_environment, _run,
    boot_display, require, until, w,
)
from portal_single_writer.png_idle_x11 import center, contains, owned_window, point, rectangle
from portal_single_writer.released_geometry import read_json
from todo_compact_surface import _X11, _bind, _format_info
from window_turn.ui import Native

APP = Path('/mnt/installation/bin/gxde-aios-desktop')
SOURCE = Path('/mnt/portal_drag_source')
PNG = Path('/mnt/input/portal-reference.png')
STATUS = '本机服务：OCR 不可用 · 语音 不可用 · 翻译 不可用'
SCENE = 'factory-natural-png-unchecked-more-service-status'


def capture(pid, xid, label):
    # Read only the XRes-owned client's ARGB backing pixmap, never the root.
    native = Native(None)
    window = int(xid)
    require(native.resource_pid(window) == pid, 'Wrong X resource owner')
    composite = C.CDLL('libXcomposite.so.1')
    redirect = _bind(composite, 'XCompositeRedirectWindow', None, C.c_void_p, C.c_ulong, C.c_int)
    name = _bind(composite, 'XCompositeNameWindowPixmap', C.c_ulong, C.c_void_p, C.c_ulong)
    with _X11() as x:
        bounds = x.rect(window)
        attrs = x.attributes(window)
        require(attrs.map_state == 2 and not attrs.override_redirect and attrs.depth == 32,
                'Expected the mapped native ARGB Portal')
        require(not any('MAXIMIZED' in a for a in x.atoms(window, '_NET_WM_STATE')), 'Maximized Portal')
        visual = _format_info(x.render.XRenderFindVisualFormat(x.display, attrs.visual))
        require(visual['channels'] == {'red': [16, 255], 'green': [8, 255], 'blue': [0, 255], 'alpha': [24, 255]}
                and sys.byteorder == 'little', 'Unexpected XRender layout')
        # This private X server has no compositor. Closing this connection also
        # releases the automatic redirection without changing the application.
        redirect(x.display, window, 0)
        x.sync()
        time.sleep(.16)
        pixmap = name(x.display, window)
        x.sync()
        require(pixmap, 'Missing client backing pixmap')
        try:
            image = x.image(pixmap, (0, 0, *bounds[2:]), visual)
        finally:
            x.x.XFreePixmap(x.display, pixmap)
        require(x.rect(window) == bounds and native.resource_pid(window) == pid, 'Window changed during capture')
    require(image.depth == 32, 'Lost native alpha')
    dest = w.OUTPUT / (label + '.png')
    with Image.frombytes('RGBA', tuple(bounds[2:]), image.data, 'raw', 'BGRA', image.stride * 4, 1) as raw:
        require(raw.getchannel('A').getextrema() == (0, 255), 'Missing transparent corners or opaque content')
        with dest.open('xb') as output:
            raw.save(output, format='PNG')
    return dict(file=dest.name, sha256=w.digest(dest.read_bytes()), nativeRect=bounds, xid=hex(window),
                xresPid=pid, pixels=image.metadata())


def drop(children, access, xid, find, report):
    source = children.start([SOURCE, '--drag-file', PNG], protocol=True)
    ready = read_json(source)
    require(ready['event'] == 'source-ready' and ready['sourcePid'] == source.pid
            and ready['fileUrl'] == PNG.as_uri(), 'Wrong drag source')
    peer = until('separate native drag window', lambda: owned_window(source.pid, 'W4 attachment drag source'))
    _run('xdotool', 'windowmove', peer, 30, 80, 'windowraise', peer, 'windowactivate', '--sync', peer)
    grip = until('file grip', lambda: next((n for n in access.nodes(source.pid)
                                           if n.visible and n.name == '拖入原始文件'), None))
    origin = center(grip)
    target = center(find('暂存区放置区'))
    rect = rectangle(xid)
    require(contains(rect, target) and not contains(rectangle(peer), target), 'Obscured drop area')
    _run('xdotool', 'mousemove', *origin, 'mousedown', 1)
    try:
        _run('xdotool', 'mousemove', origin[0] + 36, origin[1])
        offer = read_json(source)
        require(offer['event'] == 'drag-started' and offer['formats'] == ['text/uri-list']
                and offer['urls'] == [PNG.as_uri()], 'Not a single file URI')
        above = max(2, rect[1] - 24)
        _run('xdotool', 'mousemove', target[0], above)
        for step in range(1, 10):
            _run('xdotool', 'mousemove', target[0], round(above + (target[1] - above) * step / 9))
            time.sleep(.035)
        target = center(find('暂存区放置区'))
        _run('xdotool', 'mousemove', *target)
        require(contains(rectangle(xid), point()), 'Pointer missed the Portal')
    finally:
        _run('xdotool', 'mouseup', 1)
    done = read_json(source)
    require(done['event'] == 'drag-finished' and done['dropAction'] == 'copy', 'Native copy refused')
    report['drag'] = dict(sourceXid=hex(int(peer)), mime=offer['formats'], action=done['dropAction'],
                          origin=origin, target=target)
    _run('xdotool', 'windowactivate', '--sync', peer, 'key', '--clearmodifiers', 'alt+F4')
    report['sourceExit'] = children.finish(source, 'native-source-wm-close')
    require(report['sourceExit'] == 0, 'Native drag source did not close cleanly')


def run(report, theme, journey):
    require(journey in ('direct', 'return'), 'Expected direct or return')
    report.update(journey=journey, geometry={})
    require(theme in ('light', 'dark') and os.getuid() != 0 and
            all(os.readlink('/proc/self/ns/' + n) != os.environ['W3_OUTER_' + n.upper()]
                for n in ('user', 'net', 'mnt', 'pid')) and {n for _, n in socket.if_nameindex()} == {'lo'},
            'Only an isolated non-root server is permitted')
    require(Path(os.environ['HOME']) == w.PROFILE / 'home' and not any(k in os.environ for k in
            ('DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'QT_SCALE_FACTOR')),
            'Expected a fresh private native display')
    for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
                'XDG_STATE_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
        Path(os.environ[key]).mkdir(mode=0o700, parents=True, exist_ok=True)
    for folder in (w.PROFILE / 'host', w.PROFILE / 'x11', w.OUTPUT / 'snapshots'):
        folder.mkdir(mode=0o700)
    prefs = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
    prefs.parent.mkdir(mode=0o700)
    prefs.write_text(f'[ChatAppearance]\nscheme={theme}\nuseBackdrop=false\nreduceMotion=true\n')
    with Image.open(PNG) as image:
        require(image.format == 'PNG' and image.size == (360, 240), 'Unexpected input image')
    blob = dict(sha256=w.digest(PNG.read_bytes()), byteLength=PNG.stat().st_size)
    report.update(theme=theme, elfSha256=w.digest(APP.read_bytes()), helperSha256=w.digest(SOURCE.read_bytes()),
                  sample=blob, frames=[])
    with ExitStack() as stack:
        bus = PrivateBus(stack)
        require(set(NAMES).isdisjoint(bus.registry.ListNames()) and
                set(NAMES).isdisjoint(bus.registry.ListActivatableNames()), 'Expected three absent services')
        boot_display(stack, w.PROFILE / 'x11', isolated_socket_dir=True)
        _private_environment(w.PROFILE)
        _run('xprop', '-root', '-f', 'RESOURCE_MANAGER', '8s', '-set', 'RESOURCE_MANAGER', 'Xft.dpi: 96\n')
        report['dpi'] = next(s.strip() for s in _run('xdpyinfo').splitlines() if 'resolution:' in s)
        require('96x96' in report['dpi'], 'Expected native 96 DPI')
        children = w.Children(report)
        stack.callback(children.cleanup)
        # Observe native staging traffic without arming a response fault.
        host = w.Host(children, 'present', 1, env=dict(os.environ, W7_PORTAL_SCENE='remove-ack-normal'))
        stack.callback(host.close)
        require(host.initial['snapshot']['revision'] == 0 and not host.initial['snapshot']['items'], 'Used profile')
        desktop = children.start([APP, '--portal'], env=dict(os.environ, GXDE_DSH_LAUNCH_URL=host.launch_url))
        require(Path('/proc', str(desktop.pid), 'exe').samefile(APP), 'Wrong installed application')
        xid = until('installed manual Portal', lambda: owned_window(desktop.pid, '^传送门 · GXDE AIOS'))
        access = stack.enter_context(closing(WindowAccessibility()))

        def nodes(role=None):
            return [n for n in access.in_window(desktop.pid, w.TITLE, role=role) if n.visible]

        def find(name, role=None):
            return until(name, lambda: next((n for n in nodes(role) if n.name == name), None))

        def park():
            x, y, width, _ = rectangle(xid)
            _run('xdotool', 'mousemove', x + width - 9, y + 8)

        def unchecked():
            row = find('选择 ' + PNG.name, 'check box')
            require(not row.states & _CHECKED, 'The PNG was selected')
            return row

        def settled(label, size, inside):
            samples = report['geometry'][label] = []

            def ready():
                rect, pointer = rectangle(xid), point()
                if not samples or (rect, pointer) != (samples[-1]['rect'], samples[-1]['pointer']):
                    samples.append(dict(rect=rect, pointer=pointer, at=time.monotonic()))
                return (rect[2:] == size and contains(rect, pointer) == inside
                        and time.monotonic() - samples[-1]['at'] >= .35)

            try:
                until(label, ready)
            except AssertionError:
                report['unexpected'] = capture(desktop.pid, xid, 'unexpected-' + label)
                report['unexpected']['controls'] = [(n.name, n.rect) for n in nodes() if n.name]
                raise

        def shot(label, size, inside):
            settled(label, size, inside)
            row = unchecked()
            pointer = point()
            rect = rectangle(xid)
            frame = capture(desktop.pid, xid, label)
            require(tuple(frame['nativeRect']) == rect == rectangle(xid) and point() == pointer
                    and unchecked().rect == row.rect, 'State changed during capture')
            seen = host.observe(label)
            require(seen['snapshot'] == before['snapshot'] and seen['originals'] == before['originals'],
                    'Selection or staging data changed')
            frame.update(label=label, rowChecked=False, rowRect=row.rect, pointer=pointer, pointerInside=inside,
                         revision=seen['snapshot']['revision'], itemId=item['id'])
            report['frames'].append(frame)
            return seen

        until('attached', lambda: any(r['method'] == 'GET' and r['path'] == w.ROUTE and r.get('status') == 200
                                     and r['source'] == 'qt' for r in host.observe('attached')['requests']))
        drop(children, access, xid, find, report)
        _run('xdotool', 'windowactivate', '--sync', xid)
        park()
        unchecked()
        before = host.observe('staged')
        item, = before['snapshot']['items']
        require(item['kind'] == 'image' and item['name'] == PNG.name and item['blob'] == blob and
                before['snapshot']['revision'] == 1 and not item['checked'], 'Wrong staged image')
        storage = w.business_storage()
        compact = ['预览图片', '保存图片…', '提取文字', '生成描述', '添加到待办']
        report['compactActions'] = {name: find(name, 'push button').rect for name in compact}
        require(not find('更多操作', 'check box').states & _CHECKED and not any(n.name == STATUS for n in nodes()),
                'Drawer is not initially collapsed')
        shot('entered', (420, 260), True)

        def leave():
            _run('xdotool', 'mousemove', 12, 12)
            view = shot('idle', (320, 116), False)
            require(not any(n.name in ('内容工厂', '更多操作') for n in nodes()), 'Factory visible while idle')
            return view

        if journey == 'return':
            leave()
            x, y, width, _ = rectangle(xid)
            require(Native(None).resource_pid(int(xid)) == desktop.pid, 'Wrong idle Portal owner')
            _run('xdotool', 'windowactivate', '--sync', xid)
            _run('xdotool', 'mousemove', '--sync', x + width // 2, y - 12)
            _run('xdotool', 'mousemove', '--sync', x + width // 2, y + 24)
            settled('returned', (420, 260), True)

        more = find('更多操作', 'check box')
        require(more.enabled and not more.states & _CHECKED and int(_run('xdotool', 'getactivewindow')) == int(xid),
                'More must be enabled in the original Portal')
        unchecked()
        baseline = host.observe('before-more')
        _run('xdotool', 'mousemove', *center(more), 'click', 1)
        find(STATUS, 'label')
        require(find('收起操作', 'check box').states & _CHECKED, 'Drawer did not open')
        park()
        after = shot('expanded', (420, 430), True)
        x, y, width, height = rectangle(xid)
        bounds = {name: find(name, role).rect for name, role in [(STATUS, 'label'), ('收起操作', 'check box'),
                  ('模型提字草稿', 'push button'), ('模型翻译草稿', 'push button'), ('复制文件路径', 'push button')]}
        require(all(x <= a < a + c <= x + width and y <= b < b + d <= y + height
                    for a, b, c, d in bounds.values()), 'Service status or draft action clipped')
        if journey == 'direct':
            _run('xdotool', 'mousemove', *center(find('收起操作', 'check box')), 'click', 1)
            find('更多操作', 'check box')
            park()
            settled('collapsed', (420, 260), True)
            after = leave()
        require(w.business_storage() == storage and w.digest(PNG.read_bytes()) == blob['sha256'], 'Original changed')
        writes = [r for r in after['requests'] if r['method'] == 'POST' and r['path'] == w.ROUTE and r['op'] != 'bytes']
        require(len(writes) == 1 and writes[0]['source'] == 'qt' and writes[0]['op'] == 'stage'
                and writes[0]['status'] == 200 and writes[0]['expectedRevision'] == 0, 'Expected one Qt stage write')
        require(not any(r['method'] == 'POST' for r in after['requests'][len(baseline['requests']):]), 'POST on More')
        require(after['modelRequests'] == 0 and not any(r['path'] == '/api/session/prompt' for r in after['requests']),
                'Unexpected prompt or inference')
        report.update(bounds=bounds, serviceStatus=STATUS, bus=bus.audit(desktop.pid), stagingWrites=len(writes),
                      promptPosts=0, modelRequests=0, postsOnMore=0)
        _run('xdotool', 'windowactivate', '--sync', xid, 'key', '--clearmodifiers', 'alt+F4')
        report['desktopExit'] = children.finish(desktop, 'native-portal-wm-close')
        require(report['desktopExit'] == 0, 'Installed Portal failed to close normally')
        host.close()
        report['hostExit'] = host.child.returncode


if __name__ == '__main__':
    os.umask(0o077)
    result = dict(scene=SCENE, status='failed', children=[], driverExit=1)
    try:
        run(result, sys.argv[1], sys.argv[2])
        result.update(status='passed', driverExit=0)
    except Exception as exc:
        result['error'] = str(exc)
        raise
    finally:
        w.save(w.OUTPUT / 'result.json', result)
