"""F136: repeat the actual Todo tray New action without replacing a live draft."""
import atexit
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edit_frame_native import NativeFixture, clipboard
from edit_frame_ui import _contains, _rect, _window
from entrypoint_tray import _TrayExercise
from f050 import _row, _row_command
from f125 import _quiet
from f136_ui import _view, attach as attach_rows
from installed_entrypoints_x11 import boot_tray, gio_modules
from run import APP
from todo_edit_conflict.ui import run as xrun
from todo_viewport_forms import ROUTE, _Peer, _boundary, _peer_post
from todo_viewport_forms_ui import _one, _records, _text, _x_server


NEW = '新建待办…'
FIELDS = {'inline': '新的待办内容', 'new': '新待办内容', 'edit': '编辑待办内容'}


def launch_action():
    gio, glib, desktop_type = gio_modules()
    info = desktop_type.new('gxde-aios-todo.desktop')
    entry = APP.parents[1] / 'share/applications/gxde-aios-todo.desktop'
    assert info and Path(desktop_type.get_filename(info)).samefile(entry)
    name = desktop_type.get_action_name(info, 'NewTodo')
    assert 'NewTodo' in desktop_type.list_actions(info) and name == '新建待办'
    context, launched = gio.AppLaunchContext(), []
    context.connect('launched', lambda _, app, data: launched.append(int(data.unpack()['pid'])))
    desktop_type.launch_action(info, 'NewTodo', context)
    main = glib.MainContext.default()
    while main.pending():
        main.iteration(False)
    pid, = launched
    print(json.dumps(dict(action='NewTodo', name=name, entry=str(entry), pid=pid)))


def desktop_new(ui, label):
    # Trace only the private Gio launcher and its own child, not the primary application.
    trace = ui.proof / (label + '-launch.trace')
    env = dict(os.environ, PATH=str(APP.parent) + ':' + os.environ['PATH'],
               XDG_DATA_DIRS=str(APP.parents[1] / 'share') + ':/usr/local/share:/usr/share',
               QT_LOGGING_RULES='gxde.todo.launch.info=true', QT_MESSAGE_PATTERN='%{pid} %{category}: %{message}')
    call = subprocess.run(['strace','-f','-qq','-s','180','-e','trace=execve,exit_group','-o',str(trace),
                           sys.executable,'-B',__file__,'--launch-action'], env=env, capture_output=True, text=True, timeout=15)
    assert call.returncode == 0, call.stderr
    record = json.loads(call.stdout)
    pid = record['pid']
    lines = [line.split(None,1)[1] for line in trace.read_text().splitlines() if line.split(None,1)[0] == str(pid)]
    assert pid != ui.proc.pid and any(f'execve("{APP}",' in line and '"--todo-add"' in line and re.search(r'= 0$',line) for line in lines)
    assert any(line.startswith('exit_group(0)') for line in lines)
    ack = f'{pid} gxde.todo.launch: role.forwarded-ack'
    assert ack in call.stderr.splitlines(), 'No acknowledgement from the installed forwarder: ' + call.stderr
    return dict(record, forwarderExit=0, primaryPid=ui.proc.pid, acknowledgement=ack, trace=trace.name)


def attach(ui, owner_id):
    result = attach_rows(ui, owner_id)
    stack = ExitStack()
    atexit.register(stack.close)
    tray_bin = Path(shutil.which('stalonetray') or '/usr/bin/stalonetray').resolve(strict=True)
    os.environ['GXDE_ATTACHMENT_XVFB_PID'] = str(_x_server()['pid'])
    ui.tray_manager = boot_tray(stack, SimpleNamespace(tray=tray_bin), ui.proof, before_application=False)
    tray = _TrayExercise(ui.proc.pid, ui.proof, tray_bin)
    stack.callback(tray.accessibility.close)
    ui.tray_stack, ui.tray, ui.wm = stack, tray, NativeFixture()
    stack.callback(ui.wm.close)
    return result


def _state(ui):
    find = _records(ui)
    fields = {}
    for kind, name in FIELDS.items():
        node = _one(find(name, ('entry', 'text')), name)
        if node:
            field = _text(ui, node, selection=True)
            fields[kind] = {key: field[key] for key in ('accessible', 'text', 'focused', 'rect', 'caretOffset', 'selections')}
    return dict(fields=fields, primary=ui.todo_window, mapped=sorted(ui.windows()), **ui.wm.focus())


def _focused(ui, kind, text):
    def matches():
        view = _state(ui)
        field = view['fields'].get(kind)
        if not field or not field['focused'] or field['text'] != text:
            return None
        if set(view['fields']).intersection(('edit', 'new')) != ({kind} if kind != 'inline' else set()):
            return None
        primary, focus = view['primary'], view['inputFocusXid']
        if primary not in view['mapped'] or focus not in view['mapped']:
            return None
        if kind in ('edit', 'new'):
            window = _window(ui, focus)
            if (focus == primary or window['transientFor'] != primary
                    or view['activeXid'] != focus or not _contains(_rect(window['geometry']), field['rect'])):
                return None
            if kind == 'new' and ui.new_entry_window()['id'] != focus:
                return None
            view['formWindow'] = window
        elif focus != primary:
            return None
        return view
    return ui._settled(matches, 'sole ' + kind + ' form with actual keyboard focus and complete draft')


def act(ui, op, args):
    kind, text = args.get('kind'), args.get('text')
    if op == 'desktop-new':
        return desktop_new(ui, args['label'])
    if op == 'new-from-tray':
        tray = ui.tray
        if 'todo' in tray.icons:
            tray.action(NEW)
            return tray.evidence['menus'][-1]
        for icon in tray.wait('both docked icons', lambda: tray.ready_icons(2)):
            name, actions, menu = tray.menu(icon['xid'], screenshot=True)
            if name != 'todo':
                tray.dismiss_menu(menu)
                continue
            tray.icons[name] = icon['xid']
            x, y, w, h = actions[NEW]['rect']
            ui.action('choose-real-tray-new', 'mousemove', x + w // 2, y + h // 2, 'click', 1)
            tray.wait('chosen menu unmapped', lambda: not tray.mapped(menu['popup']['xid']))
            menu['selected_by_x_input'] = NEW
            return menu
        raise AssertionError('No docked icon exposed the Todo menu')
    if op == 'focused':
        return _focused(ui, kind, text)
    if op == 'idle':
        view = _view(ui, args['snapshot'], focus=dict(kind='new-entry'))
        native = _state(ui)
        assert view['newTask'] is None and not native['fields']
        assert native['inputFocusXid'] == native['primary'] and native['primary'] in native['mapped']
        return dict(view=view, native=native)
    if op == 'open-inline':
        ui.action('explicit-quick-entry', 'key', '--clearmodifiers', 'ctrl+n')
        return _focused(ui, 'inline', '')
    if op == 'paste':
        _focused(ui, kind, args['before'])
        with clipboard(text) as owner:
            ui.action('select-and-paste-draft', 'key', '--clearmodifiers', 'ctrl+a', 'ctrl+v')
            result = _focused(ui, kind, text)
        assert any(r['accepted'] for r in owner.observation()['requests'])
        return result
    if op == 'key':
        _focused(ui, kind, text)
        ui.action('explicit-' + args['key'], 'key', '--clearmodifiers', args['key'])
        return args['key']
    if op == 'edit-row':
        view = _view(ui, args['snapshot'])
        row, = (r for r in view['rows'] if r['id'] == args['id'])
        captured = dict(ownerId=view['ownerId'], **{k: row[k] for k in ('id','revision','text','done')})
        _row_command(ui, captured, edit=True)
        return dict(captured=captured, view=_focused(ui, 'edit', row['text']))
    if op == 'rows':
        return _view(ui, args['snapshot'], forbidden_id=args.get('guard'))
    if op == 'clear-inline':
        _focused(ui, 'inline', text)
        ui.action('discard-unsubmitted-inline-text', 'key', '--clearmodifiers', 'ctrl+a', 'BackSpace')
        _focused(ui, 'inline', '')
        ui.action('collapse-cleared-quick-entry', 'key', '--clearmodifiers', 'Escape')
        return ui._settled(lambda: view if (not (view := _state(ui))['fields']
                           and view['primary'] in view['mapped'] and view['inputFocusXid'] == view['primary']) else None,
                           'cleared quick editor collapsed without hiding Todo')
    if op == 'stop-tray':
        ui.tray_stack.close()  # Restore the normal no-tray WM shutdown used by Lab.close.
        return dict(manager=ui.tray_manager, menus=ui.tray.evidence, actions=ui.actions)
    raise ValueError(op)


def run(lab):
    state = lab.start_host()
    owner = state['todo']['owner']
    peer = _Peer(SimpleNamespace(endpoint=state['origin']+ROUTE, launch_env=lambda: {'GXDE_DSH_LAUNCH_URL':lab.url}))
    peer.login()
    assert peer.select_owner()['response'] == dict(ok=True, snapshot=state['todo'])
    duplicate = '同名事项 · F136'
    state = _peer_post(lab,peer,state,'seed-target',[],dict(op='add',owner=owner,text=duplicate))
    target = state['todo']['items'][0]
    for done in (True, False):
        state = _peer_post(lab,peer,state,'seed-target-'+str(done),[],dict(op='update',owner=owner,
                           id=target['id'],expectedRevision=target['revision'],patch={'done':done}))
        target = _row(state['todo'],target['id'])
    state = _peer_post(lab,peer,state,'seed-same-name',[target],dict(op='add',owner=owner,text=duplicate))
    guard = state['todo']['items'][0]
    assert guard['id'] != target['id'] and guard['revision'] != target['revision'] and guard['text'] == target['text']
    seed_count = len(state['posts'])
    actor = lab.open('TrayDraft','--todo',locale='zh_CN.UTF-8')

    def observe(label, request=None):
        nonlocal state
        state = _boundary(lab, label, state, [guard], request)

    def activate(label, kind, text, before=None, *, desktop=False):
        if desktop:
            lab.save(label+'-desktop-action',actor.call('desktop-new',label=label))
        else:
            menu = actor.call('new-from-tray')
            assert menu['identity']=='todo' and menu['selected_by_x_input']==NEW
            lab.save(label+'-menu',menu)
        observe(label+'-no-write')
        after = actor.call('focused',kind=kind,text=text)
        if before:
            assert before['fields'][kind]['accessible'] == after['fields'][kind]['accessible']
            assert before['inputFocusXid'] == after['inputFocusXid'] and before['primary'] == after['primary']
        return lab.save(label+'-focus',dict(before=before,after=after,photo=lab.photo(actor,label)))['after']

    draft = 'F136 新建  ' + ('待办草稿保留原文与空格。' * 26) + ' END'
    edit = 'F136 行编辑\n' + ('未提交的编辑文本。' * 20) + ' END'
    inline = '主窗草稿  ' + ('保留这段尚未添加的待办。' * 25) + ' END'
    try:
        activate('idle-new','new','')
        before = actor.call('paste',kind='new',before='',text=draft)
        activate('repeat-new','new',draft,before)
        actor.call('key',kind='new',text=draft,key='Escape')
        actor.call('idle',snapshot=state['todo']); observe('cancel-new')
        activate('reopen-draft','new',draft)
        actor.call('key',kind='new',text=draft,key='Return')
        observe('explicit-single-add',dict(op='add',owner=owner,text=draft))
        added = state['todo']['items'][0]
        actor.call('idle',snapshot=state['todo'])
        actor.call('open-inline')
        before = actor.call('paste',kind='inline',before='',text=inline)
        activate('resume-inline','inline',inline,before)
        actor.call('clear-inline',text=inline); observe('clear-inline')
        for finish in ('cancel','save'):
            opened = actor.call('edit-row',snapshot=state['todo'],id=target['id'])
            assert opened['captured'] == dict(ownerId=owner['hostId'],**{k:target[k] for k in ('id','revision','text','done')})
            lab.save(finish+'-captured',opened)
            before = actor.call('paste',kind='edit',before=duplicate,text=edit)
            activate('resume-edit-'+finish,'edit',edit,before,desktop=True)
            actor.call('key',kind='edit',text=edit,key='Escape' if finish=='cancel' else 'ctrl+Return')
            request = dict(op='update',owner=owner,id=target['id'],expectedRevision=target['revision'],patch={'text':edit})
            observe('edit-'+finish,request if finish=='save' else None)
            lab.save(finish+'-restored',actor.call('rows',snapshot=state['todo'],guard=guard['id']))
        activate('idle-after-edit','new','',desktop=True); actor.call('key',kind='new',text='',key='Escape'); observe('idle-cancel')
        stable = _quiet(lab,state,'no-delayed-write')
        assert stable['posts']==state['posts'] and stable['todo']==state['todo']
        assert len(stable['posts'])==seed_count+2 and _row(stable['todo'],added['id'])==added
    finally:
        lab.save('physical-tray',actor.call('stop-tray')); lab.close(actor)
    final = lab.stop_host()
    assert final['posts']==state['posts'] and final['todo']==state['todo']
    return dict(owner=owner,targetBefore=target,targetAfter=_row(final['todo'],target['id']),guard=guard,
                added=added,setupPosts=seed_count,explicitPosts=final['posts'][seed_count:])


if __name__ == '__main__' and sys.argv[1:] == ['--launch-action']:
    launch_action()
