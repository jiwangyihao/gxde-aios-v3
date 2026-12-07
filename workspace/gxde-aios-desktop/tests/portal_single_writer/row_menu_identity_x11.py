"""PT-16: a held action in A's GX.Menu must not transfer to its same-name replacement."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.verify import require
from portal_single_writer import remove_ack_x11 as ack

w = ack.w
PIN, REMOVE, CONFIRM = '固定，拖出后保留', '移除暂存记录', '确认移除'
TWIN, GUARD = 'F034 同名.bin', 'F034 保留.bin'
FOCUSED = 1 << 12


class UI(ack.UI):
    def menu_nodes(self, label):
        return [n for n in self.accessibility.nodes(self.main.pid, menu_item=label) if n.visible]

    def open_with_keyboard(self):
        for _ in range(64):
            if self.find('内容操作 ' + TWIN, action=True).states & FOCUSED:
                self.key('space')
                return
            self.key('Tab')
        raise AssertionError('Tab did not reach the row’s More button')

    def focused_pin(self):
        for _ in range(16):
            node = self.menu_item(PIN)
            if node and node.states & FOCUSED:
                return node
            self.key('Down')
        raise AssertionError('Keyboard cannot highlight the row-menu pin action')

    def check_focus(self):
        names = {'选择 ' + GUARD, '选择 ' + TWIN, '添加文本'}
        return next((n for n in self.nodes() if n.name in names and n.enabled and n.states & FOCUSED), None)


class Proof(ack.Proof):
    def run(self):
        keyboard = os.environ['W7_PORTAL_SCENE'] == 'row-menu-keyboard'
        require(Path(os.environ['W3_APP']) == Path('/mnt/installation/bin/gxde-aios-desktop'),
                'Expected the installed Portal')
        host = ack.Host(self.children, 'present', 1, env=dict(os.environ, W7_PORTAL_SCENE='remove-ack-normal'))
        self.hosts.append(host)
        self.ui = ui = UI(self.children, self.report)
        ui.launch(host)
        self.peer = ack.Peer(host)
        require(self.peer.request() == host.initial['snapshot'] and not host.initial['snapshot']['items'],
                'The peer must read the same initially empty staging bucket')
        files, originals = {}, {}
        for key, name in [('A', TWIN), ('guard', GUARD), ('B', TWIN)]:
            path = w.PROFILE / 'row-menu-inputs' / key / name
            path.parent.mkdir(mode=0o700, parents=True)
            path.write_bytes(bytes(range(256)) + key.encode())
            files[key], originals[key] = path, w.file_record(path, w.PROFILE)
        for key in ('A', 'guard'):
            ui.stage_file(files[key]); ui.expect_rows([TWIN] if key == 'A' else [GUARD, TWIN])
        before = self.peer.request()
        guard, a = before['items']
        require(before['revision'] == 2 and guard['name'] == GUARD and a['name'] == TWIN
                and a['blob']['sha256'] == originals['A']['sha256'], 'Wrong original identities')
        ui.clear_selection()
        if keyboard:
            ui.open_with_keyboard()
        else:
            ui.click('内容操作 ' + TWIN)
        ui.wait('A menu', lambda: ui.menu_item(PIN) and ui.menu_item(REMOVE))
        require(ui.checked() == {TWIN}, 'Opening A selected an unrelated row')
        ui.capture('menu-A')
        if keyboard:
            ui.focused_pin()
            ui.commands.run('xdotool', 'keydown', 'space')
        else:
            x, y, w0, h0 = ui.menu_item(REMOVE).rect
            ui.commands.run('xdotool', 'mousemove', x + w0 // 2, y + h0 // 2, 'mousedown', 1)
        try:
            require(self.peer.request() == before and ui.menu_nodes(PIN), 'The press already committed or closed A')
            removal = self.peer.request({'op': 'remove', 'expectedRevision': 2, 'itemIds': [a['id']]})
            require(removal['revision'] == 3 and removal['items'] == [guard], 'Peer did not remove only A')
            replaced = self.peer.stage(files['B'], 3)
            b, other = replaced['items']
            require(replaced['revision'] == 4 and other == guard and b['name'] == a['name']
                    and b['id'] != a['id'] and not b['pinned'] and b['blob']['sha256'] == originals['B']['sha256']
                    and b['blob'] != a['blob'], 'Peer did not insert a distinct same-name replacement')
            self.report.update(targetA=a, replacementB=b, guard=guard, peerRemove=removal, peerStage=replaced)
            last = ack.mutations(host.observe('peer-replaced'), 'peer')[-1]['order']
            activate = self.children.start([ui.app, '--portal'], env=dict(ui.env, GXDE_DSH_LAUNCH_URL=host.launch_url))
            require(self.children.finish(activate, 'installed-portal-refresh', timeout=8) == 0, 'Refresh activation failed')
            def latest():
                view = host.observe('installed-reread')
                return next((r for r in ack.gets(view) if r['order'] > last and r['status'] == 200), None)
            self.report['refreshGet'] = ui.wait('native GET after both peer commits', latest)
            ui.expect_rows([TWIN, GUARD])  # New order distinguishes B from the identically named A.
            ui.wait('A menu closed', lambda: not ui.menu_nodes(PIN) and not ui.menu_nodes(REMOVE))
        finally:
            ui.commands.run('xdotool', *(['keyup', 'space'] if keyboard else ['mouseup', 1]))
        ui.capture('after-stale-release')
        view = host.observe('after-stale-release')
        require(view['snapshot'] == replaced == self.peer.request() and not ui.checked()
                and not any(n.name == CONFIRM for n in ui.nodes()), 'Old input affected B or opened a confirmation')
        require([(r['op'], r['expectedRevision'], r['status']) for r in ack.mutations(view)] ==
                [('stage', 0, 200), ('stage', 1, 200)], 'Stale desktop gesture issued a business write')
        peer = ack.mutations(view, 'peer')
        require([(r['op'],r['expectedRevision'],r['status']) for r in peer] == [('remove',2,200),('stage',3,200)]
                and peer[0]['itemIds'] == [a['id']], 'Peer transaction evidence is incomplete')
        focus = ui.wait('usable row or Add control before any further input', ui.check_focus, 3)
        require(int(ui.commands.text('xdotool','getwindowfocus')) == int(ui.xid), 'Focus escaped the Portal')
        self.report.update(fallback=focus.name, fallbackRect=list(focus.rect), staleQtMutations=0,
                           afterReleaseRevision=replaced['revision'], nativeXid=ui.xid)
        # Fresh action on the observed B row, never at old menu coordinates.
        if keyboard:
            ui.open_with_keyboard()
            ui.wait('fresh B menu', lambda: ui.menu_item(PIN)); ui.focused_pin(); ui.key('space')
        else:
            ui.click('内容操作 ' + TWIN)
            target = ui.wait('fresh B menu', lambda: ui.menu_item(PIN)); ui.click_node(target)
        def pinned():
            view = host.observe('explicit-b-pin')
            return view if view['snapshot']['revision'] == 5 and len(ack.mutations(view)) == 3 else None
        done = ui.wait('B pin acknowledged', pinned)
        now, keep = done['snapshot']['items']
        require(now['id'] == b['id'] and now['pinned'] and now['blob'] == b['blob'] and keep == guard
                and all(x['id'] != a['id'] for x in done['snapshot']['items']), 'Explicit action hit a different item')
        last_write = ack.mutations(done)[-1]
        require((last_write['op'],last_write['expectedRevision'],last_write['status']) == ('update',4,200)
                and not ack.mutations(done, 'observer') and done['modelRequests'] == 0, 'Unexpected final business request')
        require(done['snapshot'] == self.peer.request() and all(w.file_record(files[k],w.PROFILE) == originals[k]
                for k in files), 'Service or original bytes changed unexpectedly')
        ui.find('取消固定 ' + TWIN, action=True); ui.capture('explicit-b-pin')
        self.report.update(finalSnapshot=done['snapshot'], attributedMutations=ack.mutations(done), peerMutations=peer)
        ui.close_qt(); host.close()


def main():
    report = {'scene':os.environ['W7_PORTAL_SCENE'], 'status':'failed', 'children':[], 'checkpoints':[],
              'commands':[], 'infrastructure':[], 'cleanupErrors':[]}
    proof = Proof(report)
    try:
        (w.OUTPUT/'snapshots').mkdir(mode=0o700)
        proof.prepare_display(scenes=('row-menu-keyboard','row-menu-pointer'))
        proof.run()
        report['status'] = 'passed'
    except Exception as error:
        report['failure'] = str(error)
        proof.failure_evidence()
    finally:
        proof.cleanup()
        if report['cleanupErrors']:
            report['status'] = 'failed'
        w.save(w.OUTPUT/'result.json', report)
    print(report['status'], report.get('failure',''), flush=True)
    return int(report['status'] != 'passed')


if __name__ == '__main__':
    sys.exit(main())
