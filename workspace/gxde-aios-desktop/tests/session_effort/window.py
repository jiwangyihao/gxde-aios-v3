#!/usr/bin/env python3
"""Drive installed --chat using only the private X seat for user actions."""
from contextlib import ExitStack
from pathlib import Path
import hashlib
import json
import os
import subprocess as sp
import sys
import time
import traceback
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import balance_x11 as seat
from attachments.desktop import _Desktop, _run
from balance_observation import _ACCESSIBLE, _PROPERTIES
from panel_reading.window import active_owned, find_any, physical_click

APP = Path('/app/desktop')
OUT = Path('/receipts')
record = {'passed': False, 'stage': 'isolation', 'checks': [], 'inputs': [], 'turns': [], 'menus': []}


def require(value, code):
    if not value:
        raise AssertionError(code)


def persist():
    tmp = OUT / 'result.tmp'
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n')
    tmp.replace(OUT / 'result.json')


def stage(label):
    record['stage'] = label
    persist()


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


class Controller:
    def __init__(self, stack):
        env = dict(os.environ, HOME='/work/host', USERPROFILE='/work/host', M9_TEST_HOME='/work/host')
        for var in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
            env.pop(var, None)
        self.child = sp.Popen(['/runtime/node_modules/node/bin/node', str(Path(__file__).with_name('host.mjs'))],
                              cwd='/work/host', env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
        stack.callback(seat.stop, self.child)
        self.ready = self.receive(48)
        require(self.ready.get('ready') is True, 'installed-host-not-ready')
        u = urlsplit(self.ready['launchUrl'])
        require(u.scheme == 'http' and u.hostname == '127.0.0.1' and u.port and not u.username and not u.password,
                'wrong-host-origin')

    def receive(self, timeout):
        value = json.loads(seat.bounded_line(self.child.stdout.fileno(), timeout, 131072))
        if value.get('error'):
            record['hostError'] = value['error']; record['receiverError'] = value.get('receiverError'); persist()
            raise AssertionError('managed-host-or-receiver-error')
        return value

    def ask(self, cmd='observe'):
        require(self.child.poll() is None and cmd in ('observe', 'switch-open-menu', 'quit'), 'host-command-unavailable')
        self.child.stdin.write((cmd + '\n').encode()); self.child.stdin.flush()
        return self.receive(15)


class Window:
    def __init__(self, ui, xid):
        self.ui, self.xid = ui, xid

    def key(self, key):
        require(active_owned(self.ui, self.xid), 'wrong-key-owner')
        self.ui.key(key); record['inputs'].append({'key': key})

    def click(self, name):
        node = find_any(self.ui, {name}, action=True)
        physical_click(self.ui, node, self.xid); record['inputs'].append({'click': name})

    def sidebar(self, title):
        self.click('Open conversation: ' + title)
        find_any(self.ui, {'Current conversation: ' + title})

    def label(self, name):
        # Query named operable controls only; never save the tree or a bootstrap URL.
        access = self.ui.accessibility; who = self.ui.main.pid
        root = access._root(who)
        if not root: return None
        pending = [root]; seen = set(); found = []
        while pending:
            addr = pending.pop()
            if addr in seen or addr[1].endswith('/null'): continue
            seen.add(addr); require(len(seen) < 2500, 'unexpected-accessible-tree')
            try:
                label = str(access._call(*addr, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
                pending.extend((str(b) or addr[0], str(p)) for b, p in access._call(*addr, _ACCESSIBLE, 'GetChildren'))
                if label != name: continue
                flags = sum(int(n) << (i * 32) for i, n in enumerate(access._call(*addr, _ACCESSIBLE, 'GetState')))
                if flags & (1 << 30) and flags & (1 << 25):
                    found.append(str(access._call(*addr, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description')))
            except access.dbus.DBusException as exc:
                if exc.get_dbus_name() not in ('org.freedesktop.DBus.Error.UnknownObject', 'org.freedesktop.DBus.Error.UnknownInterface'):
                    raise
        require(len(found) <= 1, 'ambiguous-visible-field')
        return found[0] if found else None

    def effort(self, label):
        def matches():
            desc = self.label('Reasoning effort')
            return desc if desc and desc.endswith(' · ' + label) else None
        return self.ui.wait('reported effort: ' + label, matches)

    def menu(self, control, allowed):
        self.click(control)
        def options():
            nodes = self.ui.nodes()
            return {n.name for n in nodes if n.name in allowed and n.enabled and 'Action' in n.interfaces}
        present = self.ui.wait('native options for ' + control, options)
        record['menus'].append({'control': control, 'options': sorted(present)})
        return present

    def choose(self, control, label, offered):
        visible = self.menu(control, offered)
        require(label in visible, 'choice-not-present')
        self.click(label)


def exercise(stack):
    seat.isolated(); seat.ROOT.mkdir(parents=True, mode=0o700); seat.private_display(stack); seat.attest_display()
    stage('managed-web-recipe'); ctl = Controller(stack); ready = ctl.ready
    ids, titles = ready['ids'], ready['titles']; provider = ready['provider']; cap, twin, plain = (ready[k] for k in ('capable','twin','plain'))
    require(len(set(ids.values())) == 2 and ready['profile'] == 'web' and ready['baseBundle'], 'wrong-host-or-sessions')
    record['fixture'] = {k:ready[k] for k in ('ids','titles','provider','capable','twin','plain','catalog','profile','baseBundle')}
    wd = Path('/work/ui'); wd.mkdir(mode=0o700); data = wd / 'data'; data.mkdir(mode=0o700)
    ui = _Desktop(APP, APP, wd, {}, {}, OUT); stack.callback(ui.close)
    env = dict(ui.env, GXDE_DSH_LAUNCH_URL=ready.pop('launchUrl'), DSH_HOME=str(ui.home/'dsh'), DSH_AGENTS_HOME=str(ui.home/'agents'), USERPROFILE=str(ui.home))
    ui.main = sp.Popen([str(APP), '--chat', '--data-dir', str(data)], cwd=wd, env=env, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    seat.main_window(ui, sp.DEVNULL); xid = _run('xdotool', 'getactivewindow'); win = Window(ui, xid)
    record['installed'] = {'sha256':sha('/proc/%s/exe' % ui.main.pid), 'args':['--chat','--data-dir'], 'pid':ui.main.pid, 'xid':xid,
                           'runtime':sha('/runtime/gxde-host-runtime.json'), 'sdk':sha('/kit/share/gxtk7/sdk-manifest.json')}
    require(record['installed']['sha256'] == sha(APP), 'non-installed-process')
    labels = {'Model default','Off','Low','High'}; modelnames = {cap:'Effort lab · Paper', twin:'Effort lab · Stone', plain:'Effort lab · Plain Thinking'}
    def route(model, effort):
        return {'provider':provider, 'model':model, **({'reasoningEffort':effort} if effort is not None else {})}
    def check_state(stage_name, key, model, effort):
        expected = route(model, effort)
        def readback():
            obs = ctl.ask(); return obs if obs['sessions'][key]['next'] == expected else None
        state = ui.wait('official model selection for ' + stage_name, readback)
        record['checks'].append({'stage':stage_name,'session':ids[key], 'next':state['sessions'][key]['next'],
                                  'peer':state['sessions']['B' if key=='A' else 'A']['next'], 'writes':len(state['writes']),
                                  'prompts':len(state['prompts']), 'modelRequests':len(state['receipts'])});persist()
        return state
    def change(key, model, effort, control, label):
        stage('select ' + key + ' ' + label); old = ctl.ask()
        options = labels if control=='Reasoning effort' else set(modelnames.values())
        win.choose(control, label, options)
        state = check_state('selected ' + label,key,model,effort)
        writes = state['writes'][len(old['writes']):]
        require(len(writes)==1 and writes[0]['origin']=='desktop' and writes[0]['sessionId']==ids[key]
                and writes[0]['selection']==route(model,effort) and writes[0]['status']==200,'wrong-selection-write')
        require(state['prompts']==old['prompts'] and state['receipts']==old['receipts'] and
                state['sessions']['B' if key=='A' else 'A']==old['sessions']['B' if key=='A' else 'A'],'selection-leaked-or-generated')
    def send(key, suffix, model, effort, wire):
        tag='F076 '+key+' '+suffix; stage('send '+tag); before=ctl.ask()
        require(before['sessions'][key]['next']==route(model,effort), 'unexpected-before-prompt-selection')
        draft = find_any(ui, {'Message draft'}, action=True)
        require(not draft.text, 'existing-draft-would-change-request-identity')
        physical_click(ui, draft, xid); record['inputs'].append({'click': 'Message draft'})
        ui.wait('original composer owns keyboard input', lambda: find_any(ui, {'Message draft'}).states & (1 << 12))
        sp.run(['xdotool','type','--clearmodifiers','--delay','1','--',tag],check=True,timeout=5)
        ui.wait('exact outgoing draft', lambda: find_any(ui, {'Message draft'}).text == tag)
        win.click('Send')
        def complete():
            state=ctl.ask(); sess=state['sessions'][key]
            if sess['turns'] > before['sessions'][key]['turns'] and sess['end'] != 'completed':
                raise AssertionError('host ended the new turn: ' + str(sess['endCode'] or sess['end']))
            return state if sess['lastUser'] and sess['lastUser']['tag']==tag and sess['turns']==before['sessions'][key]['turns']+1 and sess['end']=='completed' else None
        try:
            state=ui.wait('completed native turn '+tag,complete,timeout=22)
        except AssertionError:
            observed=ctl.ask(); current=find_any(ui, {'Message draft'})
            record['sendFailure']={'tag':tag,'draftMatches':current.text==tag,'draftEmpty':not current.text,
                'focused':bool(current.states & (1 << 12)),'session':observed['sessions'][key],
                'newPrompts':observed['prompts'][len(before['prompts']):],
                'newReceipts':observed['receipts'][len(before['receipts']):]}
            persist(); raise
        sess=state['sessions'][key]
        got=state['receipts'][len(before['receipts']):]; rpc=state['prompts'][len(before['prompts']):]
        require(len(got)==len(rpc)==1 and got[0]['tag']==rpc[0]['tag']==tag and rpc[0]['sessionId']==ids[key] and
                rpc[0]['origin']=='desktop' and rpc[0]['requestId']==sess['lastUser']['id'] and rpc[0]['status']==200,'prompt-not-bound-to-endpoint')
        require(got[0]['model']==model and got[0]['fields']==wire and got[0]['finished'] and sess['answer']=='Ack '+tag and
                sess['next']==route(model,effort) and sess['lastUsed']==route(model,effort) and sess['header']==route(model,effort), 'wire-or-native-header-mismatch')
        require(state['writes']==before['writes'] and state['sessions']['B' if key=='A' else 'A']==before['sessions']['B' if key=='A' else 'A'],'prompt-mutated-selection-or-peer')
        record['turns'].append({'key':key,'sessionId':ids[key],'rpc':rpc[0],'endpoint':got[0],'header':sess['header'],'next':sess['next'],'lastUsed':sess['lastUsed'],'end':sess['end']});persist()
    def idle(before,label):
        time.sleep(.35); after=ctl.ask(); require(after==before,'unexpected-selection-or-model-write: '+label)
        record['checks'].append({'stage':label,'newWrites':0,'newPrompts':0,'newModelRequests':0});persist()
    stage('actual native session A');win.sidebar(titles['A']);win.effort('Model default');check_state('initial default','A',cap,None)
    change('A',cap,'high','Reasoning effort','High');win.effort('High');send('A','explicit-high',cap,'high',{'reasoning_effort':'high'})
    change('A',cap,None,'Reasoning effort','Model default');win.effort('Model default');send('A','cleared',cap,None,{})
    before=ctl.ask();win.choose('Reasoning effort','Model default',labels);idle(before,'repeat default without write')
    change('A',cap,'low','Reasoning effort','Low');win.effort('Low');send('A','explicit-low',cap,'low',{'reasoning_effort':'low'})
    # Session B is an independently created control on the same model, not the deployment default for a future session.
    stage('open menu then leave session');before=ctl.ask();require(win.menu('Reasoning effort',labels)==labels,'unexpected-offered-efforts');win.key('Escape');win.sidebar(titles['B']);win.effort('Model default');idle(before,'switch session with no stale effort write');send('B','peer-default',cap,None,{})
    win.sidebar(titles['A']);win.effort('Low');change('A',cap,'off','Reasoning effort','Off');win.effort('Off');send('A','explicit-off',cap,'off',{})
    # Change to another capable model with the SAME rows and current effort while the real popup is still open.
    stage('old menu and replacement model');before=ctl.ask();require(win.menu('Reasoning effort',labels | {'Medium','Max'})==labels,'unsupported-effort-offered')
    switched=ctl.ask('switch-open-menu'); delta=switched['writes'][len(before['writes']):]
    require(len(delta)==1 and delta[0]['origin']=='fixture' and delta[0]['selection']==route(twin,'off'),'external-route-control-failed')
    ui.wait('new model reached actual desktop',lambda:(win.label('Conversation model') or '').endswith('Stone'))
    if any(n.name=='High' and n.visible and n.enabled for n in ui.nodes()):win.click('High')
    else:record['checks'].append({'stage':'old popup closed before additional choice'})
    idle(switched,'stale menu after actual model change');send('A','stale-must-not-apply',twin,'off',{})
    change('A',twin,'high','Reasoning effort','High');win.effort('High')
    change('A',plain,None,'Conversation model',modelnames[plain]);ui.wait('unsupported route offers no effort menu',lambda:win.label('Reasoning effort') is None)
    send('A','unsupported-model',plain,None,{})
    stage('final readback');final=ctl.ask();record['final']=final
    require(final['sessions']['A']['next']==route(plain,None) and final['sessions']['B']['next']==route(cap,None) and final['failure'] is None,'final-isolation-failed')
    win.key('alt+F4')
    record['qtExit'] = ui.main.wait(timeout=8)
    require(ctl.ask('quit') == {'stopping': True}, 'host-stop-not-accepted')
    ctl.child.stdin.close()  # The command pipe is owned by this driver: deliver EOF before wait().
    record['hostExit'] = ctl.child.wait(timeout=15)
    require(record['qtExit']==record['hostExit']==0,'unclean-process-exit');stage('complete')


if __name__=='__main__':
    os.umask(0o077)
    try:
        with ExitStack() as scope: exercise(scope)
        record['passed']=True
    except Exception as e:
        record['error']={'name':type(e).__name__,'reason':str(e) if isinstance(e,AssertionError) else None,
                         'frames':[f'{Path(f.filename).name}:{f.lineno}' for f in traceback.extract_tb(e.__traceback__)]}
        if hasattr(e,'get_dbus_name'):record['error']['dbusName']=e.get_dbus_name()
    persist();sys.exit(0 if record['passed'] else 1)
