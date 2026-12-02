#!/usr/bin/env python3
"""F104 only: two real native todo writes while the same private user's Qt Todo window is open."""
import json
import os
import queue
import re
import runpy
import signal
import subprocess as sp
import sys
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path

HERE = Path(__file__).resolve()
PLUGINS = HERE.parents[3]
CHECK = PLUGINS.parent / 'contracts/checks/user-todo.py'
APP = PLUGINS.parent / 'gxde-aios-desktop/build/gxde-aios-desktop'
NODE = PLUGINS / 'node_modules/node/bin/node'
PREFIX = 'GXDE_TODO_ISOLATION '
AGENT_PREFIX = 'GXDE_AGENT_TODO '
COMPLETED, PENDING = 'User: file the receipt', 'User: review the outline'
AGENT_ROWS = ['Agent: prepare fixture', 'Agent: check fixture']
stage = 'isolation'


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def witness(path):
    st = os.stat(path)
    return [str(st.st_dev), str(st.st_ino)]


def agent_driver(stack, home):
    env = dict(PATH='/usr/bin:/bin', HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'),
               DSH_AGENTS_HOME=str(home/'agents'), XDG_STATE_HOME=str(home/'state'), LANG='C.UTF-8',
               CI='1', DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true', CHOKIDAR_USEPOLLING='true')
    child = sp.Popen([str(NODE), str(HERE.with_name('agent-todo-host.mjs'))], cwd=home, env=env,
                     stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, text=True, encoding='utf-8')
    inbox = queue.Queue()

    def drain(stream, reports):
        for line in stream:
            if reports and line.startswith(AGENT_PREFIX):
                inbox.put(json.loads(line[len(AGENT_PREFIX):]))
            elif re.fullmatch(r'GXDE_TASK_CHECK_FAILED [a-zA-Z0-9_]{1,48}\n', line):
                inbox.put({'kind':'failure', 'stage':line.split()[1]})
        if reports:
            inbox.put(None)

    readers = [threading.Thread(target=drain, args=(s, is_report), daemon=True)
               for s, is_report in ((child.stdout, True), (child.stderr, False))]
    for reader in readers:
        reader.start()

    def close():
        if not child.stdin.closed:
            child.stdin.close()
        if child.poll() is None:
            try: child.wait(timeout=3)
            except sp.TimeoutExpired:
                child.kill(); child.wait(timeout=3)
        for reader in readers: reader.join(timeout=1)
        child.stdout.close(); child.stderr.close()

    stack.callback(close)

    def next_frame(expected, action=None):
        global stage
        stage = 'agent_' + expected
        if action is not None:
            child.stdin.write(action+'\n'); child.stdin.flush()
        frame = inbox.get(timeout=13)
        if frame and frame.get('kind') == 'failure':
            stage = 'agent_' + frame['stage']
        require(frame is not None and frame.get('kind') == expected, 'Unexpected DSH proof frame')
        return frame

    return child, next_frame


def worker(root):
    global stage
    require(root.is_dir() and root.stat().st_uid == os.getuid() and root.stat().st_mode & 0o077 == 0, 'Private root required')
    require(Path(os.environ['HOME']).parent == root and not any(k in os.environ for k in ('DISPLAY','WAYLAND_DISPLAY')),
            'Refusing inherited display or home')
    require(os.readlink('/proc/self/ns/net') != os.environ['GXDE_TODO_OUTER_NS'] and
            {r['ifname'] for r in json.loads(sp.check_output(['ip','-j','link','show']))} == {'lo'}, 'Private loopback namespace required')
    support = runpy.run_path(str(CHECK))  # reuse the shipping-control driver, not its F050 exercise
    with ExitStack() as stack:
        home, ui_work = root/'shared', root/'ui'
        for path in (home, ui_work): path.mkdir(mode=0o700)
        child, next_frame = agent_driver(stack, home)
        prepared = next_frame('prepared')
        stage = 'private_display'
        support['boot_display'](stack, root)
        ui = support['TodoWindow'](APP, ui_work); stack.callback(ui.close)
        # The helper has not started the shipping binary yet. Both its process and its read-only observer
        # now use the exact reserved home already opened by DSH, never the driver's initial unused location.
        ui.home = home
        ui.env.update(HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'), DSH_AGENTS_HOME=str(home/'agents'),
                      XDG_DATA_HOME=str(home/'data'), XDG_CONFIG_HOME=str(home/'config'), XDG_CACHE_HOME=str(home/'cache'),
                      XDG_STATE_HOME=str(home/'state'), XDG_RUNTIME_DIR=str(home/'runtime'), TMPDIR=str(home/'tmp'))

        def check_owner(pid):
            # Observe environment/namespace of this specific shipping process, not just values passed to Popen.
            proc = Path('/proc') / str(pid)
            fields = dict(s.split(b'=',1) for s in (proc/'environ').read_bytes().split(b'\0') if b'=' in s)
            observed = {k:witness(os.fsdecode(fields[var])) for k,var in [('home',b'HOME'),('dsh',b'DSH_HOME'),('data',b'XDG_DATA_HOME')]}
            observed['net'] = witness(proc/'ns/net')
            require(observed == prepared['identity'], 'Qt did not share the active DSH profile')

        def observe(expected):
            # confirm() checks both the live AT-SPI checkboxes and the production store's stable IDs.
            ui.confirm(expected)
            actual = [(n.name.partition('：')[2], bool(n.states & support['_CHECKED'])) for n in ui.buttons()]
            require(actual == [(text,done) for _,text,done in expected] and not any(t in AGENT_ROWS for t,_ in actual),
                    'Agent rows appeared in the desktop list or changed a user row')
            return [{'text':text,'done':done} for text,done in actual]

        stage = 'desktop_seed'
        first = ui.launch(); check_owner(first); ui.confirm([])
        rows = ui.add([], PENDING); rows = ui.add(rows, COMPLETED)
        ui.click_row('完成：'+COMPLETED, 0, 1)
        expected = [(i,t,t==COMPLETED) for i,t,_ in rows]
        before = observe(expected)
        checks = {}
        for action, response, statuses in [('write','written',['in_progress','pending']), ('update','updated',['completed','in_progress'])]:
            frame = next_frame(response, action)
            wanted = [{'content':t,'status':s} for t,s in zip(AGENT_ROWS,statuses)]
            require(frame.get('todos') == wanted and frame['durableWrites'] == len(checks)+1, 'Internal write or session projection differs')
            stage = 'desktop_after_' + action
            checks[action] = {'agentRows':frame['todos'], 'asOfSeq':frame['asOfSeq'], 'userRows':observe(expected)}
        require(checks['update']['asOfSeq'] > checks['write']['asOfSeq'], 'No new internal revision')
        stage = 'desktop_cold_read'; ui.exit_window()
        second = ui.launch(); require(second != first, 'Cold read reused the original desktop process'); check_owner(second)
        cold = observe(expected); ui.exit_window()
        traces = [trace.summary() for trace in ui.traces]
        final = next_frame('closed','stop'); child.stdin.close()
        require(child.wait(timeout=5) == 0 and final['todoWrites'] == 2 and final['modelRequests'] == final['blocked'] == 0
                and final['persistedReadback'], 'Native Host failed to confirm its own writes')
        return {'desktopEntry':'gxde-aios-desktop --todo', 'readback':'Qt checkboxes and stable DeskStore IDs',
                'sharedProfile':{'home':True,'dshHome':True,'xdgDataHome':True,'networkNamespace':True},
                'before':before,'checks':checks,'cold':cold,'stableDesktopIds':True,'desktopProcessCount':len(traces),
                'desktopIpConnectionAttempts':sum(t['ipConnectAttempts'] for t in traces),
                'agent':{k:final[k] for k in ('tool','projection','todoWrites','modelRequests','blocked','persistedReadback')},
                'automaticMirrorObserved':False}


def launch():
    global stage
    os.umask(0o077)
    if len(sys.argv)==3 and sys.argv[1]=='--worker':
        print(PREFIX+json.dumps(worker(Path(sys.argv[2]).resolve(strict=True)),separators=(',',':')),flush=True)
        return
    require(len(sys.argv)==1 and APP.is_file() and os.access(APP,os.X_OK) and NODE.is_file(), 'Built Qt desktop and pinned Node required')
    with tempfile.TemporaryDirectory(prefix='gxde-agent-todo-') as tmp:
        root = Path(tmp)
        env = dict(PATH='/usr/bin:/bin',LANG='C.UTF-8',LC_ALL='C.UTF-8',CI='1',PYTHONDONTWRITEBYTECODE='1',
                   QT_QUICK_CONTROLS_STYLE='Fusion',DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true',
                   DBUS_SYSTEM_BUS_ADDRESS='unix:path='+str(root/'no-system-bus'),GXDE_TODO_OUTER_NS=os.readlink('/proc/self/ns/net'))
        for key in ('HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_CACHE_HOME','XDG_RUNTIME_DIR','TMPDIR'):
            path=root/key; path.mkdir(mode=0o700); env[key]=str(path)
        command=['unshare','--user','--map-root-user','--net','sh','-ec','ip link set lo up; exec dbus-run-session -- "$@"',
                 'isolated-todo',sys.executable,'-B',str(HERE),'--worker',str(root)]
        p=sp.Popen(command,cwd=root,env=env,stdout=sp.PIPE,stderr=sp.PIPE,text=True,start_new_session=True)
        try:
            stdout,stderr=p.communicate(timeout=60)
        except sp.TimeoutExpired:
            os.killpg(p.pid,signal.SIGKILL); p.communicate(); raise
        if p.returncode:
            marker=re.search(r'^GXDE_TODO_CHECK_FAILED ([a-zA-Z0-9_-]{1,80})$',stderr,re.M)
            stage=marker.group(1) if marker else 'private_launcher'
            raise RuntimeError('Private desktop worker failed')
        reports=[line for line in stdout.splitlines() if line.startswith(PREFIX)]
        require(len(reports)==1,'Expected exactly one private worker report'); print(reports[0])


if __name__=='__main__':
    sys.dont_write_bytecode=True
    try: launch()
    except Exception:
        _,_,tb=sys.exc_info()
        while tb.tb_next: tb=tb.tb_next
        print('GXDE_TODO_CHECK_FAILED '+stage+'_'+str(tb.tb_lineno),file=sys.stderr,flush=True); sys.exit(1)
