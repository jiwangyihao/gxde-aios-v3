#!/usr/bin/env python3
"""F038: real Portal file handoffs, with owned MIME defaults and a fresh no-handler desktop."""
import argparse
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile
import time
import wave

from verify import boot_display, require


_HANDLER = 'gxde-f038-recorder.desktop'
_CONFIRM = '交给关联应用？'
_CAPTIONS = {'text': '用默认应用打开', 'pdf': '用默认应用预览', 'wave': '用默认应用播放'}
_SCHEMA = 'gxde.portal.external-files.v1'
_SCRIPT = Path(__file__).resolve()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def facts(raw):
    return {'byteLength': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def save(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def namespaces(pid='self'):
    return {name: os.readlink('/proc/' + str(pid) + '/ns/' + name) for name in ('user', 'net', 'mnt')}


def process_image(pid):
    proc = Path('/proc') / str(pid)
    return {'pid': pid, 'image': str((proc / 'exe').resolve(strict=True)),
            'imageSha256': digest(proc / 'exe'), 'namespaces': namespaces(pid),
            'argv': [os.fsdecode(part) for part in (proc / 'cmdline').read_bytes().split(b'\0') if part]}


def fixtures(directory):
    # A complete one-page PDF, including byte offsets and cross-reference table.
    content = b'BT /F1 18 Tf 72 720 Td (F038 private PDF sample) Tj ET\n'
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] '
               b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content + b'endstream']
    pdf = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(str(index).encode() + b' 0 obj\n' + obj + b'\nendobj\n')
    xref = len(pdf)
    pdf.extend(b'xref\n0 6\n0000000000 65535 f \n')
    for offset in offsets:
        pdf.extend(f'{offset:010d} 00000 n \n'.encode())
    pdf.extend(b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + str(xref).encode() + b'\n%%EOF\n')
    audio = io.BytesIO()
    with wave.open(audio, 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b'\0\0' * 800)  # 100 ms of silence, only read by the recorder; never played.
    samples = [('text', '记录 F038.txt', 'F038 private document\n关联应用交付测试，不包含用户数据。\n'.encode()),
               ('pdf', '讲义 F038.pdf', bytes(pdf)), ('wave', '静音 F038.wav', audio.getvalue())]
    directory.mkdir(mode=0o700)
    result = []
    for key, name, raw in samples:
        (directory / name).write_bytes(raw)
        result.append({'key': key, 'name': name, 'file': str(directory / name), **facts(raw)})
    return result


def record_target(directory, arguments):
    """The actual associated application: read a plain file argument and retain its bytes."""
    pid = os.getpid()
    receipt = {'process': process_image(pid), 'scriptSha256': digest(_SCRIPT), 'argv': list(sys.argv),
               'arguments': arguments, 'status': 'incomplete'}
    try:
        require(len(arguments) == 1 and Path(arguments[0]).is_absolute(), 'Expected one plain absolute filename')
        target = Path(arguments[0])
        with target.open('rb') as stream:
            raw = stream.read()
            info = os.fstat(stream.fileno())
        copy = directory / (str(pid) + '.bin')
        copy.write_bytes(raw)
        receipt.update(target=str(target), resolvedTarget=str(target.resolve(strict=True)),
                       targetDevice=info.st_dev, targetInode=info.st_ino, readback=copy.name,
                       status='read', **facts(raw))
        save(directory / (str(pid) + '.json'), receipt)
        # Remain inspectable until the observer independently reads /proc/<pid>/exe and cmdline.
        deadline = time.monotonic() + 20
        release = directory / (str(pid) + '.release')
        while not release.exists():
            require(time.monotonic() < deadline, 'Observer did not acknowledge the receiver process')
            time.sleep(.05)
        release.unlink()
        return 0
    except Exception as error:
        receipt.update(status='failed', error={'type': type(error).__name__, 'message': str(error)})
        save(directory / (str(pid) + '.json'), receipt)
        return 1


def native_probe():
    """A separate system-Python/GIO process, not the product's association implementation."""
    import gi
    gi.require_version('Gio', '2.0')
    from gi.repository import Gio
    request = json.load(sys.stdin)

    def application(app):
        return None if app is None else {'id': app.get_id(), 'executable': app.get_executable(),
                                        'commandline': app.get_commandline(), 'desktopFile': app.get_filename()}

    result = {'process': process_image(os.getpid()), 'files': [], 'associations': {}}
    for entry in request['files']:
        info = Gio.File.new_for_path(entry['path']).query_info(
            'standard::content-type', Gio.FileQueryInfoFlags.NONE, None)
        kind = info.get_content_type()
        result['files'].append({**entry, 'nativeMime': Gio.content_type_get_mime_type(kind),
                                'sameTypeAsQt': bool(Gio.content_type_equals(kind, entry['qtMime']))})
    for mime in request['mimes']:
        result['associations'][mime] = {
            'default': application(Gio.AppInfo.get_default_for_type(mime, False)),
            'available': [application(app) for app in Gio.AppInfo.get_all_for_type(mime)]}
    print(json.dumps(result, ensure_ascii=False))
    return 0


def desktop_argument(value):
    # Exec quoting followed by desktop-entry string escaping (two distinct parsing layers).
    value = str(value).replace('%', '%%')
    quoted = '"' + ''.join('\\' + char if char in '\\"`$' else char for char in value) + '"'
    return quoted.replace('\\', '\\\\')


def associate(ui, mimes, receipts, out):
    applications = Path(ui.env['XDG_DATA_HOME']) / 'applications'
    applications.mkdir(mode=0o700)
    command = '/usr/bin/python3 -B ' + desktop_argument(_SCRIPT) + ' --record ' + desktop_argument(receipts) + ' %f'
    desktop = ('[Desktop Entry]\nType=Application\nName=F038 owned byte recorder\nTerminal=false\n'
               'NoDisplay=true\nExec=' + command + '\nMimeType=' + ';'.join(mimes) + ';\n')
    defaults = '\n'.join(mime + '=' + _HANDLER + ';' for mime in mimes) + '\n'
    files = {applications / _HANDLER: desktop,
             applications / 'mimeinfo.cache': '[MIME Cache]\n' + defaults,
             Path(ui.env['XDG_CONFIG_HOME']) / 'mimeapps.list':
                 '[Default Applications]\n' + defaults + '\n[Added Associations]\n' + defaults}
    for path, text in files.items():
        path.write_text(text, encoding='utf-8')
        (out / path.name).write_text(text, encoding='utf-8')
    return applications / _HANDLER


def probe(ui, rows, samples, targets, out, desktop):
    entries = [{'path': str(targets[sample['name']]), 'qtMime': rows[sample['name']]['mime']}
               for sample in samples]
    mimes = sorted({row['mime'] for row in rows.values()})
    response = sp.run(['/usr/bin/python3', '-B', str(_SCRIPT), '--probe'],
                      input=json.dumps({'files': entries, 'mimes': mimes}), env=ui.env,
                      text=True, encoding='utf-8', stdout=sp.PIPE, stderr=sp.PIPE, timeout=8)
    (out / 'native-query.json').write_text(response.stdout, encoding='utf-8')
    (out / 'native-query.stderr').write_text(response.stderr, encoding='utf-8')
    require(response.returncode == 0, 'Independent system GIO MIME query failed; see native-query.stderr')
    result = json.loads(response.stdout)
    require(all(entry['sameTypeAsQt'] for entry in result['files']), 'Qt and native GIO disagree about an actual fixture MIME')
    for mime, observed in result['associations'].items():
        if desktop is None:
            require(observed == {'default': None, 'available': []}, 'No-handler profile inherited an application for ' + mime)
        else:
            require(observed['default'] is not None and observed['default']['id'] == _HANDLER
                    and observed['default']['desktopFile'] == str(desktop)
                    and {app['id'] for app in observed['available']} == {_HANDLER},
                    'Native MIME mapping is not exclusively the owned recorder for ' + mime)
            require(Path(observed['default']['executable']).resolve() == Path('/usr/bin/python3').resolve(),
                    'Native default does not execute the owned recorder with system Python')
    return result


def exercise(args, root, isolation):
    from desktop import _run
    from native_portal import Portal
    out = args.artifacts
    result = {'schema': _SCHEMA, 'feature': 'F038', 'profile': args.profile, 'status': 'incomplete',
              'isolation': isolation, 'cases': {}, 'testSha256': digest(_SCRIPT)}
    ui = None
    receipts = out / 'receipts'
    receipts.mkdir(mode=0o700)
    samples = json.loads(args.samples.read_text(encoding='utf-8'))
    acknowledged = set()
    try:
        ui = Portal(args, root)
        require(ui.env['LANG'] == ui.env['LC_ALL'] == 'zh_CN.UTF-8', 'Generic helpers must use the Chinese UI locale')
        # Do not export raw application logs or an environment/Xauthority snapshot.
        ui.artifacts = root
        try:
            ui.launch()
        finally:
            ui.artifacts = out
        actual = process_image(ui.main.pid)
        require(actual['argv'] == [str(args.app), '--portal']
                and actual['image'] == str(args.app) and os.path.samefile('/proc/' + str(ui.main.pid) + '/exe', args.app)
                and actual['imageSha256'] == digest(args.app) and actual['namespaces'] == namespaces(),
                'Window does not belong to the requested shipping --portal process in the private namespaces')
        result.update(process=actual, window={'pid': ui.main.pid, 'xid': ui.xid}, clipboardHelperSha256=digest(args.source))
        ui.find('DSH 未连接：仅在本机暂存，未发送。')
        for sample in samples:
            ui.stage_file(Path(sample['file']))
        def staged():
            current = ui.saved()
            return current if current is not None and len(current[1]) == 3 else None
        saved = ui.wait('three persisted file-backed rows', staged, 6)
        store, baseline = saved
        require(len({row['id'] for row in baseline}) == 3, 'Staging reused distinct fixture IDs')
        rows = {row['name']: row for row in baseline}
        require(set(rows) == {sample['name'] for sample in samples}, 'Staging produced different or extra rows')
        targets = {}
        retained = out / 'retained'
        retained.mkdir(mode=0o700)
        for sample in samples:
            row = rows[sample['name']]
            target = Path(sample['file']).resolve(strict=True)
            require(row['kind'] == 'file' and row['url'] == target.as_uri(),
                    'Staged file URL differs from the owned fixture')
            allowed = {'text': {'text/plain'}, 'pdf': {'application/pdf'}, 'wave': {'audio/x-wav', 'audio/wav', 'audio/vnd.wave'}}
            require(row['mime'] in allowed[sample['key']], 'Qt did not recognize the valid ' + sample['key'] + ' fixture')
            require(not Path(sample['file']).is_symlink() and target.is_file()
                    and target.is_relative_to(args.samples.parent / 'inputs'), 'Effective target escaped the owned fixtures')
            targets[sample['name']] = target
            (retained / sample['name']).write_bytes(target.read_bytes())
        save(out / 'staged-before.json', baseline)
        result['targets'] = {name: {'id': rows[name]['id'], 'mime': rows[name]['mime'], 'effectiveTarget': str(path)}
                             for name, path in targets.items()}
        desktop = associate(ui, sorted({row['mime'] for row in baseline}), receipts, out) if args.profile == 'associated' else None
        result['nativeQuery'] = probe(ui, rows, samples, targets, out, desktop)

        def records():
            return sorted(receipts.glob('*.json'))

        def preserved(key, selected):
            current = ui.saved()
            require(current is not None and current[0] == store and current[1] == baseline,
                    'An action consumed or changed a staged ID, original, MIME, or source reference')
            require(ui.checked() == {selected}, 'Action changed the selected actual row')
            evidence = {'ids': [row['id'] for row in current[1]], 'selected': selected, 'files': {}}
            for sample in samples:
                source = targets[sample['name']].read_bytes()
                retained_bytes = (retained / sample['name']).read_bytes()
                observed = facts(source)
                require(observed == {field: sample[field] for field in ('byteLength', 'sha256')}
                        and source == retained_bytes, 'An action changed or removed original bytes: ' + sample['name'])
                evidence['files'][sample['name']] = {'source': observed, 'retained': facts(retained_bytes),
                                                   'retainedFile': 'retained/' + sample['name'],
                                                   'effectiveTarget': str(targets[sample['name']])}
            save(out / (key + '-retention.json'), evidence)
            return evidence

        def modal(sample, key):
            name, caption = sample['name'], _CAPTIONS[sample['key']]
            # Selecting the actual row's More button also makes it the sole current item.
            ui.click('内容操作 ' + name)
            require(ui.checked() == {name}, 'Opened the menu for a different staged row')
            node = ui.wait('visible contextual external action', lambda: ui.menu_item(caption), 5)
            menu = [item.name for item in ui.accessibility.nodes(ui.main.pid, role='menu item') if item.visible]
            require(set(menu).intersection(_CAPTIONS.values()) == {caption}, 'Wrong contextual external open/preview/play caption')
            shot = ui.capture(key + '-menu')
            x, y, width, height = node.rect
            _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
            ui.find(_CONFIRM)
            ui.find('继续打开', action=True)
            ui.find('取消', action=True)
            require(_run('xdotool', 'getwindowfocus') == ui.xid, 'Confirmation left the real Portal QML window')
            require(set(records()) == acknowledged, 'A handler ran before the user confirmed')
            return {'caption': caption, 'menuLabels': menu, 'menuScreen': shot,
                    'confirmation': _CONFIRM, 'confirmationScreen': ui.capture(key + '-confirm')}

        def receive(sample):
            fresh = ui.wait('independent associated process receipt', lambda: set(records()) - acknowledged, 6)
            require(len(fresh) == 1, 'One open action launched multiple handlers')
            path, = fresh
            receipt = json.loads(path.read_text(encoding='utf-8'))
            pid = receipt['process']['pid']
            observed = process_image(pid)
            expected_argv = ['/usr/bin/python3', '-B', str(_SCRIPT), '--record', str(receipts), str(targets[sample['name']])]
            require(pid not in (os.getpid(), ui.main.pid) and path.stem == str(pid)
                    and observed == receipt['process'] and observed['namespaces'] == namespaces()
                    and observed['image'] == str(Path('/usr/bin/python3').resolve()) and observed['argv'] == expected_argv,
                    'Receipt is not from an independent live instance of the actual registered application')
            expected = {field: sample[field] for field in ('byteLength', 'sha256')}
            require(receipt['status'] == 'read' and receipt['scriptSha256'] == digest(_SCRIPT)
                    and receipt['argv'] == expected_argv[2:] and receipt['arguments'] == [str(targets[sample['name']])]
                    and receipt['resolvedTarget'] == str(targets[sample['name']].resolve())
                    and {field: receipt[field] for field in expected} == expected
                    and (receipts / receipt['readback']).read_bytes() == Path(sample['file']).read_bytes(),
                    'Associated application did not read the actual selected target bytes')
            save(out / (sample['key'] + '-receiver-process.json'), observed)
            acknowledged.add(path)
            (receipts / (str(pid) + '.release')).touch()
            return {'receiptFile': 'receipts/' + path.name, 'receipt': receipt, 'observedProcess': observed}

        for sample in samples:
            key, name = sample['key'], sample['name']
            evidence = result['cases'][key] = {'status': 'incomplete'}
            if key == 'text':
                evidence['cancel'] = modal(sample, key + '-cancel')
                ui.click('取消')
                ui.absent(_CONFIRM)
                # Allow an erroneously dispatched asynchronous handler to publish its receipt.
                time.sleep(.3)
                require(set(records()) == acknowledged, 'Cancelling dispatched an associated process')
                evidence['afterCancel'] = preserved(key + '-cancel', name)
            evidence.update(modal(sample, key))
            evidence['before'] = preserved(key + '-before', name)
            ui.click('继续打开')
            ui.absent(_CONFIRM)
            if args.profile == 'associated':
                status = '已向系统提交打开请求：' + name
                ui.find(status)
            else:
                def failure():
                    return next((node.text or node.name for node in ui.nodes()
                                 if (node.text or node.name).startswith('无法打开「' + name + '」：')), None)
                status = ui.wait('visible missing-association reason for ' + name, failure, 6)
                require('没有可用的关联应用' in status and rows[name]['mime'] in status
                        and status.endswith(' 暂存原件已保留。'), 'Failure did not identify a genuine missing MIME association')
            evidence['uiStatus'] = status
            evidence['statusScreen'] = ui.capture(key + '-status')
            visible = [node.text or node.name for node in ui.nodes()]
            forbidden = ['已打开', '已播放', '已预览', '打开成功', '播放成功']
            if args.profile == 'missing':
                forbidden.append('已向系统提交打开请求')
            require(not any(word in text for word in forbidden for text in visible), 'UI falsely claimed the file opened or played')
            if args.profile == 'associated':
                evidence['delivery'] = receive(sample)
            else:
                require(not records(), 'No-handler profile unexpectedly ran a receiver')
            evidence['after'] = preserved(key + '-after', name)
            if args.profile == 'missing':
                marker = root / 'clipboard-marker.txt'
                marker.write_text('F038 clipboard control ' + key, encoding='utf-8')
                with ui.offer('--offer-text', marker):
                    require(ui.clipboard()['text'] == marker.read_text(encoding='utf-8'), 'Private clipboard control failed')
                    ui.action(name, '复制原件', selected=True)
                    copied = ui.clipboard()
                save(out / (key + '-copy.json'), copied)
                require(copied['urls'] == [targets[name].as_uri()] and copied['text'] == str(targets[name])
                        and 'text/uri-list' in copied['formats'], 'Failed handoff no longer exposes the retained file through the UI')
                evidence['afterCopy'] = preserved(key + '-copy', name)
                if key == 'text':
                    ui.click('预览 ' + name)
                    ui.find('暂存内容预览')
                    require(ui.find('原始文本').text.replace('\u2029', '\n') == Path(sample['file']).read_text(encoding='utf-8'),
                            'The existing internal text preview was replaced by external dispatch')
                    evidence['internalPreview'] = ui.capture(key + '-internal-preview')
                    ui.click('关闭预览')
                    ui.absent('暂存内容预览')
                    require(not records(), 'Internal preview launched an associated application')
                    evidence['afterInternalPreview'] = preserved(key + '-internal-preview', name)
            evidence['status'] = 'passed'
            save(out / 'result.json', result)
        require(len(records()) == (3 if args.profile == 'associated' else 0), 'Unexpected extra or missing receiver processes')
        result['status'] = 'passed'
    except Exception as error:
        result.update(status='failed', error={'type': type(error).__name__, 'message': str(error)})
        if ui is not None and getattr(ui, 'xid', None) and ui.main.poll() is None:
            try:
                result['failureScreen'] = ui.capture('failure')
                save(out / 'failure-controls.json', [{'name': node.name, 'text': node.text, 'rect': node.rect}
                                                     for node in ui.nodes() if node.name or node.text])
            except Exception as capture_error:
                result['captureError'] = str(capture_error)
        raise
    finally:
        save(out / 'result.json', result)
        for path in receipts.glob('*.json'):
            if path not in acknowledged:
                (receipts / (path.stem + '.release')).touch()
        if ui is not None:
            ui.close()
    return 0


def private_worker(args):
    root = args.private_root.resolve(strict=True)
    require(root.stat().st_uid == os.getuid() and root.stat().st_mode & 0o077 == 0, 'Worker root is not private')
    require(Path(os.environ['HOME']) == root / 'home' and 'DISPLAY' not in os.environ
            and 'WAYLAND_DISPLAY' not in os.environ, 'Worker inherited a personal desktop')
    outer = json.loads((root / 'outer-namespaces.json').read_text())
    current = namespaces()
    require(all(current[key] != outer[key] for key in outer), 'Worker lacks private user/net/mount namespaces')
    interfaces = {row['ifname'] for row in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))}
    require(interfaces == {'lo'}, 'Private network has a non-loopback interface')
    if args.private_worker == 'net':
        require(not any('shared:' in row.split(' - ')[0] for row in Path('/proc/self/mountinfo').read_text().splitlines()),
                'Mount propagation is not private')
        sockets = root / 'x11-sockets'
        sockets.mkdir(mode=0o700)
        sockets.chmod(0o1777)
        sp.run(['mount', '--bind', str(sockets), '/tmp/.X11-unix'], check=True, timeout=5)
        require(os.path.samefile(sockets, '/tmp/.X11-unix'), 'Xvfb filesystem sockets were not isolated')
        mime = root / 'mime-only' / 'mime'
        sp.run(['mount', '--bind', '/usr/share/mime', str(mime)], check=True, timeout=5)
        sp.run(['mount', '-o', 'remount,bind,ro,nosuid,nodev,noexec', str(mime)], check=True, timeout=5)
        sp.run(['ip', 'link', 'set', 'lo', 'up'], check=True, timeout=4)
        command = [sys.executable, '-B', str(_SCRIPT), *arguments(args), '--private-root', str(root), '--private-worker', 'ui']
        os.execvp('dbus-run-session', ['dbus-run-session', '--config-file', str(root / 'session-bus.conf'), '--', *command])
    require(os.statvfs(root / 'mime-only' / 'mime').f_flag & os.ST_RDONLY, 'Static MIME database is not read-only')
    require(os.environ['XDG_DATA_DIRS'] == str(root / 'mime-only')
            and os.environ['XDG_CONFIG_DIRS'] == str(root / 'empty-config'), 'System XDG defaults leaked into the worker')
    require(os.environ.get('DBUS_SESSION_BUS_ADDRESS', '').startswith('unix:'), 'Private session bus missing')
    with ExitStack() as stack:
        boot_display(stack, root, isolated_socket_dir=True)
        return exercise(args, root, {'outerNamespaces': outer, 'workerNamespaces': current, 'interfaces': sorted(interfaces),
                                    'display': 'private authenticated Xvfb with isolated sockets',
                                    'sessionBus': 'private D-Bus without activation service directories',
                                    'mimeDatabase': 'read-only /usr/share/mime; no system application directories',
                                    'locale': 'zh_CN.UTF-8', 'accessibility': 'read-only AT-SPI; physical X11 input'})


def arguments(args):
    return [part for key in ('app', 'source', 'artifacts', 'samples', 'profile')
            for part in ('--' + key, str(getattr(args, key)))]


def run_profile(args):
    with tempfile.TemporaryDirectory(prefix='gxde-f038-') as temporary:
        root = Path(temporary)
        save(root / 'outer-namespaces.json', namespaces())
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8',
               'HOME': str(root / 'home'), 'USERPROFILE': str(root / 'home'),
               'XDG_CONFIG_DIRS': str(root / 'empty-config'), 'XDG_DATA_DIRS': str(root / 'mime-only'),
               'XDG_CURRENT_DESKTOP': 'F038Private', 'GIO_USE_VFS': 'local', 'GTK_USE_PORTAL': '0',
               'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=' + str(root / 'no-system-bus'),
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'PYTHONDONTWRITEBYTECODE': '1'}
        for directory in ('home', 'empty-config', 'mime-only', 'mime-only/mime'):
            (root / directory).mkdir(mode=0o700)
        for key, directory in (('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'), ('XDG_CACHE_HOME', 'cache'),
                               ('XDG_STATE_HOME', 'state'), ('XDG_RUNTIME_DIR', 'runtime')):
            (root / directory).mkdir(mode=0o700)
            env[key] = str(root / directory)
        (root / 'session-bus.conf').write_text(
            '<busconfig><type>session</type><listen>unix:tmpdir=' + str(root / 'runtime') + '</listen>'
            '<auth>EXTERNAL</auth><policy context="default"><allow own="*"/>'
            '<allow send_destination="*"/><allow receive_sender="*"/></policy></busconfig>\n')
        command = ['unshare', '--user', '--map-root-user', '--net', '--mount', '--propagation', 'private',
                   '--fork', '--kill-child=SIGTERM', sys.executable, '-B', str(_SCRIPT), *arguments(args),
                   '--private-root', str(root), '--private-worker', 'net']
        process = None
        code = 1
        try:
            with (args.artifacts / 'launcher.log').open('wb') as log:
                process = sp.Popen(command, cwd=root, env=env, stdout=log, stderr=log, start_new_session=True)
                code = process.wait(timeout=110)
        except (OSError, sp.TimeoutExpired) as error:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=3)
                except sp.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            save(args.artifacts / 'launcher-error.json', {'type': type(error).__name__, 'message': str(error)})
        result_path = args.artifacts / 'result.json'
        result = json.loads(result_path.read_text(encoding='utf-8')) if result_path.exists() else {
            'schema': _SCHEMA, 'feature': 'F038', 'profile': args.profile, 'status': 'failed',
            'error': {'message': 'Private launch failed; no host desktop, network or associations were used as fallback'}}
        result['exitCode'] = code
        if code != 0:
            result['status'] = 'failed'
        save(result_path, result)
        return result


def main():
    os.umask(0o077)
    if sys.argv[1:2] == ['--record']:
        return record_target(Path(sys.argv[2]), sys.argv[3:])
    if sys.argv[1:2] == ['--probe']:
        return native_probe()
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('app', 'source', 'artifacts'):
        parser.add_argument('--' + key, type=Path, required=True)
    parser.add_argument('--private-worker', choices=('net', 'ui'), help=argparse.SUPPRESS)
    parser.add_argument('--private-root', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--samples', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--profile', choices=('associated', 'missing'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.app = args.app.resolve(strict=True)
    args.source = args.source.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if args.private_worker:
        require(args.private_root is not None and args.samples is not None and args.profile is not None, 'Private worker arguments missing')
        return private_worker(args)
    require(args.private_root is None and args.samples is None and args.profile is None, 'Private arguments are internal to the launcher')
    args.artifacts.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    args.samples = run / 'fixtures.json'
    result = {'schema': _SCHEMA, 'feature': 'F038', 'status': 'incomplete', 'entry': '--portal', 'profiles': {},
              'dependencies': {name: digest(_SCRIPT.with_name(name)) for name in
                               ('portal_external_files.py', 'native_portal.py', 'desktop.py', 'verify.py', 'drag_source.cpp')}}
    try:
        samples = fixtures(run / 'inputs')
        save(args.samples, samples)
        result['fixtures'] = samples
        save(run / 'result.json', result)
        for profile in ('associated', 'missing'):
            args.profile = profile
            args.artifacts = run / profile
            args.artifacts.mkdir(mode=0o700)
            result['profiles'][profile] = run_profile(args)
            save(run / 'result.json', result)
        positive, negative = (result['profiles'][key] for key in ('associated', 'missing'))
        if positive['status'] == negative['status'] == 'passed':
            require(positive['process']['pid'] != negative['process']['pid'], 'Profiles reused a desktop process')
            result['status'] = 'passed'
        else:
            result['status'] = 'failed'
    except Exception as error:
        result.update(status='failed', error={'type': type(error).__name__, 'message': str(error)})
    finally:
        save(run / 'result.json', result)
        print('F038 original result:', run / 'result.json', flush=True)
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
