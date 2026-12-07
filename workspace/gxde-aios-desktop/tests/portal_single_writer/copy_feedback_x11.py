#!/usr/bin/env python3
"""Narrow bilingual Portal copy witnesses using real native receipts and X11 input.

Run only via run-isolated.sh --copy-feedback; no QML/property injection, service
replacement, generated dependency, or acceptance-suite replay is performed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import desktop as w
from portal_single_writer import remove_ack_x11 as ack
from portal_single_writer import save_ack_x11 as save
from attachments.desktop import _CHECKED
from attachments.verify import require
from portal_popup_x11 import WindowAccessibility

SCENES = ('copy-feedback-reset', 'copy-feedback-reconcile')
LOCALE = save.LOCALE
RESET = ('暂存连接已改变，修改结果未确认。请重连后刷新暂存区核对。' if LOCALE == 'zh_CN' else
         'The staging connection changed before the change was confirmed. Reconnect, then refresh the staging area to check.')
RECONCILED = ('已核对当前列表：原选 %1 项中仍有 %2 项。' if LOCALE == 'zh_CN' else
              'List checked. Originally selected: %1. Still listed: %2.')
REMOVAL_UNKNOWN = ('所选 %1 项的移除结果待核对。请刷新原暂存区，再决定是否重试。' if LOCALE == 'zh_CN' else
                   'Removal not confirmed (selected: %1). Refresh the original staging area and check before retrying.')


class Host(w.Host):
    def control(self, op, **fields):
        require(op in ('arm-pin', 'held-pin', 'expect-pin-reset', 'pin-reset',
                       'arm-remove', 'held-remove', 'drop-remove'), 'Unexpected feedback response control')
        request = {'op': op, **fields}
        w.event('host-response-control', hostPid=self.child.pid, **request)
        self.child.stdin.write((json.dumps(request) + '\n').encode())
        self.child.stdin.flush()
        result = self.read(12)
        self.record(op, result)
        return result


class UI(save.UI):
    labels = {**save.UI.labels, **({
        '隐藏传送门': 'Hide Portal', 'DSH 已连接': 'DSH connected', '连接 DSH': 'Connect DSH',
        '断开': 'Disconnect', '工作台设置': 'Workspace settings', '引擎连接': 'Engine connection',
        '暂存服务处理中': 'The staging service is busy', '暂存区只读': 'Staging is read-only',
        '重新读取暂存区': 'Reload staging area', '移除': 'Remove', '确认移除': 'Confirm removal',
        '取消选择': 'Clear selection',
    } if LOCALE != 'zh_CN' else {})}

    def label(self, source):
        if LOCALE != 'zh_CN':
            for prefix, translated in (('固定 ', 'Pin '), ('取消固定 ', 'Unpin '),
                                       ('选择 ', 'Select '), ('内容操作 ', 'Actions for ')):
                if source.startswith(prefix):
                    return translated + source[len(prefix):]
        return super().label(source)

    def __init__(self, children, report):
        super().__init__(children, report)
        self.copy_access = WindowAccessibility()

    def portal_nodes(self):
        return self.copy_access.in_window(self.main.pid, self.label(w.TITLE))

    def rows(self):
        prefix = self.label('选择 ')
        rows = [node for node in self.portal_nodes() if node.name.startswith(prefix)]
        rows.sort(key=lambda node: (node.rect[1], node.rect[0]))
        return [node.name[len(prefix):] for node in rows]

    def close_qt(self):
        if self.main is None:
            return
        old = self.main
        self.click('隐藏传送门')
        self.wait('owned Portal hidden by its native control', lambda: not self.commands.run(
            'xdotool', 'search', '--all', '--onlyvisible', '--pid', old.pid,
            '--name', self.label(w.TITLE), allowed=(0, 1)).stdout.strip(), 4)
        w.event('native-window-hidden', pid=old.pid, gesture='Portal hide button')
        code = (self.children.terminate(old, 'copy-witness-owned-qt-after-native-hide') if old.poll() is None
                else self.children.finish(old, 'native-window-close'))
        require(code in (0, -15), 'Shipping Qt had an unexpected cleanup exit')
        self.main = None
        self.copy_access.close()

    def checked(self):
        prefix = self.label('选择 ')
        return {node.name[len(prefix):] for node in self.portal_nodes()
                if node.name.startswith(prefix) and node.states & _CHECKED}

    def clear_selection(self):
        self.click('暂存区批量操作')
        self.click_node(self.wait('real clear-selection menu', lambda: self.menu_item(self.label('取消选择'))))
        self.wait('selection cleared', lambda: not self.checked())

    def exact_notice(self, expected):
        def rendered():
            return next((node for node in self.portal_nodes() if node.visible and (node.text or node.name) == expected), None)
        node = self.wait('exact visible feedback: ' + expected, rendered, 8)
        w.event('visible-copy-feedback', text=expected, rect=list(node.rect), qtPid=self.main.pid, xid=self.xid)
        return expected

    def no_causal_success(self):
        phrases = ('已确认移除', '移除成功', '已成功移除', 'Removal confirmed', 'Successfully removed')
        require(not any(any(phrase in (node.text or node.name) for phrase in phrases) for node in self.portal_nodes()),
                'A current-list read was presented as causal remove success')

    def forward(self, intent):
        require(intent in ('--chat', '--portal'), 'Only ordinary shipping window intents are allowed')
        child = self.children.start([self.app, intent], env=self.env)
        require(self.children.finish(child, 'ordinary-shipping-entry-forward', timeout=6) == 0
                and self.main.poll() is None, 'The ordinary window intent did not reach the same Qt owner')

    def disconnect(self):
        # The Portal was launched with --portal, and its pending native write is
        # unchanged by hiding it. Settings is reached through the stock --chat
        # second-entry intent, not an injected property, signal, or transport call.
        original = w.process(self.main.pid)
        self.click('隐藏传送门')
        self.absent('添加文本')
        self.forward('--chat')
        self.click('DSH 已连接')
        self.find('断开', action=True)
        clicked = self.click('断开')
        self.wait('actual disconnect control disabled', lambda: not self.find('断开').enabled, 5)
        self.key('Escape')
        self.absent('引擎连接')
        self.find('连接 DSH', action=True)
        self.forward('--portal')
        self.commands.run('xdotool', 'windowraise', self.xid, 'windowactivate', '--sync', self.xid)
        self.find('添加文本', action=True)
        require(w.process(self.main.pid)['startTicks'] == original['startTicks'], 'Connection change restarted Qt')
        return {'control': clicked.name, 'rect': list(clicked.rect), 'qtPid': self.main.pid,
                'qtStartTicks': original['startTicks'], 'settingsCaptured': False,
                'mechanism': 'physical Settings Disconnect after ordinary --chat activation'}

    def capture(self, phase):
        require(not any(node.name == self.label('工作台设置') for node in self.nodes()),
                'Connection settings must not enter raw evidence')
        return super().capture(phase)


class Proof(save.Proof):
    def start_host(self, mode='present'):
        host = Host(self.children, mode, len(self.hosts) + 1)
        self.hosts.append(host)
        return host

    def observe(self, host, phase, expected, *, gets=None, peer=0):
        self.report['lastPhase'] = phase
        view = host.observe(phase)
        witness = view['pinReset' if self.report['scene'] == SCENES[0] else 'removeAck']
        require(not witness.get('failure') and view['modelRequests'] == 0, 'Native witness or no-model contract failed')
        writes = ack.mutations(view)
        require([(row['op'], row['expectedRevision']) for row in writes] == expected,
                'Qt replayed a mutation or sent an unexpected operation/revision')
        require(all(row['status'] == 200 for row in writes), 'Native service did not accept the exact Qt writes')
        peers = ack.mutations(view, 'peer')
        require(len(peers) == peer and all(row['op'] == 'stage' and row['expectedRevision'] == 3 for row in peers),
                'Independent peer sent an unexpected mutation')
        require(not ack.mutations(view, 'observer'), 'Observer wrote business state')
        reads = ack.gets(view)
        if gets is not None:
            require(len(reads) == gets, 'Qt issued an implicit or duplicate staging GET')
        disk = self.disk()
        if disk is None:
            require(view['snapshot'] == {'scope': self.scope, 'revision': 0, 'items': []},
                    'Fresh private dataset contains a pre-existing commit')
        else:
            require(disk == view['snapshot'], 'Independent native index read differs from the real service')
        w.save(w.OUTPUT / (phase + '-disk.json'), disk)
        self.ui.legacy_unchanged(phase)
        self.ui.no_legacy_rows()
        self.report['checkpoints'].append({'phase': phase, 'revision': view['snapshot']['revision'],
                                           'qtMutations': len(writes), 'qtGets': len(reads), 'peerMutations': len(peers)})
        return view

    def reset_scene(self, host, baseline_gets):
        ui = self.ui
        text = 'W6 native pin connection copy'
        ui.add_text(text, [text])
        before = self.observe(host, 'before-pin', [('stage', 0)], gets=baseline_gets)
        item, = before['snapshot']['items']
        require(item['kind'] == 'text' and item['text'] == text and item['pinned'] is False,
                'Physical setup did not stage the owned unpinned text')
        host.control('arm-pin', itemId=item['id'], expectedRevision=1)
        ui.click('固定 ' + text)
        held = host.control('held-pin')
        receipt = held['receipt']
        committed = receipt['diskSnapshot']
        changed, = committed['items']
        require(committed['scope'] == self.scope and committed['revision'] == 2
                and changed == {**item, 'pinned': True, 'updatedAt': changed['updatedAt']}
                and changed['updatedAt'] >= item['updatedAt'],
                'Native pin changed more than its pinned flag and native update timestamp')
        require(held['state'] == 'held' and receipt['body']['ok'] is True
                and receipt['body']['snapshot'] == receipt['diskSnapshot'] == committed
                and receipt['op'] == 'update' and receipt['itemId'] == item['id']
                and receipt['patch'] == {'pinned': True} and receipt['expectedRevision'] == 1
                and receipt['status'] == 200 and receipt['bodyBytes'] > 0 and receipt['requestBytes'] > 0
                and receipt['sentBytes'] == 0 and receipt['delivery'] == 'held',
                'Held receipt is not the real durable native pin response')
        ui.exact_notice(ui.label('暂存服务处理中'))
        pin = ui.button(ui.label('固定 ' + text))
        require(not pin.enabled and ui.rows() == [text], 'Qt did not remain busy on its old unpinned projection')
        ui.absent('取消固定 ' + text)
        ui.capture('native-pin-held-writing')
        pending = self.observe(host, 'held-pin-writing', [('stage', 0), ('update', 1)], gets=baseline_gets)
        row = ack.mutations(pending)[-1]
        require(row['order'] == receipt['order'] and row['connection'] == receipt['connection']
                and row['requestSha256'] == receipt['requestSha256'] and row['sentBytes'] == 0,
                'Held pin does not belong to the exact original Qt request/socket')
        storage = w.business_storage()
        host_identity = w.process(host.child.pid)
        host.control('expect-pin-reset')  # Allows observation only; it never closes or writes a socket.
        self.report['connectionChange'] = ui.disconnect()
        self.report['visibleOutcome'] = ui.exact_notice(RESET)
        ui.expect_rows([])
        ui.exact_notice(ui.label('暂存区只读'))
        ui.capture('connection-reset-unconfirmed-modification')
        closed = host.control('pin-reset')
        require(closed['state'] == 'client-reset' and closed['receipt']['delivery'] == 'client-reset'
                and closed['receipt']['sentBytes'] == 0 and closed['receipt']['body'] == receipt['body']
                and closed['receipt']['bodySha256'] == receipt['bodySha256'],
                'The real desktop connection change did not close the original unsent response')
        time.sleep(.2)
        final = self.observe(host, 'reset-unknown-no-replay', [('stage', 0), ('update', 1)], gets=baseline_gets)
        require(final['snapshot'] == committed and w.business_storage() == storage,
                'Connection reset changed or replayed the committed pin')
        require(ack.mutations(final)[-1].get('aborted') is True, 'The original response did not close unfinished')
        require(w.process(host.child.pid)['startTicks'] == host_identity['startTicks'] and host.child.poll() is None,
                'Connection reset restarted or killed the native Host')
        ui.exact_notice(RESET)
        self.report.update(classification='unconfirmed-modification-on-connection-reset', heldResponse=receipt,
                           closedResponse=closed['receipt'], uiWritingEvidence='busy label + disabled original pin + zero response bytes',
                           unknownPreserved=True, qtUpdatePosts=1, replayPosts=0, localFallbackWrites=0,
                           revisionChain=[0, 1, 2], proofLimit='Real Settings logout; no reconnect or delayed network-loss claim.')
        return final

    def reconcile_scene(self, host, baseline_gets):
        ui = self.ui
        names = ['W6 selected alpha', 'W6 selected beta']
        for index, text in enumerate(names):
            ui.add_text(text, list(reversed(names[:index + 1])))
        before = self.observe(host, 'before-selected-remove', [('stage', 0), ('stage', 1)], gets=baseline_gets)
        originals = {item['name']: item for item in before['snapshot']['items']}
        require(set(originals) == set(names) and all(originals[name]['text'] == name for name in names),
                'Physical setup did not create the two owned text identities')
        selected = [originals[name]['id'] for name in names]
        ui.clear_selection()
        for name in names:
            ui.click('选择 ' + name)
        require(ui.checked() == set(names), 'Remove selection does not match the two owned identities')
        ui.click('移除')
        ui.find('确认移除', action=True)
        self.observe(host, 'confirmation-not-a-write', [('stage', 0), ('stage', 1)], gets=baseline_gets)
        host.control('arm-remove', itemIds=selected, expectedRevision=2)
        ui.click('确认移除')
        ui.absent('确认移除')
        held = host.control('held-remove')
        receipt = held['receipt']
        committed = {'scope': self.scope, 'revision': 3, 'items': []}
        require(held['diskSnapshot'] == committed and receipt['itemIds'] == selected
                and receipt['expectedRevision'] == 2 and receipt['revision'] == 3
                and receipt['status'] == 200 and receipt['bodyBytes'] > 0
                and receipt['sentBytes'] == 0 and receipt['delivery'] == 'held',
                'Removal gate did not retain the original native successful receipt')
        ui.no_causal_success()
        ui.capture('native-remove-held')
        self.observe(host, 'remove-committed-held', [('stage', 0), ('stage', 1), ('remove', 2)], gets=baseline_gets)
        # Reuse the existing lost-remove fixture unchanged: it requires one real
        # separately admitted peer commit before dropping the original response.
        # Same display name, fresh ID: readback must count identities, not names.
        self.peer = ack.Peer(host)
        advanced = self.peer.request({'op': 'stage', 'expectedRevision': 3, 'items': [
            {'kind': 'text', 'name': names[0], 'text': 'W6 independent replacement'}]})
        replacement, = advanced['items']
        require(advanced['scope'] == self.scope and advanced['revision'] == 4
                and replacement['id'] not in selected and replacement['name'] == names[0]
                and replacement['text'] == 'W6 independent replacement',
                'Independent native peer did not create a fresh same-name identity')
        dropped = host.control('drop-remove')
        require(dropped['receipt'] == {**receipt, 'delivery': 'dropped'}, 'Drop changed the native receipt')
        self.report['visibleUnknown'] = ui.exact_notice(REMOVAL_UNKNOWN.replace('%1', '2'))
        ui.no_causal_success()
        ui.capture('lost-remove-awaiting-readback')
        unknown = self.observe(host, 'remove-unknown-no-replay', [('stage', 0), ('stage', 1), ('remove', 2)],
                               gets=baseline_gets, peer=1)
        require(unknown['snapshot'] == advanced, 'Held remove overwrote the independent native peer state')
        storage = w.business_storage()
        ui.click('重新读取暂存区')
        remaining = len(set(selected) & {item['id'] for item in advanced['items']})
        expected = RECONCILED.replace('%1', str(len(selected))).replace('%2', str(remaining))
        self.report['visibleOutcome'] = ui.exact_notice(expected)
        ui.expect_rows([names[0]])
        ui.no_causal_success()
        require(not ui.checked(), 'The fresh same-name identity inherited removed selection')
        ui.capture('exact-count-bearing-readback')
        final = self.observe(host, 'explicit-read-only-reconciliation', [('stage', 0), ('stage', 1), ('remove', 2)],
                             gets=baseline_gets + 1, peer=1)
        fresh = [row for row in ack.gets(final) if row['order'] > unknown['requests'][-1]['order']]
        require(len(fresh) == 1 and fresh[0]['status'] == 200 and fresh[0]['connection'] != receipt['connection'],
                'Reconciliation was not one explicit GET on a replacement Qt TCP connection')
        require(final['snapshot'] == advanced and w.business_storage() == storage,
                'Readback wrote business storage or changed the authoritative revision')
        self.report.update(classification='current-list-reconciliation-not-causal-removal-ack',
                           heldResponse=receipt, droppedResponse=dropped['receipt'], selectedItemIds=selected,
                           originallySelected=len(selected), stillListed=remaining, replacementItem=replacement,
                           manualRefreshGet=fresh[0], qtRemovePosts=1, replayPosts=0, localFallbackWrites=0,
                           revisionChain=[0, 1, 2, 3, 4],
                           proofLimit='Current-list membership after lost native acknowledgment; not causal removal success.')
        return final

    def run(self):
        require(LOCALE in ('zh_CN', 'en_US', 'en_GB'), 'Unsupported witness locale')
        self.report['locale'] = LOCALE
        host = self.start_host()
        self.ui = ui = UI(self.children, self.report)
        ui.launch(host)
        self.scope = host.initial['snapshot']['scope']
        require(self.scope['workspaceId'] is None and self.scope['sessionId'] is None,
                'Copy witness requires the real desktop global scope')
        initial = self.observe(host, 'initial-empty', [])
        require(self.disk() is None and initial['snapshot']['revision'] == 0, 'Witness profile was not empty')
        baseline_gets = len(ack.gets(initial))
        self.report['initialQtGets'] = baseline_gets
        final = (self.reset_scene if self.report['scene'] == SCENES[0] else self.reconcile_scene)(host, baseline_gets)
        self.report.update(finalSnapshot=final['snapshot'], requests=ack.route_rows(final), finalStorage=w.business_storage())
        ui.close_qt()
        if self.peer is not None:
            self.peer.close()
            self.peer = None
        host.close()
        ui.legacy_unchanged('final')


def main():
    os.umask(0o077)
    report = {'test': 'portal_copy_feedback_x11', 'scene': os.environ.get('W7_PORTAL_SCENE'),
              'status': 'failed', 'children': [], 'checkpoints': [], 'cleanupErrors': []}
    proof = Proof(report)
    try:
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        try:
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
                           else 'Private copy feedback witness failed; see last action and child exits'}
    finally:
        w.save(w.OUTPUT / 'result.json', report)
    marker = 'SUCCESS' if report['status'] == 'passed' else 'FAILED'
    w.save(w.OUTPUT / marker, {'test': report['test'], 'scene': report['scene'], 'status': report['status'],
                              'evidence': 'result.json'})
    print(marker, report['test'], report['scene'], flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
