"""Drive the actual Qt approval card in two private, registered workspaces. No approval RPC client."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
from urllib.parse import urlsplit

from PIL import ImageGrab
from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require, stop


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class ApprovalWindow(_Desktop):
    def main_window(self):
        self.xid = self.window(self.main.pid, 'GXDE AIOS · 桌面工作台', 12, 24, 1536, 940)
        return self.xid

    def crop(self, name, nodes):
        require(int(_run('xdotool', 'getactivewindow')) == int(self.xid)
                and int(_run('xdotool', 'getwindowpid', self.xid)) == self.main.pid, 'Not the owned active Qt window')
        info = _run('xwininfo', '-id', self.xid)
        x, y, width, height = [int(re.search(r'^\s*' + k + r':\s*(-?\d+)', info, re.M)[1]) for k in
                               ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
        boxes = [n.rect for n in nodes]
        require(all(n.visible and x <= a and y <= b and a + w <= x + width and b + h <= y + height
                    for n, (a, b, w, h) in zip(nodes, boxes)), 'An approval control is outside the window')
        bounds = (min(a for a, b, w, h in boxes), min(b for a, b, w, h in boxes),
                  max(a + w for a, b, w, h in boxes), max(b + h for a, b, w, h in boxes))
        path = self.artifacts / name
        with ImageGrab.grab(bbox=bounds, xdisplay=os.environ['DISPLAY']) as shot:
            for a, b, w, h in boxes:
                with shot.crop((a-bounds[0], b-bounds[1], a+w-bounds[0], b+h-bounds[1])).convert('L') as region:
                    low, high = region.getextrema()
                    require(high - low >= 24, 'Control has no visible foreground in the screen crop')
            shot.save(path)
        return {'file': name, 'sha256': digest(path), 'rect': bounds, 'pid': self.main.pid, 'xid': self.xid}

    def choose(self, case):
        self.click('工作区筛选')
        self.click('筛选工作区：' + case['workspaceTitle'])
        self.click('打开会话：' + case['title'])
        self.find('当前会话：' + case['title'])


def exercise(args, root, proof):
    outer = json.loads((root / 'namespaces.json').read_bytes())
    own = {key: os.readlink('/proc/self/ns/' + key) for key in outer}
    require(all(own[k] != outer[k] for k in outer) and not os.environ.get('DISPLAY')
            and not os.environ.get('WAYLAND_DISPLAY') and Path(os.environ['HOME']).parent == root
            and os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:')
            and {row['ifname'] for row in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))} == {'lo'},
            'No personal display, bus or network fallback')
    require(not any(any(tag.startswith(('shared:', 'master:')) for tag in row.split(' - ')[0].split()[6:])
                    for row in Path('/proc/self/mountinfo').read_text().splitlines()), 'Expected private mount propagation')
    sockets = root / 'x11'; sockets.mkdir(); sockets.chmod(0o1777)
    sp.run(['mount', '--bind', sockets, '/tmp/.X11-unix'], check=True, timeout=5)
    require(os.path.samefile(sockets, '/tmp/.X11-unix'), 'X socket is not isolated')
    proof['isolation'] = {'outer': outer, 'private': own, 'interfaces': ['lo']}
    with ExitStack() as stack:
        boot_display(stack, root, isolated_socket_dir=True)
        home = root / 'host'; home.mkdir(mode=0o700)
        receipts = args.artifacts / 'host'; receipts.mkdir(mode=0o700)
        host = sp.Popen([args.node, args.host, home, receipts], cwd=home,
                        env=dict(os.environ, HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'),
                                 DSH_AGENTS_HOME=str(home/'agents'), PATH=str(args.node.parent)+':/usr/bin:/bin'),
                        stdin=sp.PIPE, stdout=sp.PIPE, stderr=stack.enter_context((root/'host.stderr').open('wb')))
        stack.callback(stop, host)
        proof['phase'] = 'host-ready'
        require(line(host.stdout.fileno(), 35) == 'F101_READY', 'Native Host did not announce readiness')
        ready = json.loads((home/'ready.json').read_bytes())
        origin = urlsplit(ready['launchUrl'])
        require(origin.scheme == 'http' and origin.hostname == '127.0.0.1' and origin.port and not origin.username,
                'Expected our private authenticated loopback host')
        cases = ready['cases']; a, b = cases['a'], cases['b']
        require(all(a[k] and a[k] != b[k] for k in ('workspacePath','workspaceId','sessionId','callId','title'))
                and all(Path(v['workspacePath']).resolve().parent == home for v in (a,b)), 'Unbound workspace identities')

        def observe():
            host.stdin.write(b'observe\n'); host.stdin.flush()
            return json.loads(line(host.stdout.fileno(), 6))['cases']

        work = root / 'ui'; work.mkdir(mode=0o700); _private_environment(work)
        ui = ApprovalWindow(args.app, args.source, work, {}, ready, args.artifacts)
        ui_lifetime = stack.enter_context(ExitStack())
        ui_lifetime.callback(ui.close)
        ui.env.update(LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
        proof['phase'] = 'desktop'; ui.start()
        exe = Path('/proc')/str(ui.main.pid)/'exe'
        require(os.path.samefile(exe, args.app), 'Not the frozen shipping executable')
        proof['desktop'] = {'pid':ui.main.pid, 'sha256':digest(exe), 'argv':['--chat']}
        for key, button, outcome, status in [('a','允许这一次','allowed-once','已允许这一次'),
                                              ('b','拒绝','rejected','已拒绝，未执行此操作')]:
            case = cases[key]
            proof['phase'] = key+'-select'; ui.choose(case)
            record = proof['cases'][key] = {'workspaceId':case['workspaceId'], 'workspacePath':case['workspacePath'],
                                            'sessionId':case['sessionId'], 'callId':case['callId'], 'title':case['title']}
            before = observe(); record['before'] = before[key]
            require(before[key]['asked'] == before[key]['dispatched'] == before[key]['reads'] == 0
                    and before[key]['decided'] is None, 'This workspace already executed or consumed an answer')
            if key == 'b':
                require(before['a']['ended'] and before['a']['reads'] == 1 and before['a']['decided'] == 'allowed-once',
                        'First workspace was not independently settled before the switch')
            require(ui.find('消息草稿').text == '', 'Fresh session has a draft')
            ui.click('消息草稿', action=False)
            _run('xdotool','type','--clearmodifiers','--delay','1','--',case['prompt'])
            require(ui.find('消息草稿').text == case['prompt'], 'Unexpected prompt before real send')
            ui.click('发送'); proof['phase'] = key+'-pending'
            ui.find('需要你的许可'); ui.find('工具：read')
            reason = ui.wait('request bound to displayed directory and file', lambda: next((n for n in ui.nodes()
                if case['workspacePath'] in (n.text or n.name) and 'note.txt' in (n.text or n.name)), None))
            allow = ui.find('允许这一次', action=True); deny = ui.find('拒绝', action=True)
            record['reason'] = reason.text or reason.name
            record['pendingScreen'] = ui.crop(key+'-approval.png', [reason,allow,deny]); pending = observe()[key]
            require(pending['workspaceId'] == case['workspaceId'] and pending['sessionId'] == case['sessionId']
                    and pending['callId'] == case['callId'] and pending['asked'] == 1 and pending['approvalId']
                    and pending['decided'] is None and pending['dispatched'] == pending['reads'] == 0 and not pending['ended'],
                    'Missing a live, unconsumed approval for this exact read; not submitting any answer')
            if key == 'b':
                require(pending['approvalId'] != proof['cases']['a']['pending']['approvalId'], 'Approval was reused')
            record['pending'] = pending
            ui.find('当前会话：' + case['title']); ui.click(button); record['decisionButton'] = button
            proof['phase'] = key+'-decision'
            confirmed = ui.find(status)
            record['confirmed'] = confirmed.text or confirmed.name
            record['decisionScreen'] = ui.crop(key+'-decision.png', [confirmed])
            def ended():
                current = observe()[key]
                return current if current['ended'] else None
            final = ui.wait('native terminal decision and readback', ended, 20); record['final'] = final
            require(final['decided'] == outcome and final['asked'] == 1 and final['approvalId'] == pending['approvalId']
                    and final['dispatched'] == final['reads'] == (1 if key == 'a' else 0), 'Wrong post-approval effects')
            if key == 'b':
                require('the user rejected tool "read"' in final['resultText'], 'Host result did not explain the denial')
        proof['phase'] = 'shutdown'
        # Release the actual client connection before stopping its Host. communicate also sends EOF.
        ui_lifetime.close()
        host.communicate(input=b'quit\n', timeout=15)
        code = host.returncode
        proof['hostExit'] = code
        require(code == 0 and json.loads((receipts/'receipt.json').read_bytes())['status'] == 'passed', 'Native proof failed')
        proof.update(status='passed', phase='complete')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('app','source','node','host','artifacts'): parser.add_argument('--'+field, required=True, type=Path)
    parser.add_argument('--sdk', type=Path, help='Private GXTK7 installation prefix (otherwise use installed Qt modules)')
    parser.add_argument('--worker', type=Path); args=parser.parse_args(); os.umask(0o077)
    for field in ('app','source','node','host'): setattr(args,field,getattr(args,field).resolve(strict=True))
    if args.worker:
        proof={'feature':'F101','status':'failed','phase':'isolation','cases':{}}
        try: exercise(args,args.worker,proof)
        except Exception as err:
            proof['error']={'type':type(err).__name__, 'message':str(err) if isinstance(err,AssertionError) else type(err).__name__}
            raise
        finally:
            (args.artifacts/'result.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return
    args.artifacts.mkdir(parents=True,exist_ok=True); output=Path(tempfile.mkdtemp(prefix='run-',dir=args.artifacts.resolve()))
    print('F101 window artifacts:', output, flush=True)
    with tempfile.TemporaryDirectory(prefix='f1-',dir='/tmp') as isolated:
        root=Path(isolated)
        (root/'namespaces.json').write_text(json.dumps({k:os.readlink('/proc/self/ns/'+k) for k in ('user','mnt','net')}))
        env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8',
             'QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software','PYTHONDONTWRITEBYTECODE':'1','CI':'1',
             'DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true','DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+isolated+'/no-system'}
        if args.sdk:
            lib = args.sdk.resolve(strict=True) / 'lib'
            imports = lib / 'qt6/qml'
            (imports / 'QtQuick/Controls/Gxde/qmldir').resolve(strict=True)
            env.update(QML_IMPORT_PATH=str(imports), LD_LIBRARY_PATH=str(lib))
        for key in ('HOME','XDG_DATA_HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR'):
            dest=root/key; dest.mkdir(mode=0o700); env[key]=str(dest)
        sp.run(['unshare','--user','--map-root-user','--mount','--propagation','private','--net','--fork','--kill-child=KILL',
                'sh','-ec','ip link set lo up; exec dbus-run-session -- "$@"','private-f101',sys.executable,'-B',
                Path(__file__).resolve(),'--worker',root,'--app',args.app,'--source',args.source,'--node',args.node,
                '--host',args.host,'--artifacts',output],cwd=root,env=env,check=True,timeout=145)


if __name__ == '__main__':
    main()
