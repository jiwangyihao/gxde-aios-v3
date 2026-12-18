#!/usr/bin/env python3
"""Opt-in MCP acceptance using an extracted Desktop ELF and its unchanged packaged Host.
Run as an ordinary user in a disposable network/PID/mount namespace with private /tmp.
No application rebuild, replacement controller, readiness injection or permission grants.
"""
from __future__ import annotations
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'attachments'))
from desktop import _Desktop, _Accessibility, _private_environment, _run
from verify import boot_display, stop
sys.path.insert(0, str(HERE / 'f115'))
from settings_x11 import private_bus
from PIL import ImageGrab

CASES = ('missing-pair', 'non-executable-pair', 'activation-pair', 'all-unavailable',
         'all-activation', 'ordinary-engine', 'required-failure')
READ, SAVE = '读取本机 MCP 配置', '保存并禁用'
START, RESTART, STOP = '启动本机引擎', '重启本机引擎', '停止本机引擎'


def require(value, message):
    if not value:
        raise AssertionError(message)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def until(label, predicate, seconds=20):
    deadline = time.monotonic() + seconds
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, 'Timed out: ' + label)
        time.sleep(.08)


class UI(_Desktop):
    def __init__(self, app, root):
        self.app, self.work = app, root
        self.env = dict(os.environ)
        self.main = self.drag_source = None
        self.evidence = {'windows': []}
        self.accessibility = _Accessibility()
        self.log = (root / 'desktop.log').open('wb')
        self.main = sp.Popen([str(app), '--chat'], cwd=root, env=self.env, stdin=sp.DEVNULL,
                             stdout=self.log, stderr=self.log)
        self.wait('candidate process', lambda: Path(f'/proc/{self.main.pid}/exe').exists())
        require(Path(f'/proc/{self.main.pid}/exe').resolve() == app, 'Not the supplied package ELF')
        require(sha(f'/proc/{self.main.pid}/exe') == sha(app), 'Executing ELF differs from package')
        self.xid = self.window(self.main.pid, '小埃同学', 10, 20, 1450, 920)
        self.find('连接 DSH', action=True)

    def tab(self, name):
        def target():
            nodes = [n for n in self.accessibility.nodes(self.main.pid, role='list item') if n.visible and n.name == name]
            require(len(nodes) <= 1, 'Ambiguous settings tab')
            return nodes[0] if nodes else None
        node = self.wait('settings tab ' + name, target)
        x, y, w, h = node.rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', '1')

    def reveal(self, name):
        def visible():
            matches = [n for n in self.nodes() if n.name == name and n.rect[2] > 0 and n.rect[3] > 0]
            if not matches:
                return False
            node = matches[0]
            active = _run('xdotool', 'getactivewindow')
            require(int(_run('xdotool', 'getwindowpid', active)) == self.main.pid, 'Foreign active window')
            geometry = dict(row.split('=', 1) for row in _run('xdotool', 'getwindowgeometry', '--shell', active).splitlines())
            x, y, w, h = (int(geometry[key]) for key in ('X', 'Y', 'WIDTH', 'HEIGHT'))
            nx, ny, nw, nh = node.rect
            if x <= nx and nx + nw <= x + w and y <= ny and ny + nh <= y + h:
                return node
            _run('xdotool', 'mousemove', x + 3*w//4, y + h//2, 'click', '5' if ny + nh > y + h else '4')
            return False
        return self.wait('complete control ' + name, visible)

    def press_control(self, name):
        self.reveal(name)
        previous, stable = None, 0
        def settled():
            nonlocal previous, stable
            node = self.find(name, action=True)
            stable = stable + 1 if node.rect == previous else 0
            previous = node.rect
            return node if stable >= 2 else None
        node = self.wait('settled ' + name, settled)
        x, y, w, h = node.rect
        _run('xdotool', 'mousemove', x + w//2, y + h//2, 'click', '1')

    def mcp(self, opening=False):
        if opening:
            self.click('连接 DSH')
        self.tab('MCP stdio')
        self.press_control(READ)
        self.find('已读取本机配置；只显示名称和设置状态，不代表工具已加载。')

    def configure(self, entries):
        # The production Read action focuses its password editor; Qt 6.8 may hide its name.
        self.find(SAVE)
        self.key('ctrl+a')
        body = json.dumps(entries, ensure_ascii=True, separators=(',', ':')).encode()
        sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '1', '--file', '-'], input=body, check=True, timeout=15)
        self.press_control(SAVE)
        for name in ('f115_note', 'f115_peer'):
            self.find(name + ' · 已禁用')
        require(not self.node_children(), 'Saving started the Host')
        for name in ('f115_note', 'f115_peer'):
            self.press_control('启用 ' + name)
            self.find('确认启用', action=True)
            self.press_control('确认启用')
            self.find(name + ' · 已启用')

    def node_children(self):
        result = []
        path = Path(f'/proc/{self.main.pid}/task/{self.main.pid}/children')
        for pid in map(int, path.read_text().split()):
            try:
                executable = Path(f'/proc/{pid}/exe').resolve(strict=True)
                if executable == Path(self.env['GXDE_MCP_TEST_NODE']):
                    result.append(pid)
            except (FileNotFoundError, ProcessLookupError):
                pass
        return result

    def start_engine(self):
        self.tab('引擎连接')
        self.press_control(START)
        self.find(STOP, action=True)
        self.find(RESTART, action=True)
        return self.wait('owned direct Host', lambda: self.node_children())[0]

    def restart_engine(self, old_pid):
        self.tab('引擎连接')
        self.press_control(RESTART)
        self.wait('replacement direct Host', lambda: self.node_children() and old_pid not in self.node_children())
        self.find(RESTART, action=True)
        return self.node_children()[0]

    def stop_engine(self):
        self.tab('引擎连接')
        self.press_control(STOP)
        self.find(START, action=True)
        self.wait('Host exit', lambda: not self.node_children())

    def capture_window(self, path):
        active = _run('xdotool', 'getactivewindow')
        require(int(_run('xdotool', 'getwindowpid', active)) == self.main.pid, 'Not an application window')
        geometry = dict(row.split('=', 1) for row in _run('xdotool', 'getwindowgeometry', '--shell', active).splitlines())
        x, y, w, h = (int(geometry[key]) for key in ('X', 'Y', 'WIDTH', 'HEIGHT'))
        ImageGrab.grab(bbox=(x, y, x+w, y+h)).save(path)

    def finish(self):
        self.key('Escape')
        self.absent('引擎连接')
        _run('xdotool', 'windowactivate', '--sync', self.xid)
        self.key('alt+F4')
        code = self.main.wait(timeout=10)
        self.log.close()
        self.accessibility.close()
        return code

    def cleanup(self):
        if self.main.poll() is None:
            stop(self.main)
        self.log.close()
        self.accessibility.close()


def probe(root, call=False):
    try:
        port = json.loads((root / 'probe.json').read_text())['port']
        with socket.create_connection(('127.0.0.1', port), timeout=1) as peer:
            peer.settimeout(7)
            peer.sendall(json.dumps({'call': call}).encode() + b'\n')
            reply = b''
            while b'\n' not in reply:
                chunk = peer.recv(65536)
                if not chunk:
                    return None
                reply += chunk
            result = json.loads(reply)
            require(result.get('ok'), 'Native tool dispatcher probe failed')
            return result
    except (FileNotFoundError, ConnectionError, OSError):
        return None


def environment(root, host):
    for key, name in {'HOME':'home', 'USERPROFILE':'home', 'DSH_HOME':'dsh', 'DSH_AGENTS_HOME':'agents',
                      'XDG_CONFIG_HOME':'config', 'XDG_DATA_HOME':'data', 'XDG_CACHE_HOME':'cache',
                      'XDG_STATE_HOME':'state', 'XDG_RUNTIME_DIR':'runtime', 'TMPDIR':'tmp'}.items():
        path = root / name
        path.mkdir(mode=0o700, exist_ok=True)
        os.environ[key] = str(path)
    os.environ.update(GXDE_MCP_TEST_CASE=str(root), GXDE_MCP_TEST_NODE=str(host/'node_modules/node/bin/node'),
                      QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_SCALE_FACTOR='1',
                      QT_ACCESSIBILITY='1', QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1', GTK_USE_PORTAL='0',
                      LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', LANGUAGE='zh_CN',
                      DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true', NO_PROXY='*')
    for key in ('NODE_OPTIONS', 'NODE_PATH', 'GXDE_DSH_NODE', 'GXDE_DSH_CLI', 'WAYLAND_DISPLAY'):
        os.environ.pop(key, None)


def scenario(args, name):
    root = args.root / name
    root.mkdir(mode=0o700)
    environment(root, args.host)
    disabled = ('session-title-llm','llm-deepseek','llm-deepseek-account','llm-pi-ai', 'web-search-deepseek',
                'web-deepseek-api','web-fetch-http','session-telemetry-otel','desktop-product-telemetry',
                'product-analytics','workspace-changes','directory-picker','open-in-app')
    patches = [{'id': value, 'disabled': True} for value in disabled]
    patches += [{'id':'web-runtime','config':{'openBrowser':False,'surfaceContext':False}},
                {'id':'session-controller','config':{'nativeOpen':False}},
                {'insert':[{'id':'r127-mcp-probe','name':(HERE/'mcp_startup_probe.mjs').as_uri()}]}]
    if name == 'required-failure':
        patches.append({'id':'webserver','disabled':{'__jsExpr':"(() => { throw new Error('Synthetic required startup failure'); })()"}})
    home_patch = root/'dsh/cordis.patch.yml'
    home_patch.write_text(json.dumps(patches))
    original_home = sha(home_patch)
    result = {'case':name,'functionalPass':False,'desktopSha256':sha(args.app),'cleanup':{}}
    ui = UI(args.app, root)
    result['desktopPid'] = ui.main.pid
    try:
        if name == 'required-failure':
            ui.click('连接 DSH')
            ui.tab('引擎连接')
            ui.press_control(START)
            ui.wait('fatal engine error', lambda: any('代码 1' in (n.name+n.text) for n in ui.nodes()))
            ui.find(START, action=True)
            require(not ui.node_children(), 'Required failure left an owned Host')
            result['requiredFailureExitCode'] = 1
            ui.capture_window(root/'required-failure.png')
        elif name == 'ordinary-engine':
            ui.click('连接 DSH')
            pid = ui.start_engine()
            until('stock readiness', lambda: probe(root))
            ui.key('Escape')
            ui.absent('引擎连接')
            ui.click('新会话')
            ui.find('新建 Chat 会话')
            workspace = root/'chat-workspace'
            workspace.mkdir(mode=0o700)
            sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '1', '--file', '-'],
                   input=str(workspace).encode(), check=True, timeout=5)
            ui.press_control('确认')
            ui.find('这个会话还没有消息\n描述你的问题，或添加文件开始协作。')
            result.update(hostPid=pid, actualUiSessionCreateAndRead=True)
            ui.capture_window(root/'ordinary-engine.png')
            ui.click('设置')
            ui.stop_engine()
        else:
            healthy = name not in ('all-unavailable','all-activation')
            activation = name in ('activation-pair','all-activation')
            sample = (HERE/'f115/readonly.mjs').read_bytes()
            recoverable = root/'recoverable.mjs'
            recoverable.write_bytes(b'process.exit(41);\n')
            executable = root/'stdio-service'
            executable_body = b'#!'+os.fsencode(os.environ['GXDE_MCP_TEST_NODE'])+b'\n'+sample
            executable.write_bytes(executable_body)
            executable.chmod(0o700)
            entries=[]
            for service, bad in (('f115_note',not healthy),('f115_peer',True)):
                direct = bad and not activation
                entries.append({'name':service,'command':str(executable) if direct else os.environ['GXDE_MCP_TEST_NODE'],
                    'args':['--stdio','public-note'] if direct else [str(recoverable) if bad else str(HERE/'f115/readonly.mjs'),'--stdio','public-note'],
                    'env':{'F115_SAMPLE':'public','F115_PAIR_SERVICE':service}})
            ui.mcp(opening=True)
            ui.configure(entries)
            patch = root/'dsh/gxde-desktop-mcp-stdio.json'
            saved = patch.read_bytes()
            if not activation:
                if name == 'non-executable-pair': executable.chmod(0o600)
                else: executable.unlink()
            pid = ui.start_engine()
            expected = ['mcp__f115_note__public_note'] if healthy else []
            before = until('expected real tools', lambda: (value if (value:=probe(root)) and value['names']==expected else None))
            before = probe(root, call=healthy)
            require(before is not None and len(before['notes']) == int(healthy), 'Healthy native MCP call failed')
            ui.mcp()
            ui.wait('row failures', lambda: len([n for n in ui.nodes() if n.name.startswith('MCP stdio 启动失败')]) == (1 if healthy else 2))
            for service in ('f115_note','f115_peer'): ui.find(service+' · 已启用')
            require(patch.read_bytes()==saved, 'Startup rewrote MCP configuration')
            warning = next(n.name for n in ui.nodes() if n.name.startswith('MCP stdio 启动失败'))
            ui.reveal(warning)
            ui.capture_window(root/'failed.png')
            if activation: recoverable.write_bytes(sample)
            else:
                executable.write_bytes(executable_body)
                executable.chmod(0o700)
            require(probe(root)['names']==expected, 'Unexpected automatic retry after repair')
            replacement = ui.restart_engine(pid)
            ui.mcp()
            after = until('both recovered tools', lambda: (value if (value:=probe(root)) and value['names']==['mcp__f115_note__public_note','mcp__f115_peer__public_note'] else None))
            after = probe(root, call=True)
            require(after and len(after['notes'])==2, 'Recovered native MCP calls failed')
            require(not any(n.name.startswith('MCP stdio 启动失败') for n in ui.nodes()), 'Stale row failure after restart')
            require(patch.read_bytes()==saved, 'Recovery rewrote MCP configuration')
            ui.capture_window(root/'recovered.png')
            result.update(hostPid=pid,replacementHostPid=replacement,before=before,after=after,
                          savedConfigurationSha256=hashlib.sha256(saved).hexdigest(),savedConfigurationUnchanged=True,
                          savedEnablesPreserved=True,automaticRetry=False)
            ui.stop_engine()
        require(sha(home_patch)==original_home, 'Native home patch was rewritten')
        result['functionalPass']=True
        result['cleanup']['desktopExitCode']=ui.finish()
        require(result['cleanup']['desktopExitCode']==0,'Desktop did not close normally')
    except Exception as error:
        result['error']={'type':type(error).__name__,'message':str(error)}
        try: ui.capture_window(root/'failure-state.png')
        except Exception: pass
        ui.cleanup()
    (root/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    require(result['functionalPass'] and result['cleanup'].get('desktopExitCode')==0, 'Case failed: '+name)
    print('PASS '+name,flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',type=Path,required=True)
    parser.add_argument('--host',type=Path,required=True)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--case',choices=CASES)
    args=parser.parse_args()
    os.umask(0o077)
    require(os.getuid()!=0,'Run the actual candidate as an ordinary user')
    args.app=args.app.resolve(strict=True); args.host=args.host.resolve(strict=True)
    args.root=args.root.resolve(strict=True)
    require(args.root==Path('/tmp/demo'),'A private short synthetic root is required')
    require({row['ifname'] for row in json.loads(sp.check_output(['ip','-j','link','show']))}=={'lo'},'Private loopback-only network required')
    os.environ['GXDE_MCP_TEST_ROOT']=str(args.root)
    launch_home=args.root/'launcher-home'; launch_home.mkdir(mode=0o700)
    os.environ.update(HOME=str(launch_home),XDG_RUNTIME_DIR=str(launch_home),LANG='C.UTF-8',LC_ALL='C.UTF-8')
    with ExitStack() as stack:
        bus,_=private_bus(stack,args.root,'session-bus')
        os.environ['DBUS_SESSION_BUS_ADDRESS']=bus
        os.environ['DBUS_SYSTEM_BUS_ADDRESS']='unix:path=/tmp/demo/no-system-bus'
        boot_display(stack,args.root,isolated_socket_dir=True,screen_size=(1600,1000))
        _private_environment(args.root)
        for name in (args.case,) if args.case else CASES:
            scenario(args,name)

if __name__=='__main__':
    main()
