#!/usr/bin/env python3
"""F089: two disposable profiles, installed Qt and DSH, no external network or input."""
import argparse
from contextlib import ExitStack
from hashlib import file_digest
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess as sp
import sys
import traceback


def check(test, label):
    if not test:
        raise AssertionError(label)


def digest(path):
    with path.open('rb') as file:
        return file_digest(file, 'sha256').hexdigest()


def inside():
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _Desktop, _private_environment, _run
    from attachments.verify import boot_display, line, stop
    from context_window.window import Window, area
    from panel_reading.window import active_owned
    from settings_keyboard_x11 import SettingsAccessibility
    from PIL import ImageGrab

    check(all(os.readlink('/proc/self/ns/' + k) != os.environ['OUTER_' + k.upper()] for k in ('net','mnt','pid'))
          and {n for _, n in socket.if_nameindex()} == {'lo'} and not os.environ.get('DISPLAY'), 'isolated')
    root = Path('/tmp/search-test')
    root.mkdir(mode=0o700)
    dest = root / 'selection.json'
    app, out = Path('/mnt/app'), Path('/mnt/out')
    keys = {p: secrets.token_hex(24) for p in ('source','destination')}
    check(keys['source'] != keys['destination'], 'distinct-keys')
    service = os.environ['SEARCH_SERVICE']
    report = {'passed': False, 'stage': 'start', 'service': service, 'checks': {}, 'exits': {},
              'elf': digest(app), 'manifest': digest(Path('/mnt/runtime/gxde-host-runtime.json'))}

    def stage(name):
        report['stage'] = name
        (out/'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')

    class Labels(SettingsAccessibility):
        def _call(self, bus, path, interface, method, *args):
            if interface == 'org.a11y.atspi.Text' and method == 'GetText':
                return ''  # Never read the contents of an editor.
            return super()._call(bus, path, interface, method, *args)

    class Settings(Window):
        def node(self, name, role=None):
            rows = [n for n in self.ui.accessibility.nodes(self.ui.main.pid, role=role)
                    if n.name == name and n.states & (1 << 30)]
            check(len(rows) <= 1, 'unique-control')
            return rows[0] if rows else None

        def press(self, name):
            stage(self.phase + ':' + name)
            self.ui.wait('enabled action', lambda: (n := self.node(name)) and 'Action' in n.interfaces and n.enabled)
            self.click(name)

        def open_search(self):
            self.key('ctrl+comma')
            self.wait_for_dialog('settings')
            self.ui.accessibility.title = '工作台设置'
            self.click('模型请求', 'list item')
            # Both preceding asynchronous controls can move the disclosure.
            self.ui.find('已读取宿主：尚无已管理账号。可添加 OpenAI 兼容账号。')
            self.ui.wait('current model', lambda: any(n.name.startswith('当前请求设置模型：') for n in self.ui.nodes()))
            self.press('搜索授权')
            self.ui.wait('search section opened', lambda: any(n.name.startswith('搜索服务：') for n in self.ui.nodes()))
            if os.environ.get('F089_VIEWS') == '1':
                check(active_owned(self.ui, self.xid), 'owned-search-page')
                ImageGrab.grab(bbox=area(self.xid)).save(out/(self.phase+'-overview.png'))

        def type_owned(self, text):
            check(active_owned(self.ui, _run('xdotool','getactivewindow')), 'owned-input')
            sp.run(['xdotool','type','--clearmodifiers','--delay','2','--file','-'], input=text.encode(),
                   check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=6)

        def authorize(self):
            self.ui.find('尚未保存搜索密钥')
            # Qt can omit password editors from AT-SPI. Reopen the section to
            # verify the saved binding and start at the actual disclosure control.
            self.press('搜索授权')
            self.ui.absent('尚未保存搜索密钥')
            self.press('搜索授权')
            self.ui.find('尚未保存搜索密钥')
            check(self.node('搜索授权').states & (1 << 12), 'disclosure-focus')
            self.key('Tab')
            check(active_owned(self.ui, self.xid) and not self.node('搜索授权').states & (1 << 12), 'protected-focus')
            self.type_owned(keys[self.phase])
            self.press('保存搜索密钥')
            self.ui.find('搜索密钥已保存')
            check(not self.node('保存搜索密钥').enabled, 'input-cleared')

        def view(self, name):
            # Capture only this application's cleared settings page, never the chooser or typed key.
            check(active_owned(self.ui, self.xid), 'owned-view')
            check(not self.node('保存搜索密钥').enabled, 'no-draft')
            if os.environ.get('F089_VIEWS') == '1':
                ImageGrab.grab(bbox=area(self.xid)).save(out/(self.phase+'-'+name+'.png'))

        def transfer(self, action, file):
            self.press(action)
            def picker():
                xid = _run('xdotool','getactivewindow')
                return xid if xid != self.xid and active_owned(self.ui, xid) and action in _run('xdotool','getwindowname',xid) else None
            self.ui.wait('owned picker', picker)
            self.ui.key('ctrl+l')
            self.ui.key('ctrl+a')
            self.type_owned(str(file))
            self.ui.key('Return')
            self.ui.wait('selection returned', lambda: active_owned(self.ui, self.xid))

        def export(self):
            self.transfer('导出搜索设置', dest)
            self.ui.find('搜索设置已导出，目标宿主需单独授权。')
            patch = dest.read_bytes()
            check(all(v.encode() not in patch for v in keys.values()), 'no-key-in-export')

    def run_profile(stack, phase):
        hp = root/phase
        hp.mkdir(mode=0o700)
        rd, wr = os.pipe()
        stack.callback(os.close, rd)
        env = {k:v for k,v in os.environ.items() if k not in ('DISPLAY','XAUTHORITY','AT_SPI_BUS_ADDRESS','DBUS_SESSION_BUS_ADDRESS')}
        env.update(HOME=str(hp), USERPROFILE=str(hp), DSH_HOME=str(hp/'dsh'), DSH_AGENTS_HOME=str(hp/'agents'), F089_PIPE_FD=str(wr))
        try:
            host = sp.Popen(['/mnt/runtime/node_modules/node/bin/node','/mnt/tests/search_authorization/host.mjs'],
                            cwd=hp, env=env, pass_fds=(wr,), stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        finally:
            os.close(wr)
        stack.callback(stop, host)

        def send(message):
            host.stdin.write((message+'\n').encode())
            host.stdin.flush()

        def probe(label, command):
            stage(phase + ':' + label)
            send(command)
            row = json.loads(line(rd, 15))
            check(row['received'] == (command != 'denied') and row['modelIsolated'] and row['nonSecretSettings'], 'provider-observation')
            check(row['set'] == (0 if command == 'denied' and label == 'before' else 1)
                  and row['update'] == 1 and row['unset'] == int(label == 'removed')
                  and not row['rejected'], 'single-explicit-writes')
            report['checks'][phase + ':' + label] = row

        send(json.dumps({'phase':phase, 'key':keys[phase], 'service':service}))
        ready = json.loads(line(rd, 35))
        check(ready['shared'], 'initial-shared-reference')
        work = root/('qt-'+phase)
        work.mkdir(mode=0o700)
        ui = _Desktop(app, app, work, {}, {}, work)
        ui.accessibility.close()
        ui.accessibility = Labels()
        stack.callback(ui.accessibility.close)
        ui.main = sp.Popen([app,'--chat'], env=dict(ui.env, GXDE_DSH_LAUNCH_URL=ready['link']),
                           cwd=work, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        stack.callback(stop, ui.main)
        xid = ui.window(ui.main.pid, '小埃同学', 14, 35, 1180, 780)
        check(Path('/proc',str(ui.main.pid),'exe').samefile(app), 'installed-qt')
        _run('xdotool','windowactivate','--sync',xid)
        window = Settings(ui, xid)
        window.phase = phase
        window.open_search()
        if phase == 'source':
            window.press('启用独立搜索授权')
        else:
            invalid = root/'not-search.json'
            invalid.write_text('[{"id":"web","config":{"searchProvider":"other"}}]')
            window.transfer('导入搜索设置', invalid)
            ui.find('请选择同一搜索服务导出的无密设置文件。')
            window.transfer('导入搜索设置', dest)
        ui.find('尚未保存搜索密钥')
        window.view('empty')
        probe('before', 'denied')
        window.authorize()
        window.view('saved')
        probe('saved', 'allowed')
        if phase == 'source':
            window.export()
            probe('exported', 'exported')
            # Keep the source authorized and its receivers alive throughout import.
            stage('destination:startup')
            with ExitStack() as target:
                run_profile(target, 'destination')
            _run('xdotool','windowactivate','--sync',window.xid)
            probe('still-authorized', 'allowed')
        window.press('移除搜索密钥')
        window.press('取消移除')
        probe('cancel', 'allowed')
        window.press('移除搜索密钥')
        window.press('确认移除搜索密钥')
        ui.find('搜索密钥已移除')
        window.view('removed')
        probe('removed', 'denied')
        window.close_dialog()
        ui.accessibility.title = None
        window.key('alt+F4')
        report['exits'][phase+'Qt'] = ui.main.wait(12)
        send('quit')
        report['exits'][phase+'Host'] = host.wait(15)
        check(ui.main.returncode == host.returncode == 0, 'process-exits')
        for f in ui.home.rglob('*'):
            if f.is_file() and not f.is_symlink():
                data = f.read_bytes()
                check(not any(k.encode() in data for k in keys.values()), 'no-qt-key-on-disk')

    try:
        with ExitStack() as life:
            boot_display(life,root,isolated_socket_dir=True,screen_size=(1800,1200))
            _private_environment(root)
            stage('source:startup')
            with ExitStack() as stack:
                run_profile(stack, 'source')
        report['passed'] = True
        stage('complete')
    except Exception as error:
        # Never print a child response, field value, launch link, or exception message.
        report['failure'] = {'type':type(error).__name__, 'lines':[f.lineno for f in traceback.extract_tb(error.__traceback__)]}
        stage(report['stage'])
        raise SystemExit(1) from None


def main():
    if sys.argv[1:] == ['--inside']:
        return inside()
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('app','sdk','runtime','rootfs','output'):
        parser.add_argument('--'+flag,type=Path,required=True)
    parser.add_argument('--service',choices=('deepseek-official','deepseek-search-api'),default='deepseek-official')
    parser.add_argument('--views',action='store_true',help='Private server-only views of cleared controls')
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(parents=True,exist_ok=False)
    cmd = ['bwrap','--unshare-all','--new-session','--die-with-parent','--cap-drop','ALL','--clearenv',
           '--ro-bind',args.rootfs.resolve(strict=True),'/', '--dev','/dev','--proc','/proc',
           '--tmpfs','/dev/shm','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/mnt',
           '--ro-bind',args.sdk.resolve(strict=True),'/mnt/sdk','--ro-bind',args.runtime.resolve(strict=True),'/mnt/runtime',
           '--ro-bind',args.app.resolve(strict=True),'/mnt/app','--ro-bind',Path(__file__).resolve().parents[1],'/mnt/tests',
           '--bind',args.output.resolve(),'/mnt/out','--chdir','/tmp']
    env = {'HOME':'/tmp/home','XDG_RUNTIME_DIR':'/tmp/run','PATH':'/usr/bin:/bin','LD_LIBRARY_PATH':'/mnt/sdk/lib',
           'QML_IMPORT_PATH':'/mnt/sdk/lib/qt6/qml','QT_QUICK_BACKEND':'software','QT_QPA_PLATFORM':'xcb',
           'QT_ACCESSIBILITY':'1','QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1','DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus',
           'DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true','SEARCH_SERVICE':args.service,'F089_VIEWS':str(int(args.views)),
           **{'OUTER_'+k.upper():os.readlink('/proc/self/ns/'+k) for k in ('net','mnt','pid')}}
    for k,v in env.items():cmd += ['--setenv',k,v]
    cmd += ['--','/bin/sh','-ec','umask 077; mkdir -p /tmp/home /tmp/run /tmp/locales /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix; '
            'localedef --no-archive -i zh_CN -f UTF-8 /tmp/locales/zh_CN.UTF-8; export LOCPATH=/tmp/locales LANG=zh_CN.UTF-8 LC_ALL=zh_CN.UTF-8; '
            'exec dbus-run-session -- python3 -B /mnt/tests/search_authorization/window.py --inside']
    return sp.run(cmd,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=180).returncode


if __name__ == '__main__':
    sys.exit(main())
