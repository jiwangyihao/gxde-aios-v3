#!/usr/bin/env python3
"""Shipping Qt save outcomes against one real writer; no synthetic service replies."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import desktop as w
from portal_single_writer import remove_ack_x11 as ack
from attachments.verify import require

SCENES = tuple(f'save-ack-{consumer}-{kind}' for consumer in ('text', 'result')
               for kind in ('normal', 'local', 'refused', 'lost'))
PENDING = '正在等待保存确认…'
REFUSED = '保存被拒绝。'
CONFLICT = '暂存区已更新。请刷新后再保存。'
UNKNOWN = '保存结果未确认，请刷新暂存区核对。'
REFRESH = '刷新暂存区'
LOCALE = os.environ.get('W7_SAVE_LOCALE', 'zh_CN')
if LOCALE in ('en_US', 'en_GB'):
    PENDING = 'Waiting for save confirmation…'
    REFUSED = 'Save refused. '
    CONFLICT = 'Staging has changed. Refresh it, then save again.'
    UNKNOWN = 'Save not confirmed. Refresh the staging area to check.'
    REFRESH = 'Refresh staging'

SOURCE = '  W7SaveWitness  \n  原文保持完整  second line  '
SEED_NAME = 'W7 original to trim'


class Host(w.Host):
    def control(self, op, **fields):
        require(op in ('arm-save', 'held-save', 'drop-save'), 'Unexpected save response control')
        request = {'op': op, **fields}
        w.event('host-response-control', hostPid=self.child.pid, **request)
        self.child.stdin.write((json.dumps(request) + '\n').encode())
        self.child.stdin.flush()
        result = self.read(12)
        self.record(op, result)
        return result


class UI(ack.UI):
    labels = {
        '传送门 · GXDE AIOS': 'Portal · GXDE AIOS', 'GXDE AIOS 桌面工作台': 'GXDE AIOS Desktop workspace',
        '选择 ': 'Select ', '暂存区批量操作': 'Staging actions', '清理未固定的失效引用': 'Remove unavailable unpinned references',
        '添加文本': 'Add text', '整理首尾空白': 'Trim whitespace', '待暂存文本': 'Text to stage',
        '本地处理结果': 'Local processing result', '保存': 'Save', '保存到暂存区': 'Save to staging',
        '取消': 'Cancel', '关闭': 'Close',
    } if LOCALE != 'zh_CN' else {}

    def __init__(self, children, report):
        super().__init__(children, report)
        self.env.update(LANG=LOCALE + '.UTF-8', LC_ALL=LOCALE + '.UTF-8')

    def launch_for_save(self, host):
        # Observe the installed Portal, not its retired application-title suffix.
        self.main = self.children.start([self.app, '--portal'], env=dict(self.env, GXDE_DSH_LAUNCH_URL=host.launch_url))
        require((Path('/proc') / str(self.main.pid) / 'exe').samefile(self.app), 'Wrong installed binary')
        def mapped():
            hits = self.commands.run('xdotool', 'search', '--all', '--onlyvisible', '--pid', self.main.pid,
                                     '--name', '^' + self.label(w.TITLE), allowed=(0, 1)).stdout.split()
            require(len(hits) <= 1, 'Ambiguous Portal')
            return int(hits[0]) if hits else None
        self.xid = self.wait('installed manual Portal', mapped)
        self.commands.run('xdotool', 'windowsize', '--sync', self.xid, 1200, 860,
                          'windowmove', self.xid, 30, 40, 'windowactivate', '--sync', self.xid,
                          'mousemove', '--window', self.xid, 100, 20)
        self.wait('authenticated Portal read', lambda: ack.gets(host.observe('qt-attachment')))
        self.find('添加文本', action=True)
        self.no_legacy_rows()

    def find(self, name, *, pid=None, action=False):
        return super().find(self.label(name), pid=pid, action=action)

    def absent(self, name):
        return super().absent(self.label(name))

    def button(self, name):
        def visible_button():
            nodes = [node for node in self.nodes() if node.visible and node.name == name
                     and 'Action' in node.interfaces and 'Text' not in node.interfaces]
            require(len(nodes) <= 1, 'Ambiguous save dialog control')
            return nodes[0] if nodes else None
        return self.wait('visible save dialog control ' + name, visible_button)

    def message(self, prefix):
        def dialog_message():
            nodes = self.nodes()
            # The text item's accessible rect includes scrolled-off text. Use the actual
            # owning native client rather than treating the bottom of the text as the viewport edge.
            xid = self.commands.text('xdotool', 'getactivewindow')
            if xid == str(self.xid) or self.commands.text('xdotool', 'getwindowpid', xid) != str(self.main.pid):
                return None
            rect = self.commands.text('xdotool', 'getwindowgeometry', '--shell', xid)
            bounds = dict(line.split('=', 1) for line in rect.splitlines())
            x, y, width, height = (int(bounds[k]) for k in ('X','Y','WIDTH','HEIGHT'))
            def inside(node):
                a, b, c, d = node.rect
                return x <= a and y <= b and a+c <= x+width and b+d <= y+height
            messages = {node.text or node.name for node in nodes if node.visible and inside(node)
                        and (node.text or node.name).startswith(prefix)}
            require(len(messages) <= 1, 'Ambiguous dialog save status')
            return next(iter(messages), None)
        text = self.wait('visible dialog save status ' + prefix, dialog_message)
        w.event('visible-save-status', consumer=self.consumer, text=text)
        return text

    def prepare(self, consumer):
        self.consumer = consumer
        self.editor = self.label('待暂存文本' if consumer == 'text' else '本地处理结果')
        self.save_label = self.label('保存' if consumer == 'text' else '保存到暂存区')
        self.cancel_label = self.label('取消' if consumer == 'text' else '关闭')
        self.source_text = SOURCE
        if consumer == 'text':
            self.fill_draft(SOURCE)
            expected = SOURCE
        else:
            # This is a remaining savable local reader. The word picker deliberately has no save action.
            self.click(self.label('选择 ') + SEED_NAME)
            self.click('整理首尾空白')
            expected = '\n'.join(line.strip() for line in SOURCE.splitlines())
        self.draft = self.editor_text(self.editor)
        require(self.draft == expected, 'The real producing action did not supply the expected save draft')
        self.capture('actual-' + consumer + '-before-save')
        return self.draft

    def intact(self):
        require(self.editor_text(self.editor) == self.draft, 'Save outcome consumed or changed the unacknowledged draft')
        self.no_legacy_rows()

    def disabled_attempt(self, phase):
        self.intact()
        button = self.button(self.save_label)
        require(not button.enabled, 'Unchanged pending/unknown draft still permits an immediate save')
        x, y, width, height = button.rect
        w.event('physical-disabled-save-attempt', phase=phase, name=button.name, rect=list(button.rect))
        # Intentionally click the actual disabled control. Never invoke its action or
        # type into the draft: this catches accidental resubmission without changing it.
        self.commands.run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        time.sleep(.15)
        self.intact()


class Proof(w.Proof):
    def __init__(self, report):
        super().__init__(report)
        self.peer = None
        self.scope = None

    def start_host(self, mode):
        host = Host(self.children, mode, len(self.hosts) + 1)
        self.hosts.append(host)
        return host

    def disk(self):
        paths = list((w.PROFILE / 'dsh/gxde/portal/hosts').glob('*/index.json'))
        if not paths:
            return None
        require(self.scope is not None and len(paths) == 1, 'Unexpected authoritative index scope')
        expected = w.PROFILE / 'dsh/gxde/portal/hosts' / w.digest(self.scope['hostId'].encode()) / 'index.json'
        require(paths == [expected], 'Index escaped the one real writer scope')
        state = json.loads(expected.read_text())
        require(state['version'] == 1 and state['hostId'] == self.scope['hostId']
                and len(state['buckets']) == 1 and state['imports'] == [], 'Unexpected persisted Portal state')
        return state['buckets'][0]

    def observe(self, host, phase, *, posts, gets=None):
        self.report['lastPhase'] = phase
        view = host.observe(phase)
        require(not view['saveAck'].get('failure') and view['modelRequests'] == 0,
                'Native save witness or no-model contract failed')
        writes = ack.mutations(view)
        require(len(writes) == posts and all(row['op'] == 'stage' and row['expectedRevision'] == self.base for row in writes),
                'Qt replayed a stage or sent an unexpected operation/revision')
        peer_writes = ack.mutations(view, 'peer')
        require([(row['op'], row['expectedRevision']) for row in peer_writes]
                == [('stage', i) for i in range(self.base + int(self.kind == 'refused'))],
                'Independent seed/conflict mutations did not match their original revisions')
        require(not ack.mutations(view, 'observer'), 'Observer performed a business mutation')
        qt_gets = ack.gets(view)
        if gets is not None:
            require(len(qt_gets) == gets, 'Qt issued an implicit or duplicate staging GET')
        disk = self.disk()
        if disk is not None:
            require(disk == view['snapshot'], 'Authoritative index differs from the real service snapshot')
        elif view['snapshot'] is not None:
            require(view['snapshot']['revision'] == 0 and view['snapshot']['items'] == [], 'Commit missing from native index')
        w.save(w.OUTPUT / (phase + '-disk.json'), disk)
        self.report['checkpoints'].append({'phase': phase, 'qtStagePosts': len(writes), 'qtGets': len(qt_gets),
                                           'revision': disk['revision'] if disk else None})
        self.ui.legacy_unchanged(phase)
        return view

    def native_receipt(self, view, delivery):
        receipt = view['saveAck']['receipt']
        writes = ack.mutations(view)
        require(len(writes) == 1, 'Receipt does not belong to one exact Qt stage')
        row = writes[0]
        require(receipt['order'] == row['order'] and receipt['connection'] == row['connection']
                and receipt['body'] == row['body'] and receipt['bodyBytes'] == row['bodyBytes']
                and receipt['bodySha256'] == row['bodySha256'] and receipt['requestBytes'] == row['requestBytes']
                and receipt['requestSha256'] == row['requestSha256'] and receipt['bodyBytes'] > 0
                and receipt['requestBytes'] > 0 and receipt['expectedRevision'] == self.base
                and receipt['delivery'] == delivery and row['delivery'] == delivery,
                'Native response metadata does not match the original Qt request/socket')
        require(receipt['diskSnapshot'] == self.disk(), 'Native receipt disagrees with the independent disk read')
        # bodyBytes counts clear JSON; negotiated HTTP compression can make the wire reply smaller.
        require(receipt['sentBytes'] == row['sentBytes'] and
                (receipt['sentBytes'] > 0 if delivery == 'delivered' else receipt['sentBytes'] == 0),
                'Native response wire-byte count differs from its delivery classification')
        self.report['serviceReceipt'] = receipt
        return receipt

    def committed_item(self, view, draft):
        snapshot = view['snapshot']
        require(snapshot['scope'] == self.scope and snapshot['revision'] == self.base + 1
                and len(snapshot['items']) == self.base + 1, 'One save did not add exactly one item/revision')
        item, = (row for row in snapshot['items'] if row['id'] not in {original['id'] for original in self.originals})
        require([row for row in snapshot['items'] if row['id'] != item['id']] == self.originals,
                'Saving the result modified its staged source')
        require(item['kind'] == 'text' and item['text'] == draft and item['id'],
                'Committed text differs from the original dialog draft')
        receipt = view['saveAck']['receipt']
        require(receipt['status'] == 200 and receipt['body']['ok'] is True
                and receipt['body']['snapshot'] == snapshot and receipt['body']['itemIds'] == [item['id']],
                'Successful native stage receipt does not identify the original committed item')
        self.report['originalItem'] = item
        return item

    def run(self):
        scene = os.environ['W7_PORTAL_SCENE']
        _, _, consumer, self.kind = scene.split('-')
        self.report.update(consumer=consumer, classification=self.kind, locale=LOCALE)
        host = self.start_host('present')
        virgin = host.initial['snapshot']
        self.scope = virgin['scope']
        require(self.scope['workspaceId'] is None and self.scope['sessionId'] is None
                and virgin['revision'] == 0 and not virgin['items'] and self.disk() is None,
                'Save fixture did not start with virgin global staging')
        self.peer = ack.Peer(host)
        self.originals = []
        if consumer == 'result':
            seeded = self.peer.request({'op': 'stage', 'expectedRevision': 0,
                                        'items': [{'kind': 'text', 'name': SEED_NAME, 'text': SOURCE}]})
            self.originals = seeded['items']
            require(seeded == self.disk() and seeded['revision'] == 1 and len(self.originals) == 1
                    and self.originals[0]['text'] == SOURCE, 'The real peer failed to stage the original')
        self.base = len(self.originals)
        ui = self.ui = UI(self.children, self.report)
        ui.launch_for_save(host)
        initial = host.observe('initial-ready')
        require(initial['snapshot']['items'] == self.originals and not ack.mutations(initial), 'Unexpected Qt setup mutation')
        baseline_gets = len(ack.gets(initial))
        self.report['initialQtGets'] = baseline_gets
        draft = ui.prepare(consumer)
        self.report['draft'] = {'text': draft, 'sha256': w.digest(draft.encode()), 'source': ui.source_text}
        if self.kind == 'refused':
            # Only the peer advances the revision after Qt has read the baseline.
            path = ui.work / 'independent-revision-peer.bin'
            path.write_bytes(bytes(range(61)))
            peer_snapshot = self.peer.stage(path, self.base)
            require(peer_snapshot['revision'] == self.base + 1 and len(peer_snapshot['items']) == self.base + 1,
                    'Independent peer did not commit the real revision conflict')
            self.report['peerSnapshot'] = peer_snapshot
        before = self.observe(host, 'before-physical-save', posts=0, gets=baseline_gets)
        before_storage = w.business_storage()
        w.save(w.OUTPUT / 'before-save-storage.json', before_storage)
        self.report['diskBeforeSave'] = self.disk()
        if self.kind == 'local':
            # Start writable so that a draft actually exists, then stop its real service.
            # The disconnected form disables Save before dispatch: it must not emit a rejection or lose the draft.
            self.peer.close(); self.peer = None
            final = host.command('quit')
            require(final['bye'] and self.children.finish(host.child, 'orderly-host-shutdown') == 0, 'Host did not exit')
            host.closed = True
            ui.wait('save disabled after real disconnect', lambda: not ui.button(ui.save_label).enabled)
            ui.disabled_attempt('offline'); ui.capture('local-disabled-no-dispatch')
            require(not ack.mutations(final) and final['saveAck']['state'] == 'idle'
                    and final['snapshot'] == before['snapshot'] and w.business_storage() == before_storage,
                    'Predispatch block changed original storage or admitted a save')
            self.report.update(visibleOutcome='save-disabled-with-draft-intact', qtStagePosts=0, noRequestPredispatch=True)
        else:
            host.control('arm-save', expectedRevision=self.base, textSha256=w.digest(draft.encode()))
            ui.click(ui.save_label)
        if self.kind == 'refused':
            message = ui.message(REFUSED)
            require(message == REFUSED + CONFLICT, 'Complete real revision refusal lacks truthful actionable copy')
            ui.intact()
            ui.capture('real-structured-refusal')
            final = self.observe(host, 'service-refused-no-write', posts=1, gets=baseline_gets)
            receipt = self.native_receipt(final, 'delivered')
            require(receipt['status'] == 409 and receipt['body'] == {'ok': False, 'code': 'portal/revision'},
                    'Refusal was not the complete original native service response')
            require(final['snapshot'] == before['snapshot'] and w.business_storage() == before_storage,
                    'The refused stage changed authoritative bytes, identity, mtime, or revision')
            self.report.update(visibleOutcome=message, qtStagePosts=1, refusalNoWrite=True)
        elif self.kind == 'normal':
            ui.absent(ui.editor)
            final = self.observe(host, 'native-receipt-delivered', posts=1, gets=baseline_gets)
            self.native_receipt(final, 'delivered')
            item = self.committed_item(final, draft)
            ui.expect_rows([row['name'] for row in final['snapshot']['items']])
            ui.capture('validated-native-save-success')
            self.report.update(visibleOutcome='dialog-closed-and-original-item-visible', qtStagePosts=1,
                               acknowledgedByUi=True)
        elif self.kind == 'lost':
            held = host.control('held-save')
            self.report['heldResponse'] = held['receipt']
            require(held['state'] == 'held' and held['receipt']['sentBytes'] == 0,
                    'Original native save response was not held with zero bytes sent')
            self.report['visiblePending'] = ui.message(PENDING)
            ui.disabled_attempt('pending')
            ui.capture('committed-but-original-response-pending')
            pending = self.observe(host, 'pending-real-commit', posts=1, gets=baseline_gets)
            self.native_receipt(pending, 'held')
            item = self.committed_item(pending, draft)
            committed = pending['snapshot']
            require(ui.rows() == [row['name'] for row in self.originals], 'Pending save was shown as acknowledged')
            committed_storage = w.business_storage()
            dropped = host.control('drop-save')
            self.report['droppedResponse'] = dropped['receipt']
            require(dropped['state'] == 'dropped' and dropped['receipt']['sentBytes'] == 0,
                    'Original save socket was not closed after the real durable commit')
            message = ui.message(UNKNOWN)
            require(message == UNKNOWN, 'Unknown save copy asserted more than the lost receipt establishes')
            ui.disabled_attempt('unknown')
            ui.capture('lost-native-receipt-unknown')
            unknown = self.observe(host, 'unknown-no-replay', posts=1, gets=baseline_gets)
            self.native_receipt(unknown, 'dropped')
            require(unknown['snapshot'] == committed and w.business_storage() == committed_storage,
                    'Lost acknowledgment replayed the stage or changed the committed item')
            require(ack.mutations(unknown)[0].get('aborted') is True, 'Original response did not actually close unfinished')
            ui.click(REFRESH)
            ui.expect_rows([row['name'] for row in committed['items']])
            require(ui.message(UNKNOWN) == message, 'A later GET was interpreted as acknowledgment of the original save')
            ui.disabled_attempt('refreshed-unknown')
            ui.capture('explicit-read-only-refresh-keeps-unknown-draft')
            final = self.observe(host, 'manual-refresh-no-post', posts=1, gets=baseline_gets + 1)
            refresh = [row for row in ack.gets(final) if row['order'] > unknown['requests'][-1]['order']]
            require(len(refresh) == 1 and refresh[0]['status'] == 200 and refresh[0]['delivery'] == 'delivered'
                    and refresh[0]['connection'] != held['receipt']['connection']
                    and refresh[0]['body'] == {'ok': True, 'snapshot': committed},
                    'Manual refresh was not exactly one real GET on a replacement connection')
            require(final['snapshot'] == committed and w.business_storage() == committed_storage,
                    'Manual refresh changed the original identity, revision, bytes, or storage metadata')
            self.report.update(visibleOutcome=message, qtStagePosts=1, pendingThenUnknown=True,
                               manualRefreshGet=refresh[0], manualRefreshGets=1, refreshStagePosts=0,
                               unchangedDraftResubmitBlocked=True, laterGetNotAcknowledgment=True)
        if self.kind != 'normal':
            ui.intact()
            self.report['draftIntact'] = True
            ui.click(ui.cancel_label)
            ui.absent(ui.editor)
        self.report['finalSnapshot'] = final['snapshot']
        self.report['diskAfterSave'] = self.disk()
        self.report['revisionChain'] = [before['snapshot']['revision'] if before['snapshot'] else None,
                                         final['snapshot']['revision'] if final['snapshot'] else None]
        self.report['requests'] = ack.route_rows(final)
        self.report['finalStorage'] = w.business_storage()
        ui.close_qt()
        if self.peer is not None:
            self.peer.close()
            self.peer = None
        host.close()
        ui.legacy_unchanged('final')

    def cleanup(self):
        if self.peer is not None:
            self.peer.close()
            self.peer = None
        super().cleanup()


def main():
    os.umask(0o077)
    report = {'test': 'portal_save_ack_x11', 'scene': os.environ.get('W7_PORTAL_SCENE'),
              'status': 'failed', 'children': [], 'checkpoints': [], 'cleanupErrors': []}
    proof = Proof(report)
    try:
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        try:
            # Reuse the remove witness's attested Xvfb/accessibility setup, not its gate.
            ack.Proof.prepare_display(proof, scenes=SCENES)
            proof.run()
        except Exception:
            proof.failure_evidence()
            raise
        finally:
            proof.cleanup()
        require(not report['cleanupErrors'] and not any(child.get('forcedKill') for child in report['children']),
                'An owned process failed orderly cleanup')
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = {'type': type(error).__name__, 'message': str(error) if isinstance(error, AssertionError)
                           else 'Private save acknowledgment acceptance failed; see last action and child exits'}
    finally:
        w.save(w.OUTPUT / 'result.json', report)
    marker = 'SUCCESS' if report['status'] == 'passed' else 'FAILED'
    w.save(w.OUTPUT / marker, {'test': report['test'], 'scene': report['scene'], 'status': report['status'],
                              'revisionChain': report.get('revisionChain'), 'evidence': 'result.json'})
    print(marker, report['test'], report['scene'], flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
