#!/usr/bin/env python3
"""Real native commit/reply loss, same-Qt relogin, independent adds and cold readback."""
import hashlib
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
from desktop import (HERE, Process, Proof, by_id, client_storage, environment,
                     ids, private_env, projection, record, require, safe_error, stamp)

CONTROL = 'W1 F050 unchanged control'
TARGET = 'W1 F050 same text explicit add'
UNSENT = 'W1 F050 separate unsent draft'
TEXTS = (CONTROL, TARGET, UNSENT)


class AckLossProof(Proof):
    def __init__(self, directory):
        super().__init__(directory)
        self.report.update(feature='Todo-add-ack-loss', mode='--ack-loss',
                           launch='run-isolated.sh --ack-loss; untouched formal --todo in each Qt generation',
                           scope='Normal add, zero-byte lost receipt, same-Qt logout/login, explicit GET, two independent same-text adds, explicit draft save, cold reopen')
        self.report['todoIds'] = []
        self.report['inputs'] = dict(control=CONTROL, originalAndIndependentAdds=TARGET, unrelatedDraft=UNSENT)

    def observe(self, phase):
        state = super().observe(phase)
        require(isinstance(state.get('gets'), list), 'Native host must distinguish client and observer GETs')
        for source, key in (('client', 'clientGetCount'), ('observer', 'observerGetCount'), ('probe', 'probeGetCount')):
            require(type(state.get(key)) is int and state[key] == sum(row['source'] == source for row in state['gets']),
                    'Native GET ledger/counter mismatch: ' + source)
        require(all(row['source'] in ('client', 'observer', 'probe') for row in state['gets']),
                'Unattributed native GET in the acknowledgement proof')
        require(state['pendingGets'] == 0 and state['unexpectedAbortCount'] == 0 and state['extraResponseWrites'] == 0,
                'Observation must drain real GETs with no unplanned abort or extra response write')
        return state

    def control(self, op, **values):
        started = stamp()
        response = self.host.ask(op, **values)
        self.event(op, hostPid=self.host.info['pid'], barrierStart=started,
                   command=dict(op=op, **values), response=response)
        return response

    def unchanged(self, before, after, phase):
        self.check(all(after[key] == before[key] for key in ('snapshot', 'disk', 'writes', 'sessions')),
                   phase + ': exact owner rows, disk, POST ledger and native chats are unchanged')

    def no_client_read(self, before, after, phase):
        self.check(after['clientGetCount'] == before['clientGetCount'],
                   phase + ': no automatic client GET recovers the pending outcome')

    def ack_ui(self, actor, op, stage, snapshot, text, artifact):
        return self.ui(actor, op, stage=stage, snapshot=snapshot, text=text, sentText=TARGET, artifact=artifact)

    def stop_client(self, actor):
        closed = self.ui(actor, 'quit')
        actor.info['shutdown'] = closed
        actor.info['actorExit'] = actor.child.wait(timeout=12)
        actor.stopped = True
        self.check(closed['qtExit'] == 0 and closed['normal'] is True and actor.info['actorExit'] == 0,
                   actor.name + ': actual Qt and actor exit zero by physical Alt+F4')
        storage = client_storage(Path(actor.info['client']['xdg']).parent,
                                 row_ids=self.report['todoIds'], texts=TEXTS, scan=True)
        self.event(actor.name + '-no-local-business-or-draft-storage', storage=storage)


def run():
    os.umask(0o077)
    lane, app, plugin, state, directory = environment()
    proof, owned = AckLossProof(directory), []
    node = Path(os.environ['F050_MODULES']) / 'node/bin/node'
    require(node.is_file(), 'Missing supplied Node runtime')
    proof.report['environment'] = dict(driverLocale='C.UTF-8', qtLocale='zh_CN.UTF-8', source=os.environ['F050_SOURCE_ROOT'],
        build=os.environ['F050_BUILD_ROOT'],
        namespaces={kind: os.readlink('/proc/self/ns/' + kind) for kind in ('net', 'mnt', 'pid')})
    proof.report['binaries'] = {}
    for kind, path in (('desktop', app), ('plugin', plugin)):
        with path.open('rb') as stream:
            proof.report['binaries'][kind] = dict(path=str(path), sha256=hashlib.file_digest(stream, 'sha256').hexdigest())

    def start_host(generation, expected=None):
        proof.generation = generation
        host = Process('host-g' + str(generation), [node, HERE / 'host.mjs', generation],
                       private_env(lane, state, 'host', generation))
        proof.host = host
        owned.append(host)
        proof.report['processes'][host.name] = host.info
        ready = host.read(seconds=90)
        require(ready.get('ready') is True, 'Native host did not become ready')
        host.ready = True
        launch, origin = urlsplit(ready['url']), ready['origin']
        require(launch.scheme == 'http' and launch.hostname == '127.0.0.1' and launch.port and not launch.username and
                origin == 'http://127.0.0.1:' + str(launch.port), 'One owned private loopback origin is required')
        require(ready['pid'] == host.child.pid, 'Wrong actual native host process')
        host.info.update(pid=ready['pid'], origin=origin, owner=ready['owner'],
                         plugin=ready['plugin'], registration=ready['registration'])
        proof.check(ready['plugin'] == proof.report['binaries']['plugin'],
                    'Native host loads the exact designated stock public Todo plugin')
        initial = proof.observe('generation-start')
        proof.check(initial['snapshot']['owner'] == ready['owner'] and not initial['writes'] and
                    initial['clientGetCount'] == 0, 'Native generation starts without a client read or mutation')
        if expected is None:
            proof.report['nativeSessions'] = initial['sessions']
        else:
            proof.check(origin == expected['origin'] and ready['pid'] != expected['pid'],
                        'Cold native host is a new process at the original authority origin')
            proof.check(all(initial[key] == expected[key] for key in ('snapshot', 'disk', 'sessions')),
                        'Cold native host restores the exact owner, IDs, revisions, disk bytes and native chats')
        return ready, initial

    def start_client(generation, ready, initial):
        actor = Process('A-g' + str(generation), ['xvfb-run', '-a', '-s', '-screen 0 1600x1000x24 -nolisten tcp -noreset',
            'dbus-run-session', '--', sys.executable, '-B', HERE / 'actor.py', app],
            private_env(lane, state, 'A', generation))
        owned.append(actor)
        proof.report['processes'][actor.name] = actor.info
        # The login capability stays in anonymous pipes, never argv or evidence.
        actor.send(dict(url=ready['url'], snapshot=initial['snapshot']))
        client = actor.read()
        require(client.get('ready') is True, 'Formal --todo did not become ready')
        actor.ready, actor.info['client'] = True, client
        proof.check(client['argv'] == [str(app), '--todo'] and client['defaultShared'] is True and
                    not client['actions'] and client['initialView']['ownerId'] == ready['owner']['hostId'],
                    actor.name + ': first authority read precedes every physical input in untouched formal --todo')
        proof.event(actor.name + '-first-read', client=client)
        opened = proof.observe(actor.name + '-after-first-read')
        proof.unchanged(initial, opened, actor.name + '-opening-is-not-a-write')
        client_reads = [row for row in opened['gets'] if row['source'] == 'client']
        proof.check(opened['clientGetCount'] >= 1 and all(row['http'] == 200 and not row['aborted'] for row in client_reads),
                    actor.name + ': untouched first read reaches the real native GET route')
        if generation == 3:
            original = proof.report['processes']['A-g1']['client']
            proof.check(client['pid'] != original['pid'] and client['home'] == original['home'] and
                        client['xdg'] == original['xdg'], 'Cold Qt uses the original private client profile in a new process')
        return actor, opened

    exit_code = 0
    try:
        ready, virgin = start_host(1)
        actor, initial = start_client(1, ready, virgin)
        owner, original_qt_pid = initial['snapshot']['owner'], actor.info['client']['pid']
        proof.check(not initial['snapshot']['items'] and not initial['writes'], 'Virgin native owner has no seeded Todo rows')

        normal = proof.ui(actor, 'add', text=CONTROL, keyboard=True, artifact='normal-control-saved')
        control = proof.mutation(initial, dict(op='add', owner=owner, text=CONTROL), 'control-added-normally')
        proof.check(len(control['snapshot']['items']) == 1, 'Exactly one control row commits before the target add')
        proof.check(normal['saveStatus'] == '待办已添加。' and normal['draftText'] == '',
                    'Normal acknowledgement visibly confirms saving and clears only its submitted draft')
        control_row = control['snapshot']['items'][0]
        control_id = control_row['id']
        proof.report['todoIds'] = [control_id]
        proof.ui(actor, 'view', snapshot=control['snapshot'], artifact='normal-control-confirmed')

        typed = proof.ui(actor, 'draft-add', text=TARGET, keyboard=True, artifact='target-typed-only')
        typed_only = proof.quiet(control, 'typed-target-zero-post', seconds=.4)
        proof.check(typed['draftText'] == TARGET and typed_only['postCount'] == 1 and
                    all(row['request'] != dict(op='add', owner=owner, text=TARGET) for row in typed_only['writes']),
                    'The original typed target has zero POSTs; only the earlier control is durable')

        sequence = typed_only['postCount'] + 1
        armed = proof.control('hold-next-reply')
        proof.check(armed == dict(armed=sequence), 'Private host barrier arms only the single next native reply')
        submitted = proof.ui(actor, 'submit-add', text=TARGET, keyboard=True, artifact='original-add-awaiting-ack')
        held_result = proof.control('wait-held-reply', sequence=sequence)
        held = held_result['held']
        request = dict(op='add', owner=owner, text=TARGET)
        proof.check(held['sequence'] == sequence and held['http'] == 200 and held['request'] == request and
                    held['authenticated'] is True and held['nativeAccepted'] is True and
                    held['authenticationBasis'] == 'native-owner-exact-route-response',
                    'Held native HTTP 200 is the authenticated accepted response to the original target add')
        proof.check(held['nativeEnded'] is True and held['delivery']['state'] == 'held' and held['delivery']['bytes'] == 0 and
                    held['delivery']['finished'] is False and held['delivery']['intentionalAbort'] is False and
                    held['bytes'] > 0 and all(re.fullmatch(r'[0-9a-f]{64}', held[key]) for key in ('sha256', 'requestSha256')),
                    'Complete native request/response bytes are fingerprinted, but zero acknowledgement bytes reached Qt')
        committed = proof.mutation(typed_only, request, 'target-durable-before-ack-cutoff')
        proof.check(held['response'] == committed['writes'][-1]['response'] and
                    held['response']['snapshot'] == committed['snapshot'] and held_result['disk'] == committed['disk'] and
                    committed['pendingReplies'] == 1 and committed['intentionalAbortCount'] == 0,
                    'Gated native response, independent authenticated observer and disk agree while its sole reply is still held')
        new_ids = set(ids(committed['snapshot'])) - {control_id}
        proof.check(len(new_ids) == 1 and len(committed['snapshot']['items']) == 2,
                    'The accepted target creates exactly one new stable ID, not a title-based match')
        target_id = new_ids.pop()
        target_row = by_id(committed['snapshot'])[target_id]
        proof.report['todoIds'].append(target_id)
        proof.report['identities'] = dict(owner=owner, control=control_id, target=target_id)
        proof.check(target_row['text'] == TARGET and target_row['done'] is False and
                    by_id(committed['snapshot'])[control_id] == control_row,
                    'Target retains its native ID/revision and every control field remains unchanged')
        proof.check(sum(row['id'] == target_id for row in held['response']['snapshot']['items']) == 1 and
                    sum(row['id'] == target_id for row in committed['disk']['items']) == 1,
                    'The exact target ID occurs once in both the real native receipt and disk')
        proof.check(submitted['submittedText'] == TARGET and
                    projection(dict(items=submitted['rows'])) == projection(control['snapshot']),
                    'Held Qt still shows only its confirmed control, not an optimistic success or rollback')
        proof.event('pre-drop-native-commit-proof', qtPid=original_qt_pid, hostPid=committed['pid'],
                    sequence=sequence, connection=held['connection'], control=control_row, target=target_row,
                    held=held, authority=committed)

        drop_result = proof.control('drop-held-reply', sequence=sequence)
        dropped = drop_result['dropped']
        proof.check(all(dropped[key] == held[key] for key in
                        ('sequence', 'connection', 'http', 'request', 'response', 'authenticated', 'nativeAccepted',
                         'nativeCompletedAt', 'requestSha256', 'bytes', 'sha256')) and
                    dropped['owner'] == owner and dropped['id'] == target_id and
                    dropped['diskSha256'] == committed['disk']['sha256'] and drop_result['disk'] == committed['disk'] and
                    dropped['completedAt'] >= held['nativeCompletedAt'],
                    'Precise cutoff binds the original connection, request, response, native ID and unchanged durable bytes')
        proof.check(dropped['delivery']['state'] == 'dropped' and dropped['delivery']['bytes'] == 0 and
                    dropped['delivery']['finished'] is False and dropped['delivery']['intentionalAbort'] is True,
                    'The original reply is intentionally lost, never released or replaced')
        lost = proof.observe('after-exact-reply-drop')
        proof.check(all(lost[key] == committed[key] for key in ('snapshot', 'disk', 'sessions')) and
                    lost['postCount'] == sequence and lost['writes'][:-1] == committed['writes'][:-1] and
                    lost['writes'][-1]['request'] == request and lost['writes'][-1]['response'] == held['response'] and
                    lost['writes'][-1]['delivery']['intentionalAbort'] is True and lost['writes'][-1]['aborted'] is True and
                    lost['pendingReplies'] == 0 and lost['intentionalAbortCount'] == 1 and lost['droppedReplySequence'] == sequence,
                    'Exactly one intentional transport loss leaves no held reply and does not roll back either native row')

        pending = proof.ack_ui(actor, 'ack-state', 'pending', control['snapshot'], '', 'result-pending-verification')
        proof.check(pending['sentText'] == TARGET and pending['draftText'] == '' and pending['qtPid'] == original_qt_pid,
                    'Same Qt process displays 结果待确认 and separates sent text from its genuinely empty unsent draft')
        proof.check(not pending['confirmedSuccess'] and pending['reviewStatus'] != [normal['saveStatus']],
                    'Lost receipt shows an unconfirmed result, never the normal saved confirmation')
        proof.ack_ui(actor, 'ack-return', 'pending', control['snapshot'], '', 'blind-return-after-loss')
        no_replay = proof.quiet(lost, 'lost-target-blind-return-no-replay', seconds=2.2)
        proof.no_client_read(committed, no_replay, 'pending-before-deliberate-refresh')

        # The outstanding field is read-only until the loss is known. Only now type an unrelated draft.
        proof.ui(actor, 'draft-add', text=UNSENT, keyboard=True, artifact='unrelated-unsent-draft-after-loss')
        proof.ack_ui(actor, 'ack-return', 'pending', control['snapshot'], UNSENT, 'pending-return-preserves-new-draft')
        before_disconnect = proof.quiet(no_replay, 'pending-unrelated-draft-zero-post', seconds=.4)
        proof.no_client_read(no_replay, before_disconnect, 'unrelated-input-does-not-recover-authority')

        # This is a real logout/login through the product's settings, not a poll or a new Qt process.
        unknown_snapshot = dict(owner=owner, items=[])
        disconnected = proof.ack_ui(actor, 'ack-disconnect', 'disconnected', unknown_snapshot, UNSENT,
                                    'same-qt-physically-disconnected')
        offline = proof.quiet(before_disconnect, 'logout-with-pending-add-zero-post', seconds=.4)
        proof.no_client_read(before_disconnect, offline, 'logout-does-not-recover-authority')
        proof.check(disconnected['qtPid'] == original_qt_pid and disconnected['ownerId'] is None and
                    disconnected['draftText'] == UNSENT and disconnected['sentText'] == TARGET and
                    disconnected['connection']['status'] == '尚未连接 DSH',
                    'Actual product logout keeps the original Qt and separate draft/review, without claiming a live owner')
        reconnected = proof.ack_ui(actor, 'ack-relogin', 'reconnected', unknown_snapshot, UNSENT,
                                   'same-qt-relogged-in-awaiting-explicit-read')
        before_refresh = proof.quiet(offline, 'hot-relogin-zero-post-or-replay', seconds=2.2)
        proof.no_client_read(offline, before_refresh, 'hot-relogin-does-not-silently-reconcile-the-add')
        proof.check(reconnected['qtPid'] == original_qt_pid and before_refresh['pid'] == committed['pid'] and
                    reconnected['connection']['status'] == '已登录 DSH' and reconnected['draftText'] == UNSENT and
                    reconnected['sentText'] == TARGET and before_refresh['snapshot']['owner'] == owner and
                    before_refresh['sessions'] == proof.report['nativeSessions'],
                    'Physical relogin reaches the same live native authority and leaves its original chat identities/history unchanged')
        proof.report['hotReconnect'] = dict(qtPid=original_qt_pid, hostPid=committed['pid'], origin=ready['origin'],
            mechanism='Todo connection button → settings Disconnect → same launch capability via private stdin → Connect',
            disconnected=disconnected['connection'], reconnected=reconnected['connection'],
            draft=UNSENT, sentText=TARGET, additionalPosts=before_refresh['postCount'] - before_disconnect['postCount'],
            nativeSessionsUnchanged=True, coldRestart=False)

        # Sample the native GET before taking the accessibility snapshot and screenshot:
        # normal polling resumes as soon as the explicit refresh succeeds.
        proof.ui(actor, 'ack-refresh')
        refreshed = proof.observe('after-explicit-ui-refresh')
        proof.unchanged(before_refresh, refreshed, 'explicit-refresh-is-get-not-post')
        proof.check(refreshed['clientGetCount'] == before_refresh['clientGetCount'] + 1,
                    'One physical 刷新共享待办 causes exactly one new client GET, distinct from observer GETs')
        old_reads = before_refresh['clientGetCount']
        refresh_reads = [row for row in refreshed['gets'] if row['source'] == 'client'][old_reads:]
        proof.check(len(refresh_reads) == 1 and refresh_reads[0]['http'] == 200 and not refresh_reads[0]['aborted'],
                    'Explicit recovery GET completes successfully on the real native route')
        reviewed = proof.ack_ui(actor, 'ack-state', 'reviewed', committed['snapshot'], UNSENT,
                                'explicit-get-restores-original-id')
        proof.check(reviewed['qtPid'] == original_qt_pid and refreshed['pid'] == committed['pid'] and
                    refreshed['snapshot']['owner'] == owner and reviewed['draftText'] == UNSENT,
                    'The same Qt and host recover one authority without losing unrelated unsent input')
        restored = by_id(dict(items=reviewed['rows']))
        proof.check(all(restored[target_id][key] == target_row[key] for key in ('id', 'text', 'done', 'revision')) and
                    all(restored[control_id][key] == control_row[key] for key in ('id', 'text', 'done', 'revision')),
                    'Actual UI descriptions restore the original durable target and unchanged control by stable ID/revision')
        proof.event('explicit-get-correlation', qtPid=original_qt_pid, hostPid=refreshed['pid'], reads=refresh_reads,
                    clientGetCountBefore=old_reads, clientGetCountAfter=refreshed['clientGetCount'],
                    target=target_row, control=control_row)

        proof.ack_ui(actor, 'ack-return', 'reviewed', committed['snapshot'], UNSENT, 'review-still-gates-blind-return')
        still_reviewing = proof.quiet(refreshed, 'reviewed-return-zero-post', seconds=.4)
        finished = proof.ack_ui(actor, 'ack-finish', 'finished', committed['snapshot'], UNSENT,
                               'end-review-preserves-unrelated-draft')
        proof.check(finished['draftText'] == UNSENT and finished['sentText'] is None and finished['submitEnabled'],
                    '结束核对 clears only the review record, preserves the unrelated draft, and does not send it')
        settled = proof.quiet(still_reviewing, 'end-review-no-post-or-replay', seconds=2.2)
        proof.check(settled['postCount'] == 2 and settled['sessions'] == proof.report['nativeSessions'],
                    'Only the normal control and original target were ever posted; no retry, duplicate, task mirror or replay')
        proof.report['reviewDecision'] = dict(control='结束核对', unrelatedDraft=UNSENT,
            reeditControl='重新编辑上次新增', reeditActivated=False,
            reason='The separate unsent quick draft stays untouched; two new explicit adds use the product new-entry dialog')

        independent_ids = []
        for ordinal in (1, 2):
            explicit = proof.ui(actor, 'add-dialog', text=TARGET, preserveDraft=UNSENT, keyboard=True,
                                artifact='independent-same-text-' + str(ordinal))
            previous = settled
            settled = proof.mutation(previous, request, 'independent-same-text-' + str(ordinal) + '-one-post')
            added_ids = set(ids(settled['snapshot'])) - set(ids(previous['snapshot']))
            proof.check(len(added_ids) == 1 and explicit['draftText'] == UNSENT and explicit['saveStatus'] == normal['saveStatus'],
                        'Independent same-text add ' + str(ordinal) + ' saves once while retaining the unrelated quick draft')
            ident = added_ids.pop()
            proof.check(ident == explicit['addedRow']['id'] and ident != target_id and ident not in independent_ids and
                        all(by_id(settled['snapshot'])[key] == row for key, row in by_id(previous['snapshot']).items()),
                        'Independent add receives a distinct native ID without modifying any existing item')
            independent_ids.append(ident)
            proof.report['todoIds'].append(ident)
            proof.ack_ui(actor, 'ack-state', 'finished', settled['snapshot'], UNSENT,
                         'independent-same-text-' + str(ordinal) + '-draft-still-retained')
            settled = proof.quiet(settled, 'independent-same-text-' + str(ordinal) + '-no-replay', seconds=.4)

        proof.check(settled['postCount'] == 4 and
                    sum(row['request'] == request for row in settled['writes']) == 3,
                    'The uncertain original add plus two later explicit same-text confirmations are three distinct writes, not title deduplication')
        proof.report['identities']['independentSameText'] = independent_ids
        proof.report['draftLifetime'] = dict(text=UNSENT, retainedInSameQtThrough=[
            'unconfirmed-result', 'disconnect', 'relogin', 'explicit-refresh', 'end-review', 'independent-add-1', 'independent-add-2'],
            coldDraftPersistenceClaimed=False, closePolicy='Explicitly save the retained draft before cold shutdown')
        saved_draft = proof.ui(actor, 'submit-draft', text=UNSENT, keyboard=True, artifact='unrelated-draft-explicitly-saved')
        previous = settled
        settled = proof.mutation(previous, dict(op='add', owner=owner, text=UNSENT), 'unrelated-draft-explicit-save-one-post')
        draft_ids = set(ids(settled['snapshot'])) - set(ids(previous['snapshot']))
        proof.check(len(draft_ids) == 1 and saved_draft['draftText'] == '' and saved_draft['saveStatus'] == normal['saveStatus'] and
                    all(by_id(settled['snapshot'])[key] == row for key, row in by_id(previous['snapshot']).items()),
                    'Only a final deliberate Return saves the preserved draft; nothing is silently discarded for the cold test')
        draft_id = draft_ids.pop()
        proof.check(draft_id == saved_draft['addedRow']['id'] and settled['postCount'] == 5,
                    'The explicitly saved independent draft has its own fifth POST and durable ID')
        proof.report['todoIds'].append(draft_id)
        proof.report['identities']['explicitlySavedDraft'] = draft_id
        proof.ack_ui(actor, 'ack-state', 'finished', settled['snapshot'], '', 'all-five-explicit-items-before-cold-close')
        proof.stop_client(actor)
        settled = proof.quiet(settled, 'normal-qt-close-without-post', seconds=.4)
        proof.stop_host(settled)

        ready, cold = start_host(2, settled)
        cold_actor, cold_opened = start_client(3, ready, cold)
        cold_ui = proof.ack_ui(cold_actor, 'ack-state', 'finished', cold['snapshot'], '', 'cold-no-input-exact-native-rows')
        proof.check(cold_opened['snapshot'] == settled['snapshot'] and cold_opened['disk'] == settled['disk'] and
                    not cold_opened['writes'], 'Cold Qt and cold host expose identical durable state without an extra POST')
        cold_rows = by_id(dict(items=cold_ui['rows']))
        proof.check(set(cold_rows) == set(proof.report['todoIds']) and len(cold_rows) == 5 and
                    all(all(cold_rows[ident][key] == row[key] for key in ('id', 'text', 'done', 'revision'))
                        for ident, row in by_id(settled['snapshot']).items()),
                    'Cold UI reads the original, both independent same-text IDs, control and explicitly saved draft without extra items')
        proof.report['coldRead'] = dict(control=cold_rows[control_id], originalTarget=cold_rows[target_id],
            independentSameText=[cold_rows[ident] for ident in independent_ids], explicitlySavedDraft=cold_rows[draft_id],
            quickField=cold_ui['draftText'], draftPersistenceClaimed=False, additionalPosts=cold_opened['postCount'])
        cold_settled = proof.quiet(cold_opened, 'cold-first-read-no-input-no-duplicate', seconds=2.2)
        proof.stop_client(cold_actor)
        cold_settled = proof.quiet(cold_settled, 'cold-normal-close-no-post', seconds=.4)
        proof.stop_host(cold_settled)
        proof.report['nativeWriteCounts'] = dict(normalControl=1, originalTargetBeforeDrop=1,
            pendingThroughHotReconnectAndReview=0, independentSameText=[1, 1], explicitUnrelatedDraftSave=1,
            generation1=settled['postCount'], coldRelaunch=cold_settled['postCount'])
        proof.report['clientGetCounts'] = dict(beforeExplicitRefresh=before_refresh['clientGetCount'],
            afterExplicitRefresh=refreshed['clientGetCount'], generation1=settled['clientGetCount'],
            coldRelaunch=cold_settled['clientGetCount'])
    except Exception as error:
        exit_code = 50 if isinstance(error, AssertionError) else 2
        proof.report.update(error=safe_error(error), failedGeneration=proof.generation)
    finally:
        for process in reversed(owned):
            if process.ready and not process.stopped and process.child.poll() is None:
                try:
                    process.info['failureShutdown'] = process.ask('quit')
                    process.child.wait(timeout=12)
                except Exception as error:
                    process.info['cleanupError'] = safe_error(error)
            process.cleanup()
        proof.report.update(passed=exit_code == 0, exitCode=exit_code, finished=stamp())
        record(directory / 'processes.json', proof.report['processes'])
        record(directory / 'Todo-authority.json', proof.report)
        (directory / 'Todo-authority.exitcode').write_text(str(exit_code) + '\n')
    print('Todo-ack-loss=' + str(exit_code) + ' evidence=' + str(directory), flush=True)
    return exit_code


if __name__ == '__main__':
    try:
        require(len(sys.argv) == 1, 'Run ack_loss.py without arguments through run-isolated.sh --ack-loss')
        result = run()
    except Exception as error:
        result = 2
        directory = Path(os.environ['F050_RUN'])
        if directory.is_dir() and not (directory / 'Todo-authority.json').exists():
            record(directory / 'Todo-authority.json', dict(feature='Todo-add-ack-loss', passed=False, exitCode=result,
                   error=safe_error(error), finished=stamp()))
            (directory / 'Todo-authority.exitcode').write_text(str(result) + '\n')
        print('Todo-ack-loss infrastructure refusal: ' + safe_error(error), file=sys.stderr, flush=True)
    raise SystemExit(result)
