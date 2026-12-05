#!/usr/bin/env python3
"""F034: native row drag, ID-bound selection and a cold Portal/DSH reopen."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import remove_ack_x11 as ack
from attachments.desktop import _CHECKED
from attachments.verify import require

w = ack.w


class UI(ack.UI):
    def checks(self):
        return sorted((node for node in self.nodes() if node.name.startswith('选择 ')),
                      key=lambda node: node.rect[1])

    def selection(self, keys, selected):
        def matches():
            rows = self.checks()
            return len(rows) == len(keys) and {key for key, node in zip(keys, rows)
                                              if node.states & _CHECKED} == set(selected)
        self.wait('checked identities ' + ','.join(selected), matches, 5)

    def bulk(self, label):
        self.click('暂存区批量操作')
        self.click_node(self.wait('batch menu ' + label, lambda: self.menu_item(label)))

    def drag_row(self, source, target):
        rows = self.checks()
        # The two twins have the same accessible name. Bind the handle to the
        # observed source row geometrically, never by a global title lookup.
        def middle(rect):
            x, y, width, height = rect
            return x + width // 2, y + height // 2
        sy = middle(rows[source].rect)[1]
        handles = [n for n in self.nodes() if n.name == '拖出原始内容 ' + rows[source].name[3:]
                   and n.enabled and n.rect[1] <= sy < n.rect[1] + n.rect[3]]
        require(len(handles) == 1, 'Expected one native drag handle in the source row')
        sx, sy = middle(handles[0].rect)
        tx = (sx + middle(rows[target].rect)[0]) // 2
        ty = middle(rows[target].rect)[1]
        require(abs(ty - sy) > handles[0].rect[3], 'Drag must cross real row boundaries')
        w.event('native-row-drag', fromRow=source, toRow=target, handle=list(handles[0].rect),
                press=[sx, sy], release=[tx, ty], qtPid=self.main.pid)
        self.commands.run('xdotool', 'mousemove', sx, sy, 'mousedown', 1,
                          'mousemove', sx - 20, sy, 'sleep', '.25',
                          'mousemove', tx, (sy + ty) // 2, 'sleep', '.12',
                          'mousemove', tx, ty, 'sleep', '.18', 'mouseup', 1)


class Proof(ack.Proof):
    def start_host(self):
        # Use the existing request recorder in its normal, delivered mode only.
        # The controller cannot stage/reorder/remove; all business writes are Qt's.
        host = ack.Host(self.children, 'present', len(self.hosts) + 1,
                        env=dict(os.environ, W7_PORTAL_SCENE='remove-ack-normal'))
        self.hosts.append(host)
        return host

    def fixtures(self):
        root = self.ui.work / 'f034-originals'
        for key, name in [('A', 'same.bin'), ('B', 'discard.bin'), ('guard', 'keep.bin'), ('C', 'same.bin')]:
            path = root / key / name
            path.parent.mkdir(mode=0o700, parents=True)
            # Equal length as well as equal name for A/C; the final byte differs.
            path.write_bytes(bytes(range(256)) + key[:1].encode('ascii'))
            self.files[key] = path
        self.protected = list(self.files.values())
        self.protected_before = [w.file_record(p, w.PROFILE) for p in self.protected]
        self.report['originals'] = dict(zip(self.files, self.protected_before))
        require(len({r['sha256'] for r in self.protected_before}) == len(self.files), 'Ambiguous originals')

    def writes(self, view, expected):
        rows = ack.mutations(view)
        require([(row['op'], row['expectedRevision'], row['status']) for row in rows] ==
                [(op, rev, 200) for rev, op in enumerate(expected)], 'Unexpected Qt mutation, revision or status')
        require(not ack.mutations(view, 'peer') and not ack.mutations(view, 'observer'), 'Non-Qt staging writer')
        return rows

    def run(self):
        host = self.start_host()
        self.ui = ui = UI(self.children, self.report)
        self.fixtures()
        ui.launch(host)
        empty = host.observe('empty')['snapshot']
        self.scope = empty['scope']
        require(empty['items'] == [] and empty['revision'] == 0 and self.scope['workspaceId'] is None
                and self.scope['sessionId'] is None and not w.business_storage(), 'Dataset was not initially empty')
        keys, ops = [], []
        for key, path in self.files.items():
            with ui.offer('--offer-file', path):
                ui.click('粘贴原始图片、文件或文本')
                keys.insert(0, key)
                ui.expect_rows([self.files[k].name for k in keys])
            staged = host.observe('stage-' + key.lower())
            self.entry(key, staged['snapshot']['items'][0])
            ops.append('stage')
            self.writes(self.audit(host, 'staged-' + key.lower(), len(keys), keys), ops)
        ui.capture('before-native-drag')
        require(keys == ['C', 'guard', 'B', 'A'], 'Unexpected initial staging order')
        ui.drag_row(keys.index('A'), keys.index('guard'))
        keys = ['C', 'A', 'guard', 'B']
        ui.wait('one durable native reorder', lambda: self.disk()['revision'] == 5, 6)
        ops.append('reorder')
        sorted_view = self.audit(host, 'native-drag-only', 5, keys, ui=True)
        self.writes(sorted_view, ops)
        durable = w.business_storage()

        ui.clear_selection()
        ui.bulk('全选'); ui.selection(keys, keys)
        ui.click_node(ui.checks()[0]); ui.selection(keys, ['A', 'guard', 'B'])
        ui.click_node(ui.checks()[3]); ui.selection(keys, ['A', 'guard'])
        ui.bulk('反选'); ui.selection(keys, ['C', 'B'])
        # Only one twin is checked. After deletion the surviving A/guard must
        # retain the reverse of their initial order, including after cold boot.
        ids = [self.entries[key]['id'] for key in ('C', 'B')]
        self.report['confirmedIds'] = ids
        ui.click('移除'); ui.find('确认移除', action=True)
        self.writes(self.audit(host, 'before-cancel', 5, keys), ops)
        ui.capture('cancel-dialog')
        ui.click('取消'); ui.absent('确认移除')
        ui.selection(keys, ['C', 'B'])
        self.writes(self.audit(host, 'cancel-no-write', 5, keys), ops)
        require(w.business_storage() == durable, 'Selection or cancellation rewrote service data')
        ui.click('移除'); ui.find('确认移除', action=True)
        host.control('arm-remove', itemIds=ids, expectedRevision=5)
        ui.click('确认移除'); ui.absent('确认移除'); ui.notice('已确认移除')
        keys = ['A', 'guard']; ops.append('remove')
        final = self.audit(host, 'confirmed-original-ids', 6, keys, ui=True)
        writes = self.writes(final, ops)
        require(writes[-1]['itemIds'] == ids and final['removeAck']['receipt']['delivery'] == 'delivered',
                'The acknowledged request does not match the two frozen IDs')
        self.report['qtWrites'] = writes
        self.report['beforeCold'] = {'portalPid': ui.main.pid, 'hostPid': host.child.pid,
                                     'snapshot': final['snapshot'], 'runtime': host.initial['runtime']}
        ui.close_qt(); host.close()
        durable = w.business_storage()
        host = self.start_host()
        require(host.initial['snapshot'] == final['snapshot'], 'Cold service did not load the committed order/IDs')
        ui.launch(host)
        cold = self.audit(host, 'cold-portal-and-host', 6, keys, ui=True)
        ui.selection(keys, [])
        self.writes(cold, [])
        require(ack.gets(cold) and all(row['status'] == 200 for row in ack.gets(cold)), 'No admitted cold Qt GET')
        require(ui.main.pid != self.report['beforeCold']['portalPid'] and
                host.child.pid != self.report['beforeCold']['hostPid'], 'Both processes must be new')
        require(w.business_storage() == durable, 'Cold read rewrote service data')
        self.report['afterCold'] = {'portalPid': ui.main.pid, 'hostPid': host.child.pid,
                                    'snapshot': cold['snapshot'], 'qtReads': ack.gets(cold)}
        ui.close_qt(); host.close(); self.protected_unchanged('final')


class ConcurrentProof(Proof):
    def start_host(self):
        # Observe ordinary responses, including 409. No response gate or replay.
        host = w.Host(self.children, 'present', len(self.hosts) + 1)
        self.hosts.append(host)
        return host

    @staticmethod
    def posts(view):
        return [r for r in view['requests'] if r['path'] == w.ROUTE and r['method'] == 'POST']

    def checkpoint(self, host, phase, revision, keys):
        view = host.observe(phase)
        expected = {'scope': self.scope, 'revision': revision, 'items': [self.entries[k] for k in keys]}
        require(view['snapshot'] == expected == self.disk(), 'Unexpected persisted IDs or order: ' + phase)
        require(view['carrier']['status'] == 200 and view['carrier']['body'] == {'ok': True, 'snapshot': expected}
                and view['originals'] == [{'itemId': row['id'], **row['blob']} for row in expected['items']],
                'Authenticated read or service original differs: ' + phase)
        self.protected_unchanged(phase)
        self.report['checkpoints'].append({'phase': phase, 'revision': revision,
                                         'itemIds': [r['id'] for r in expected['items']]})
        return view

    def run(self):
        host = self.start_host()
        self.ui = ui = UI(self.children, self.report)
        self.fixtures()
        ui.launch(host)
        initial = host.initial['snapshot']
        self.scope = initial['scope']
        require(initial['revision'] == 0 and initial['items'] == [] and not w.business_storage(), 'Dirty dataset')
        keys = []
        for key in ('A', 'B', 'guard'):
            ui.stage_file(self.files[key])
            keys.insert(0, key)
            ui.expect_rows([self.files[k].name for k in keys])
            self.entry(key, host.observe('input-' + key.lower())['snapshot']['items'][0])
        ui.clear_selection()
        for key in ('A', 'B'):
            ui.click_node(ui.checks()[keys.index(key)])
        ui.selection(keys, ['A', 'B'])
        ui.click('移除'); ui.find('确认移除', action=True)
        opened = self.checkpoint(host, 'confirmation-open', 3, keys)
        self.report['confirmedIds'] = [self.entries[k]['id'] for k in ('A', 'B')]
        self.peer = ack.Peer(host)
        require(self.peer.request() == opened['snapshot'], 'Peer read a different bucket')
        added = self.peer.stage(self.files['C'], 3)
        self.entry('C', added['items'][0]); keys.insert(0, 'C')
        winner = self.checkpoint(host, 'same-name-arrival', 4, keys)
        require(added == winner['snapshot'] and [r['status'] for r in self.posts(winner)[len(self.posts(opened)):]] == [200],
                'Independent stage changed more than one item or revision')
        self.peer.close(); self.peer = None
        storage = w.business_storage()
        ui.click('确认移除'); ui.absent('确认移除'); ui.notice('拒绝', '移除')
        stale = self.checkpoint(host, 'stale-confirmation-refused', 4, keys)
        refused = self.posts(stale)[len(self.posts(winner)):]
        require([r['status'] for r in refused] == [409] and w.business_storage() == storage,
                'Stale confirmation changed storage or retried')
        ui.click('重新读取暂存区'); ui.expect_rows([self.files[k].name for k in keys])
        require(not ui.checks()[0].states & _CHECKED, 'New twin inherited the original selection')
        ui.clear_selection()
        for key in ('A', 'B'):
            ui.click_node(ui.checks()[keys.index(key)])
        ui.selection(keys, ['A', 'B'])
        ui.click('移除'); ui.find('确认移除', action=True)
        fresh = self.checkpoint(host, 'fresh-confirmation-open', 4, keys)
        require(self.posts(fresh) == self.posts(stale) and w.business_storage() == storage,
                'Reread or opening the confirmation repeated the removal')
        ui.click('确认移除'); ui.absent('确认移除'); ui.notice('已确认移除')
        keys = ['C', 'guard']; ui.expect_rows([self.files[k].name for k in keys])
        done = self.checkpoint(host, 'only-original-ids-removed', 5, keys)
        confirmed = self.posts(done)[len(self.posts(fresh)):]
        require([r['status'] for r in confirmed] == [200], 'Fresh confirmation did not write exactly once')
        self.report.update(refused=refused, confirmed=confirmed, beforeCold={'portalPid': ui.main.pid,
                           'hostPid': host.child.pid, 'snapshot': done['snapshot'], 'runtime': host.initial['runtime']})
        ui.close_qt(); host.close(); storage = w.business_storage()
        host = self.start_host(); ui.launch(host); ui.expect_rows([self.files[k].name for k in keys]); ui.selection(keys, [])
        cold = self.checkpoint(host, 'cold-peer-survives', 5, keys)
        require(host.initial['snapshot'] == done['snapshot'] and not self.posts(cold) and w.business_storage() == storage,
                'Cold reopen replayed a write or changed IDs, bytes, or order')
        require(ui.main.pid != self.report['beforeCold']['portalPid'] and host.child.pid != self.report['beforeCold']['hostPid'],
                'Both processes must be cold')
        self.report['afterCold'] = {'portalPid': ui.main.pid, 'hostPid': host.child.pid, 'snapshot': cold['snapshot']}
        ui.close_qt(); host.close(); self.protected_unchanged('final')


def main():
    os.umask(0o077)
    scene = os.environ.get('W7_PORTAL_SCENE')
    report = {'test': 'portal_staging_order_x11', 'scene': scene, 'status': 'failed',
              'children': [], 'checkpoints': [], 'cleanupErrors': []}
    proof = ConcurrentProof(report) if scene == 'staging-order-concurrent' else Proof(report)
    try:
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        try:
            proof.prepare_display(scenes=('staging-order', 'staging-order-concurrent'))
            proof.run()
        except Exception:
            proof.failure_evidence()
            raise
        finally:
            proof.cleanup()
        require(not report['cleanupErrors'] and not any(row.get('forcedKill') for row in report['children']),
                'Owned processes did not stop cleanly')
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = {'type': type(error).__name__, 'message': str(error) if isinstance(error, AssertionError)
                           else 'Inspect the last private action and process exit'}
    w.save(w.OUTPUT / 'result.json', report)
    print(report['status'], report['test'], flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
