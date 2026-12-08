"""Read-only AT-SPI observations and physical X11 input for the conflict journey."""
from pathlib import Path
import re
import subprocess as sp
import tempfile
import sys
import time

TESTS = Path(__file__).resolve().parents[1]
# The stock actor imports its sibling desktop helper by its original module name.
sys.path.insert(0, str(TESTS / 'todo_authority'))
from todo_authority.actor import Accessibility, Client, FOCUSED, run
from todo_authority.desktop import journal, require, stamp
sys.path.pop(0)
from attachments.verify import line, stop

EDITOR = '编辑待办内容'
BUTTONS = {'保存', '取消', '按此版本编辑', '刷新编辑状态', '待办窗口操作', '新建待办'}


class Reader(Accessibility):
    """Retain the stock row-description reader; additionally observe actual roles."""
    def __init__(self, pid):
        super().__init__(pid)
        self.roles = {}

    def _call(self, bus, path, interface, method, *args):
        value = super()._call(bus, path, interface, method, *args)
        if interface == 'org.a11y.atspi.Component' and method == 'GetExtents':
            key = (self.names.get((bus, path), ''), tuple(map(int, value)))
            self.roles[key] = str(super()._call(bus, path, 'org.a11y.atspi.Accessible', 'GetRoleName'))
        return value

    def nodes(self):
        self.roles.clear()
        return super().nodes()


class UI(Client):
    def __init__(self, process, artifacts):
        super().__init__(process, Reader(process.pid), [], 'primary-qt')
        self.proof = Path(artifacts)
        self.captured = None

    def action(self, kind, *args, **details):
        # Actor is a driver action label, never an attribution inferred from TCP.
        super().action(kind, *args, actor='primary-qt', **details)

    def _node(self, nodes, name, *, enabled=False, role=None):
        role = role or ('push button' if name in BUTTONS else 'menu item' if name == '编辑' else None)
        roles = ('push button', 'menu item') if name == '刷新共享待办' else (role,) if role else ()
        found = [node for node in nodes if node.name == name
                 and (not enabled or node.enabled)
                 and (not roles or self.access.roles.get((node.name, node.rect)) in roles)]
        require(len(found) <= 1, 'Ambiguous visible control: ' + name)
        return found[0] if found else None

    def find(self, name, enabled=False):
        return self.wait(lambda: self._node(self.access.nodes(), name, enabled=enabled), name)

    def activate(self):
        require(self.todo_window is not None, 'The installed Todo window has not been identified')
        if self.editor()['open']:
            active = run('xdotool', 'getactivewindow')
            if active != self.todo_window:
                transient = run('xprop', '-id', active, 'WM_TRANSIENT_FOR')
                parent = re.search(r'window id # (0x[0-9a-fA-F]+)', transient)
                require(active in self.windows() and parent and int(parent[1], 16) == int(self.todo_window),
                        'Input focus is not on the installed Todo or its editor')
            return
        self.action('activate', 'windowactivate', '--sync', self.todo_window)
        require(run('xdotool', 'getactivewindow') == self.todo_window, 'Wrong private X11 input focus')

    def attach(self, owner_id):
        def window():
            found = [ident for ident in self.windows()
                     if re.fullmatch(r'待办 · GXDE AIOS(?: [—–-] .+)?', run('xdotool', 'getwindowname', ident))]
            require(len(found) <= 1, 'Duplicate installed Todo windows')
            return found[0] if found else None
        self.todo_window = self.wait(window, 'installed Todo window')
        native = self.window_info(self.todo_window)
        self.find('共享所有者：' + owner_id)
        self.find('新建待办', enabled=True)
        require(self.owner() == owner_id, 'Qt is not displaying the native signed-in owner')
        return dict(actor='primary-qt', ownerId=owner_id, window=native,
                    identitySource='header count owner accessibility and installed-process XID')

    def owner(self, nodes=None):
        nodes = self.access.nodes() if nodes is None else nodes
        owners = [node.name.removeprefix('共享所有者：') for node in nodes
                  if node.name.startswith('共享所有者：')]
        require(len(owners) == 1 and owners[0], 'Missing unique visible shared owner')
        return owners[0]

    def rows(self, nodes=None):
        rows = super().rows(nodes)
        require(all(row['done'] == row['checked'] for row in rows), 'Row text and physical checkbox disagree')
        return [{key: row[key] for key in ('id', 'revision', 'text', 'done')} for row in rows]

    def editor(self, nodes=None):
        nodes = self.access.nodes() if nodes is None else nodes
        field = self._node(nodes, EDITOR)
        save = self._node(nodes, '保存')
        rebase = self._node(nodes, '按此版本编辑')
        return dict(open=field is not None, draft=field.text if field else '',
                    saveEnabled=bool(field and save and save.enabled),
                    canRebase=bool(field and rebase and rebase.enabled),
                    text=list(dict.fromkeys(value for node in nodes for value in (node.name, node.text) if value)))

    def _settled(self, predicate, description):
        previous, since = None, time.monotonic()
        def sample():
            nonlocal previous, since
            value = predicate()
            if not value or value != previous:
                previous, since = value, time.monotonic()
                return None
            return value if time.monotonic() - since >= .25 else None
        return self.wait(sample, description)

    def _click_node(self, node, kind, **details):
        require(node.enabled, 'Physical target is disabled: ' + node.name)
        x, y, width, height = node.rect
        self.action(kind, 'mousemove', x + width // 2, y + height // 2, 'click', 1,
                    accessibleName=node.name, role=self.access.roles.get((node.name, node.rect)),
                    rect=list(node.rect), **details)

    def open_edit(self, ident, original_text):
        require(not self.editor()['open'], 'Cancel the current editor before selecting another ID')
        self.activate()
        nodes = self.access.nodes()
        source = [row for row in super().rows(nodes) if row['id'] == ident]
        require(len(source) == 1 and source[0]['text'] == original_text,
                'Requested ID and original text are not the same visible row')
        source = source[0]
        captured = dict(ownerId=self.owner(nodes), **{key: source[key] for key in ('id', 'revision', 'text', 'done')})
        rx, ry, rw, rh = source['rect']
        candidates = [node for node in nodes if node.name == '管理待办：' + original_text
                      and self.access.roles.get((node.name, node.rect)) == 'push button'
                      and rx <= node.rect[0] and ry <= node.rect[1]
                      and node.rect[0] + node.rect[2] <= rx + rw
                      and node.rect[1] + node.rect[3] <= ry + rh]
        require(len(candidates) == 1, 'Missing unique manage button within the captured ID row')
        self._click_node(candidates[0], 'open-captured-row-menu', captured=captured)
        self.click('编辑', kind='menu-edit')
        def opened():
            value = self.editor()
            return value if value['open'] and value['draft'] == original_text and value['saveEnabled'] else None
        value = self.wait(opened, 'editor containing the captured row text')
        self.captured = captured
        journal(self.proof / 'primary-qt-captures.jsonl', dict(observed=stamp(), actor='primary-qt',
                captured=captured, source='pre-open AT-SPI owner and stable row description', editor=value))
        return dict(value, captured=captured)

    def fill_draft(self, text):
        require(self.editor()['open'], 'No editor for a local draft')
        self.activate()
        helper = '/mnt/build/desktop/tests/portal_drag_source'
        with tempfile.NamedTemporaryFile() as offered:
            raw = text.encode('utf-8')
            offered.write(raw)
            offered.flush()
            peer = sp.Popen([helper, '--offer-text', offered.name], stdout=sp.PIPE, stderr=sp.DEVNULL)
            try:
                require(line(peer.stdout.fileno(), 5) == 'ready', 'Private clipboard did not acquire the text')
                require(sp.check_output([helper, '--read-clipboard'], timeout=5) == raw, 'Clipboard bytes differ')
                self.click(EDITOR)
                self.wait(lambda: self.find(EDITOR).states & FOCUSED, 'actual editor focus')
                self.action('select-text', 'key', '--clearmodifiers', 'ctrl+a', accessibleName=EDITOR)
                self.action('paste-draft', 'key', '--clearmodifiers', 'ctrl+v', accessibleName=EDITOR)
                self.wait(lambda: self.find(EDITOR).text == text, 'full UTF-8 draft readback')
            finally:
                stop(peer)
        return self.editor()

    def save(self, keyboard=False):
        before = self.editor()
        require(before['open'] and before['saveEnabled'], 'Normal save must start with an enabled Save control')
        if keyboard:
            self.press_save_shortcut()
        else:
            self.activate()
            self.click('保存', kind='save-captured-edit')
        def finished():
            nodes = self.access.nodes()
            value = self.editor(nodes)
            if not value['open']:
                return value
            cancel = self._node(nodes, '取消')
            conflict = any(text.startswith('原事项 ID：') for text in value['text'])
            return value if (conflict and not value['saveEnabled'] and cancel and cancel.enabled
                             and value['draft'] == before['draft']) else None
        return self.wait(finished, 'saved editor closure or retained conflict draft')

    def refresh(self):
        before = self.editor()
        name = '刷新编辑状态' if before['open'] else '刷新共享待办'
        self.activate()
        if not before['open'] and self._node(self.access.nodes(), name) is None:
            self.click('待办窗口操作', kind='open-refresh-menu')
        self.click(name, kind='read-only-refresh')
        def finished():
            nodes = self.access.nodes()
            ready = self._node(nodes, name if before['open'] else '新建待办', enabled=True)
            value = self.editor(nodes)
            if not ready or value['open'] != before['open']:
                return None
            if before['open'] and value['draft'] != before['draft']:
                return None
            return dict(editor=value, rows=self.rows(nodes))
        return self._settled(finished, 'read-only refresh retaining the local draft')

    def rebase(self):
        before = self.editor()
        require(before['open'] and before['canRebase'], 'Same-ID rebase is not enabled')
        self.activate()
        self.click('按此版本编辑', kind='select-current-revision')
        def selected():
            value = self.editor()
            return value if (value['open'] and value['draft'] == before['draft']
                             and value['saveEnabled'] and not value['canRebase']) else None
        return self.wait(selected, 'explicit revision selection without saving the draft')

    def cancel(self):
        require(self.editor()['open'], 'No editor to cancel')
        self.activate()
        self.click('取消', kind='discard-local-draft')
        def closed():
            value = self.editor()
            return value if not value['open'] else None
        return self.wait(closed, 'cancelled editor')

    def press_save_shortcut(self):
        require(self.editor()['open'], 'No editor for Ctrl+Enter')
        self.activate()
        self.focus(EDITOR)
        self.action('keyboard-save', 'key', '--clearmodifiers', 'ctrl+Return', accessibleName=EDITOR)
        return self._settled(self.editor, 'observable editor state after Ctrl+Enter')

    def close(self):
        require(not self.editor()['open'], 'Normal shutdown must not silently discard an edit draft')
        self.activate()
        self.action('close-todo', 'key', '--clearmodifiers', 'alt+F4')
        code = self.proc.wait(timeout=10)
        require(code == 0, 'Installed Todo did not exit normally after Alt+F4')
        return dict(pid=self.proc.pid, actor='primary-qt', returncode=code, normal=True,
                    method='physical Alt+F4 on the original installed Todo window; waitpid')
