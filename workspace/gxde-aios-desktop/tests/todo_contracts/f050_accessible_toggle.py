"""Installed Qt Toggle action, pending guard, cold recovery and retired-reference safety."""
from hashlib import sha256
from pathlib import Path
import signal
import sys
from types import SimpleNamespace

import f050
import f125

# Separate real-login clients seed/retire rows through the public business route.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from todo_edit_conflict.journey import _Peer, ROUTE
from f050_accessible_ui import act, attach


PREFIX = 'f050-accessible-toggle'


def _boundary(lab, label, before, *, phase, request=None, client=None):
    after = f050._checkpoint(lab, label, before,
                             'todo' if request is not None else None, request)
    effect = f050._todo_effect(before, after, request) if request is not None else None
    delta = after['posts'][len(before['posts']):]
    if client is not None:
        receipt, = delta
        assert (client['method'] == 'POST' and client['path'] == ROUTE
                and client['http'] == receipt['status']
                and client['request'] == receipt['request']
                and client['requestSha256'] == receipt['requestSha256']
                and client['response'] == receipt['response']), \
            'Independent peer and completed real Host receipts disagree'
    lab.save(label + '-delta', dict(
        phase=phase, beforePostCount=len(before['posts']), afterPostCount=len(after['posts']),
        postDelta=len(delta), receipts=delta, expectedRequest=request,
        confirmedRow=effect, independentClient=client))
    return after


def _idle(lab, label, state, *, phase):
    # Observe more than two stock polling intervals, including delayed retries.
    f125._quiet(lab, state, label + '-poll-intervals')
    return _boundary(lab, label, state, phase=phase)


def _login(lab, state, label):
    peer = _Peer(SimpleNamespace(endpoint=state['origin'] + ROUTE,
                                launch_env=lambda: {'GXDE_DSH_LAUNCH_URL': lab.url}))
    login, selected = peer.login(), peer.select_owner()
    assert (selected['response'] == dict(ok=True, snapshot=state['todo'])
            and peer.owner == state['todo']['owner']), 'Peer selected a different authority'
    # _Peer exposes only sanitized login metadata, never its URL/cookies/headers.
    evidence = dict(login=login, selectedOwner=selected)
    peer.safe_json(evidence)
    lab.save(label, evidence)
    return peer


def _capture(actor, state, ident):
    captured = actor.call('capture', snapshot=state['todo'], id=ident)
    row = f050._row(state['todo'], ident)
    assert (captured['ownerId'] == state['todo']['owner']['hostId']
            and captured['id'] == ident and captured['revision'] == row['revision']
            and captured['done'] is row['done']), 'Captured checkbox lost its authoritative row'
    assert (isinstance(captured['ref'], list) and len(captured['ref']) == 2
            and all(isinstance(part, str) and part for part in captured['ref'])
            and isinstance(captured['actionName'], str) and captured['actionName']), \
        'Capture omitted the original AT-SPI object and advertised action'
    return captured


def _dispatch(captured, evidence, *, positive=False):
    assert (evidence['attempted'] is True and evidence['ref'] == captured['ref']
            and evidence['actionName'] == captured['actionName']
            and evidence['doActionIssued'] is True and evidence['phase'] == 'DoAction'
            and isinstance(evidence['status'], str) and evidence['status']
            and (evidence['accepted'] is None or type(evidence['accepted']) is bool)), \
        'Accessible attempt did not retain its original object/action evidence'
    if positive:
        assert evidence['accepted'] is True, 'Live Qt Toggle action was not accepted'
    # Disabled/defunct bridges may refuse the original action; acceptance is not
    # the business outcome. Exact native POST deltas below establish that outcome.


def _process_state(proc):
    assert proc.poll() is None, 'Owned disposable Host exited during the pending proof'
    status = next(line.split(':', 1)[1].strip()
                  for line in Path('/proc/%d/status' % proc.pid).read_text().splitlines()
                  if line.startswith('State:'))
    return dict(pid=proc.pid, state=status.split()[0], description=status)


def _confirmed(lab, actor, before, label, request, action):
    after = _boundary(lab, label, before, phase='exercise', request=request)
    view = actor.call('view', snapshot=after['todo'])
    photo = lab.photo(actor, label + '-confirmed')
    evidence = lab.save(label + '-action', dict(
        input=action, readback=view, expectedRequest=request,
        receipt=after['posts'][-1], photo=photo))
    after = _idle(lab, label + '-no-resend', after, phase='exercise')
    return after, evidence


def _close_generation(lab, actor, state, label, *, phase):
    desktop = lab.close(actor)
    assert (desktop['pid'] == actor.identity['qtPid']
            and desktop['qtExit'] == desktop['exit'] == 0), 'Installed Qt did not exit cleanly'
    state = _boundary(lab, label + '-qt-quit-no-posts', state, phase=phase)
    final = lab.stop_host()
    f050._validate(final)
    assert all(final[key] == state[key] for key in ('pid', 'todo', 'portal', 'posts')), \
        'Host shutdown submitted or changed native state'
    host = lab.processes[-1]
    assert (host['kind'] == 'host' and host['pid'] == state['pid']
            and host['exit'] == 0), 'Owned distribution Host did not exit cleanly'
    exits = lab.save(label + '-exits', dict(desktop=desktop, host=host))
    return final, exits


def run(lab):
    try:
        boot = lab.start_host()
        f050._validate(boot)
        assert (lab.generation == 1 and boot['posts'] == [] and boot['todo']['items'] == []
                and boot['portal']['items'] == [] and boot['portal']['revision'] == 0), \
            'Require fresh private native service storage'
        owner = boot['todo']['owner']
        peer = _login(lab, boot, PREFIX + '-setup-login')
        state = _boundary(lab, PREFIX + '-setup-login-read-only', boot, phase='setup')
        added = []
        for index in (1, 2):
            request = peer.add('F050 同名事项：按原始 ID 切换完成状态')
            state = _boundary(lab, PREFIX + '-seed-' + str(index), state,
                              phase='setup', request=request, client=peer.post(request))
            added.append(state['todo']['items'][0])
        original, sibling = added
        ident = original['id']
        assert (ident != sibling['id'] and original['text'] == sibling['text']
                and original['revision'] == sibling['revision'] == 1
                and original['done'] is sibling['done'] is False
                and state['todo']['items'] == [sibling, original]
                and len(state['posts']) == 2), 'Seeds must be distinct same-text IDs in prepend order'
        seeded = state
        sibling_bytes = f050._bytes(sibling)
        lab.save(PREFIX + '-operation-baseline', dict(
            phase='setup', seedPostCount=2, testedPostCount=0, receipts=seeded['posts'],
            original=original, sibling=sibling, targetIndex=1,
            orderRevision=seeded['todo']['orderRevision'],
            purpose='Independent authenticated setup; excluded from tested Toggle writes'))

        actor = lab.open('AccessibleToggle', '--todo', locale='zh_CN.UTF-8')
        first_identity = actor.identity
        lab.save(PREFIX + '-first-view', actor.call('view', snapshot=state['todo']))
        captured = _capture(actor, state, ident)
        lab.save(PREFIX + '-original-checkbox', captured)
        state = _boundary(lab, PREFIX + '-capture-read-only', state, phase='exercise')
        request = dict(op='update', owner=owner, id=captured['id'],
                       expectedRevision=captured['revision'], patch={'done': True})

        # Only this Lab's disposable distribution Host is paused. No observer
        # request is made while it is stopped; real pending UI is read by its seat.
        proc = lab.host.proc
        assert proc.pid == state['pid'] == boot['pid'] and proc.poll() is None
        hold = dict(hostPid=proc.pid, scope='owned lab.host.proc only')
        try:
            proc.send_signal(signal.SIGSTOP)
            hold['stopSignal'] = 'SIGSTOP'
            hold['stoppedBefore'] = lab.wait(
                lambda: (value := _process_state(proc))['state'] == 'T' and value,
                'Owned Host stopped in /proc', seconds=3)
            first = actor.call('a11y')
            _dispatch(captured, first, positive=True)
            pending = actor.call('pending', id=ident, revision=captured['revision'], done=False)
            pending_photo = lab.photo(actor, PREFIX + '-pending-unchecked-disabled')
            blocked = actor.call('blocked')
            _dispatch(captured, blocked)
            still_pending = actor.call('pending', id=ident, revision=captured['revision'], done=False)
            hold['stoppedAfter'] = _process_state(proc)
            assert hold['stoppedAfter']['state'] == 'T', 'Host resumed before pending/blocked observations'
            lab.save(PREFIX + '-pending-and-blocked', dict(
                capture=captured, first=first, pending=pending, blocked=blocked,
                stillPending=still_pending, photo=pending_photo))
        finally:
            # Resume even if accessibility, screenshot or a pending assertion fails.
            if proc.poll() is None:
                proc.send_signal(signal.SIGCONT)
                hold['resumeSignal'] = 'SIGCONT'
                hold['resumed'] = lab.wait(
                    lambda: (value := _process_state(proc))['state'] not in ('T', 't') and value,
                    'Owned Host resumed in /proc', seconds=3)
            lab.save(PREFIX + '-host-hold', hold)

        state, toggle_evidence = _confirmed(
            lab, actor, state, PREFIX + '-native-toggle', request,
            dict(capture=captured, first=first, blocked=blocked,
                 pendingEvidence=PREFIX + '-pending-and-blocked', hostHold=hold))
        assert len(state['posts']) == 3, 'Live Toggle plus disabled retry must yield one POST, not two'
        revisions = [original['revision'], f050._row(state['todo'], ident)['revision']]
        actions = [toggle_evidence]
        toggled = f050._row(state['todo'], ident)
        assert (revisions == [1, 2] and toggled['done'] is True
                and state['posts'][:2] == seeded['posts'] and state['todo']['items'] == [sibling, toggled]
                and state['todo']['orderRevision'] == seeded['todo']['orderRevision']), \
            'Only the original accessible target may change before the cold first read'
        durable, first_exits = _close_generation(
            lab, actor, state, PREFIX + '-generation-one', phase='exercise')

        cold = lab.start_host()
        f050._validate(cold)
        assert (lab.generation == 2 and cold['pid'] != boot['pid'] and cold['posts'] == []
                and cold['todo'] == durable['todo'] and cold['portal'] == durable['portal']), \
            'Cold distribution Host did not recover exact native rows without writes'
        lab.save(PREFIX + '-cold-before-qt', cold)
        actor = lab.open('AccessibleToggle', '--todo', locale='zh_CN.UTF-8')
        cold_identity = actor.identity
        assert (cold_identity['qtPid'] != first_identity['qtPid']
                and cold_identity['config'] == first_identity['config']
                and cold_identity['busHash'] != first_identity['busHash']), \
            'Cold Qt must be a fresh process/seat reopening the same private client profile'
        cold_view = actor.call('view', snapshot=cold['todo'])
        cold_photo = lab.photo(actor, PREFIX + '-cold-recovered-checked')
        lab.save(PREFIX + '-cold-first-read', dict(view=cold_view, photo=cold_photo))
        state = _boundary(lab, PREFIX + '-cold-read-zero-posts', cold, phase='cold-read')
        state = _idle(lab, PREFIX + '-cold-no-repair-or-resend', state, phase='cold-read')
        cold_proof = lab.save(PREFIX + '-cold-recovery-proof', dict(
            hostPid=cold['pid'], qtPid=cold_identity['qtPid'], posts=state['posts'],
            nativeSnapshot=state['todo'], firstRead=cold_view,
            testedPostCount=0, beforeIndependentRetirement=True))
        assert state['posts'] == [] and state['todo'] == durable['todo']

        # Log in the retirement peer without writing. Exercise the two physical
        # gestures only after recording the isolated cold read of the accessible write.
        cold_peer = _login(lab, cold, PREFIX + '-retirement-login')
        state = _boundary(lab, PREFIX + '-retirement-login-read-only', state, phase='retirement')
        for operation, done in (('mouse', False), ('space', True)):
            row = f050._row(state['todo'], ident)
            request = dict(op='update', owner=state['todo']['owner'], id=ident,
                           expectedRevision=row['revision'], patch={'done': done})
            action = actor.call(operation, snapshot=state['todo'], id=ident)
            state, evidence = _confirmed(lab, actor, state, PREFIX + '-' + operation, request, action)
            actions.append(evidence)
            revisions.append(f050._row(state['todo'], ident)['revision'])
        retired_capture = _capture(actor, state, ident)
        physical_receipts = state['posts']
        completed = f050._row(state['todo'], ident)
        assert (len(physical_receipts) == 2 and revisions == [1, 2, 3, 4] and completed['done'] is True
                and state['todo']['items'] == [sibling, completed]
                and state['todo']['orderRevision'] == seeded['todo']['orderRevision']), \
            'Mouse and Space must each update only the original row once'
        lab.save(PREFIX + '-retirement-original-checkbox', retired_capture)
        state = _boundary(lab, PREFIX + '-retirement-capture-read-only', state, phase='retirement')
        remove_request = cold_peer.remove(f050._row(state['todo'], ident))
        state = _boundary(lab, PREFIX + '-independent-retirement', state,
                          phase='retirement', request=remove_request, client=cold_peer.post(remove_request))
        assert state['todo']['items'] == [sibling] and state['posts'][:-1] == physical_receipts
        retirement_receipt = state['posts'][-1]
        survivor_view = actor.call('view', snapshot=state['todo'])
        lab.save(PREFIX + '-surviving-same-text-sibling', survivor_view)
        state = _boundary(lab, PREFIX + '-retired-view-no-posts', state, phase='retirement')

        # Never ask the seat to locate a replacement: defunct uses its cached
        # original bus/object path, even when the bridge already rejects it.
        defunct = actor.call('defunct')
        _dispatch(retired_capture, defunct)
        lab.save(PREFIX + '-defunct-action', dict(
            capture=retired_capture, attempt=defunct, survivingId=sibling['id'],
            beforePostCount=len(state['posts']), retirementReceipt=retirement_receipt))
        state = _boundary(lab, PREFIX + '-defunct-zero-new-posts', state, phase='defunct')
        state = _idle(lab, PREFIX + '-defunct-no-queued-replay', state, phase='defunct')
        lab.save(PREFIX + '-defunct-idle-view', actor.call('view', snapshot=state['todo']))
        final, cold_exits = _close_generation(
            lab, actor, state, PREFIX + '-generation-two', phase='defunct')
        assert (final['posts'] == physical_receipts + [retirement_receipt] and final['todo']['items'] == [sibling]
                and f050._bytes(final['todo']['items'][0]) == sibling_bytes
                and final['portal'] == durable['portal']), \
            'Retired cached action or shutdown changed the surviving sibling or replayed a POST'

        result = dict(
            case='f050_accessible_toggle', nativeActionBridge='Linux AT-SPI Action / Qt Toggle',
            owner=owner, originalId=ident, siblingId=sibling['id'], revisionPath=revisions,
            siblingCanonicalRowSha256=sha256(sibling_bytes).hexdigest(),
            seedPostCount=2, seedReceipts=seeded['posts'],
            testedPostCount=3, testedReceipts=durable['posts'][2:] + physical_receipts, actions=actions,
            hostPids=[boot['pid'], cold['pid']], qtPids=[first_identity['qtPid'], cold_identity['qtPid']],
            firstGenerationPostCount=len(durable['posts']), coldRecovery=cold_proof,
            coldGenerationPostCount=len(final['posts']), coldReadPostCount=0, coldTestedPostCount=len(physical_receipts),
            retirementPostCount=1, retirementReceipt=retirement_receipt,
            defunctAttempt=defunct, defunctNewPostCount=0,
            durableRows=f050._projection(durable['todo']), finalNativeSnapshot=final['todo'],
            processExits=[first_exits, cold_exits])
        return lab.save(PREFIX + '-result', result)
    finally:
        try:
            for remaining in tuple(lab.actors.values()):
                lab.close(remaining)
        finally:
            if lab.host is not None and not lab.actors:
                lab.stop_host()
