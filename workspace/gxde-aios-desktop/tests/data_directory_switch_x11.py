#!/usr/bin/env python3
"""Exercise the shipping Settings and Todo windows with one generated row and a private display/bus."""
from contextlib import ExitStack
from pathlib import Path
import argparse
import ctypes
import errno
import hashlib
import json
import os
import subprocess as sp
import sys
import tempfile

from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, require


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def snapshot(path):
    st = path.stat()
    return {'sha256': digest(path), 'inode': st.st_ino, 'size': st.st_size, 'mtimeNs': st.st_mtime_ns}


def load(path):
    return json.loads(path.read_bytes())


def todo(path, sample, done, expected_id=None):
    state = load(path)
    require(state['version'] == 1 and not state['items'] and len(state['todos']) == 1, 'Not the one-row desktop database')
    row = state['todos'][0]
    require(row['id'] and row['text'] == sample and row['done'] is done, 'Lost or altered the generated row')
    require(expected_id is None or row['id'] == expected_id, 'Todo ID changed across the switch')
    return row['id']


class MutationWatch:
    """Observe writes, new files, renames and removals, including transient QSaveFile outputs."""
    def __init__(self, *dirs):
        libc = ctypes.CDLL(None, use_errno=True)
        self.fd = libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
        require(self.fd >= 0, 'Cannot watch inactive storage')
        try:
            mask = 0x2 | 0x8 | 0x40 | 0x80 | 0x100 | 0x200 | 0x400 | 0x800
            for path in dirs:
                require(libc.inotify_add_watch(self.fd, os.fsencode(path), mask) >= 0, 'Cannot watch private directory')
        except BaseException:
            self.close()
            raise

    def require_quiet(self):
        try:
            events = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        raise AssertionError(f'Inactive data directory was mutated ({len(events)} event bytes)')

    def close(self):
        os.close(self.fd)


class Desktop(_Desktop):
    def launch(self, record):
        with (self.work / 'desktop.log').open('ab') as log:
            self.main = sp.Popen([str(self.app), '--chat'], cwd=self.work, env=self.env, stdout=log, stderr=log)
        self.main_window()
        self.find('连接 DSH', action=True)
        exe = Path('/proc') / str(self.main.pid) / 'exe'
        require(exe.resolve(strict=True) == self.app, 'Window belongs to a different executable')
        record.append({'pid': self.main.pid, 'loadedExe': str(exe.resolve()), 'loadedExeSha256': digest(exe)})

    def quit_normally(self, record):
        self.main_window()
        self.key('alt+F4')
        record[-1]['exit'] = self.main.wait(timeout=6)
        require(record[-1]['exit'] == 0, 'Desktop did not exit normally')
        self.main = None

    def settings(self):
        self.main_window()
        self.click('连接 DSH')
        self.click('数据目录')
        self.find('新数据目录')

    def choose(self, root, *, reject=False):
        self.settings()
        self.click('新数据目录', action=False)
        self.key('ctrl+a')
        _run('xdotool', 'type', '--clearmodifiers', '--delay', '1', root)
        self.wait('typed target', lambda: self.find('新数据目录').text == str(root))
        self.click('切换桌面数据目录')
        if reject:
            status = self.wait('visible write rejection', lambda: next((n.name or n.text for n in self.nodes()
                               if '不可写' in n.name or '不可写' in n.text), None))
        else:
            self.find('当前目录：' + str(root))
            status = self.find('目录已启用，后续只写入当前目录。').name
        self.key('Escape')
        self.absent('切换桌面数据目录')
        return status

    def open_todo(self):
        self.main_window()
        self.click('待办')
        self.find('新的待办内容')

    def close_todo(self):
        self.key('Escape')
        self.absent('新的待办内容')

    def enter_sample(self, text):
        self.open_todo()
        self.click('新的待办内容', action=False)
        _run('xdotool', 'type', '--clearmodifiers', '--delay', '1', text)
        self.key('Return')
        self.find('完成：' + text, action=True)
        self.close_todo()

    def toggle(self, text, was_done):
        self.open_todo()
        before, after = ('标为未完成：', '完成：') if was_done else ('完成：', '标为未完成：')
        self.click(before + text)
        self.find(after + text, action=True)
        self.close_todo()


def make_readonly(path):
    sp.run(['mount', '--bind', path, path], check=True)
    sp.run(['mount', '-o', 'remount,bind,ro', path], check=True)
    try:
        with (path / 'write-proof').open('xb'):
            pass
    except OSError as e:
        require(e.errno == errno.EROFS, 'Not a genuinely read-only mount')
        return e.errno
    raise AssertionError('Private target mount accepted a write')


def exercise(args, root, evidence):
    require(os.readlink('/proc/self/ns/net') != os.environ['F143_PARENT_NET']
            and os.readlink('/proc/self/ns/mnt') != os.environ['F143_PARENT_MNT'], 'Private namespaces required')
    require(Path(os.environ['HOME']).parent == root and not root.stat().st_mode & 0o077, 'Not a private home')
    old, new = root / 'old', root / 'new'
    old.mkdir(mode=0o700); new.mkdir(mode=0o700)
    old_db, new_db = old/'desk/desk.json', new/'desk/desk.json'
    fixture = load(args.fixture)
    require(fixture['kind'] == 'todo' and fixture['initialDone'] is False, 'Unexpected sample input')
    text = fixture['text']
    runs = evidence['processes']
    with ExitStack() as stack:
        boot_display(stack, root)
        _private_environment(root)
        ui = Desktop(args.app, args.app, root, {}, {}, args.artifacts)
        stack.callback(ui.close)
        # Physical controls below use the source Chinese UI, not the English fallback for C.UTF-8.
        ui.env.update(LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8")
        ui.env.update(DSH_HOME=str(root/'dsh'), DSH_AGENTS_HOME=str(root/'agents'), USERPROFILE=str(ui.home))
        pointer = Path(ui.env['XDG_CONFIG_HOME'])/'GXDE/gxde-aios-desktop/desktop-data-root.json'
        ui.launch(runs)
        ui.choose(old)
        require(load(pointer)['root'] == str(old), 'Formal setting did not select the old root')
        ui.enter_sample(text)
        row_id = todo(old_db, text, False)
        evidence.update(rowId=row_id, oldBefore=snapshot(old_db), initialRoot=str(old), targetRoot=str(new))
        original_pointer = snapshot(pointer)
        success = args.case == 'success'
        if success:
            watch = MutationWatch(old, old_db.parent)
            active, active_db = new, new_db
        else:
            evidence['writeProbeErrno'] = make_readonly(new)
            watch = MutationWatch(new)
            active, active_db = old, old_db
        stack.callback(watch.close)
        evidence['switchStatus'] = ui.choose(new, reject=not success)
        require(load(pointer)['root'] == str(active), 'Persisted location disagrees with the switch result')
        todo(active_db, text, False, row_id)
        if success:
            require(digest(active_db) == evidence['oldBefore']['sha256'], 'Migration did not preserve the manifest')
        else:
            require(snapshot(pointer) == original_pointer and not list(new.iterdir()), 'Rejected switch published state')
        ui.toggle(text, False)
        todo(active_db, text, True, row_id)
        evidence['afterLiveWrite'] = snapshot(active_db)
        ui.quit_normally(runs)
        ui.launch(runs)
        require(runs[0]['pid'] != runs[1]['pid'] and runs[0]['loadedExeSha256'] == runs[1]['loadedExeSha256'],
                'Not a new process running the same product')
        ui.settings()
        ui.find('当前目录：' + str(active))
        ui.key('Escape'); ui.absent('切换桌面数据目录')
        ui.toggle(text, True)
        todo(active_db, text, False, row_id)
        ui.quit_normally(runs)
        evidence['afterColdWrite'] = snapshot(active_db)
        require(load(pointer)['root'] == str(active), 'Restart selected a different location')
        watch.require_quiet()
        evidence['inactiveMutationEvents'] = 0
        evidence['oldAfter'] = snapshot(old_db)
        if success:
            require(evidence['oldAfter'] == evidence['oldBefore'], 'Old database changed after switching')
        else:
            require(not list(new.iterdir()) and snapshot(pointer) == original_pointer, 'Read-only target or preference changed')
        evidence['selectedAfterRestart'] = str(active)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('success', 'readonly'), required=True)
    for option in ('app','fixture','artifacts'):
        parser.add_argument('--'+option, type=Path, required=True)
    args = parser.parse_args()
    args.app = args.app.resolve(strict=True); args.fixture = args.fixture.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if os.environ.get('F143_WORKER') == 'private':
        root = Path(os.environ['HOME']).parent
        evidence = {'case': args.case, 'fixtureSha256': digest(args.fixture), 'processes': [], 'passed': False}
        try:
            exercise(args, root, evidence)
            evidence['passed'] = True
        finally:
            (args.artifacts/'result.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n')
        return
    args.artifacts.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=args.case+'-', dir=args.artifacts))
    print('F143 evidence:', out, flush=True)
    with tempfile.TemporaryDirectory(prefix='gxde-f143-ui-') as tmp:
        root = Path(tmp)
        env = {'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8','HOME':str(root/'home'),
               'QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software','QT_QUICK_CONTROLS_STYLE':'Fusion',
               'DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+tmp+'/unused-bus','F143_WORKER':'private',
               'F143_PARENT_NET':os.readlink('/proc/self/ns/net'),'F143_PARENT_MNT':os.readlink('/proc/self/ns/mnt'),
               'DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true','PYTHONDONTWRITEBYTECODE':'1'}
        (root/'home').mkdir(mode=0o700)
        for key, name in [('XDG_CONFIG_HOME','config'),('XDG_DATA_HOME','data'),('XDG_STATE_HOME','state'),
                          ('XDG_CACHE_HOME','cache'),('XDG_RUNTIME_DIR','runtime'),('TMPDIR','tmp')]:
            (root/name).mkdir(mode=0o700); env[key]=str(root/name)
        command = ['unshare','--user','--map-root-user','--net','--mount','--propagation','private',
                   '--pid','--fork','--mount-proc','--kill-child=KILL','dbus-run-session','--',sys.executable,
                   '-B',str(Path(__file__).resolve()),'--app',str(args.app),'--fixture',str(args.fixture),
                   '--case',args.case,'--artifacts',str(out)]
        sp.run(command, env=env, cwd=root, check=True, timeout=100)


if __name__ == '__main__':
    main()
