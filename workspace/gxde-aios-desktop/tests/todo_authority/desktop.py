#!/usr/bin/env python3
"""Official --todo authority: physical CRUD, unavailable drafts, reconnect and cold restore.

Adapted from W8 F050. This driver never issues a Todo mutation or writes a
client preference, business database, task projection, or session event.
"""
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess as sp
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ENDPOINT = '/api/gxde-todo/v1/users'
TARGET = 'W8 owner survivor'
EDITED_TARGET = 'W8 owner edited survivor'
GUARD = 'W8 owner pending survivor'
SPARE = 'W8 owner deliberately deleted'
QUICK_BEFORE = 'W8 quick draft before outage'
QUICK_OFFLINE = 'W8 quick draft typed while offline'
EDITOR_BEFORE = 'W8 editor draft before outage'
EDITOR_OFFLINE = 'W8 editor draft typed while offline'
TEXTS = (TARGET, EDITED_TARGET, GUARD, SPARE, QUICK_BEFORE, QUICK_OFFLINE, EDITOR_BEFORE, EDITOR_OFFLINE)


def client_storage(profile, row_ids=(), scan=False, texts=()):
    """Read-only witness: preferences may persist, shared rows may not persist locally."""
    profile = Path(profile)
    require(profile.parent == Path(os.environ['F050_STATE']) / 'clients' and profile.name in ('A', 'B'),
            'Inspect only the assigned private client profile')
    locator = profile / 'config/GXDE/gxde-aios-desktop/desktop-data-root.json'
    require(not locator.exists() and not locator.is_symlink(), 'Default --todo must not require a redirected local data root')
    manifest = profile / 'data/GXDE/gxde-aios-desktop/desk/desk.json'
    try:
        data = manifest.read_bytes()
    except FileNotFoundError:
        data = None
    if data is not None:
        local = json.loads(data)
        require(local.get('version') == 1 and local.get('todos', []) == [], 'Shared todo UI wrote rows into the legacy local DeskStore')
    copies = [str(path.relative_to(profile)) for path in profile.rglob('state.json')
              if path.parts[-3:] == ('gxde', 'todo', 'state.json')]
    require(not copies, 'A client created a second native todo database')
    result = dict(profile=str(profile), readOnly=True, nativeDatabaseCopies=copies,
                  legacyManifest=dict(path=str(manifest), exists=data is not None, todoCount=0,
                                      sha256=hashlib.sha256(data).hexdigest() if data is not None else None))
    if scan:
        # Run only after the real Qt process exits, so caches cannot be mid-write.
        needles = {value.encode('utf-8') for value in (*TEXTS, *texts, *row_ids)}
        inspected, total_bytes = 0, 0
        for path in profile.rglob('*'):
            if not path.is_file():
                continue
            require(path.resolve(strict=True).is_relative_to(profile), 'Client file escapes its private profile')
            with path.open('rb') as stream:
                size = os.fstat(stream.fileno()).st_size
                inspected += 1
                total_bytes += size
                if not size:
                    continue
                with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as content:
                    require(not any(content.find(needle) >= 0 for needle in needles),
                            'Client persisted fixture todo content or stable ID outside the native writer: ' + str(path.relative_to(profile)))
        result['payloadScan'] = dict(files=inspected, bytes=total_bytes, searchedValues=len(needles), matches=0)
    return result


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def stamp():
    return dict(utc=datetime.now(timezone.utc).isoformat(), monotonicNs=time.monotonic_ns())


def safe_error(error):
    return re.sub(r'https?://\S+|dsh-auth-\S+|[?&](?:token|secret|password)=\S+',
                  '[capability omitted]', str(error), flags=re.I)


def encoded(value):
    text = json.dumps(value, ensure_ascii=False)
    require(not re.search(r'dsh-auth-|[?&](?:token|secret|password)=|Bearer\s', text, re.I),
            'Refusing to persist an authentication capability')
    return text


def record(path, value):
    Path(path).write_text(encoded(value) + '\n', encoding='utf-8')


def journal(path, value):
    with Path(path).open('a', encoding='utf-8') as stream:
        stream.write(encoded(value) + '\n')


def projection(snapshot):
    return [{key: row[key] for key in ('id', 'text', 'done', 'revision')} for row in snapshot['items']]


def ids(snapshot):
    return [row['id'] for row in snapshot['items']]


def by_id(snapshot):
    return {row['id']: row for row in snapshot['items']}


def validate_snapshot(snapshot):
    owner = snapshot.get('owner', {})
    require(set(owner) == {'namespace', 'hostId', 'workspaceId', 'sessionId'} and
            owner['namespace'] == 'user' and isinstance(owner['hostId'], str) and owner['hostId'] and
            owner['workspaceId'] is None and owner['sessionId'] is None, 'Non-canonical native user owner')
    require(isinstance(snapshot.get('items'), list), 'Missing native item list')
    seen = set()
    for row in snapshot['items']:
        require(isinstance(row.get('id'), str) and row['id'] and row['id'] not in seen, 'Missing or duplicate stable ID')
        seen.add(row['id'])
        require(isinstance(row.get('text'), str) and row['text'] and type(row.get('done')) is bool and
                type(row.get('revision')) is int and row['revision'] > 0, 'Invalid canonical todo row')
        require(all(key in row and row[key] == value for key, value in owner.items()), 'Row escaped its canonical user owner')
        require(all(key in row and row[key] is not None for key in ('createdAt', 'updatedAt')),
                'Missing canonical creation/update timestamps')
    return snapshot


def environment():
    lane = Path(os.environ['M9_LANE'])
    source, build = (Path(os.environ[key]) for key in ('F050_SOURCE_ROOT', 'F050_BUILD_ROOT'))
    app, plugin = (Path(os.environ[key]) for key in ('F050_DESKTOP', 'F050_PLUGIN'))
    home, state, proof = (Path(os.environ[key]) for key in ('M9_TEST_HOME', 'F050_STATE', 'F050_RUN'))
    require(source == HERE.parents[2], 'Driver must come from F050_SOURCE_ROOT')
    require(app == build / 'desktop/gxde-aios-desktop' and plugin == build / 'plugins/packages/todo/dist/index.js',
            'Use only the designated private desktop and plugin build')
    for path in (lane, source, build, app, plugin, home, state, proof, Path(os.environ['DSH_HOME'])):
        require(path.is_absolute() and path.resolve(strict=True) == path, 'Non-canonical private path: ' + str(path))
    require(home == lane / 'profile/home' and Path(os.environ['HOME']) == home and
            Path(os.environ['DSH_HOME']) == lane / 'profile/dsh' and state == lane / 'profile/f050',
            'The launcher must supply the isolated F050 profile')
    require(proof.is_relative_to(lane / 'evidence') and proof != lane / 'evidence', 'Unique F050_RUN evidence directory required')
    for kind in ('net', 'mnt', 'pid'):
        outer = os.environ['F050_OUTER_' + kind.upper()]
        require(re.fullmatch(kind + r':\[\d+\]', outer) and os.readlink('/proc/self/ns/' + kind) != outer,
                'Missing private ' + kind + ' namespace')
    require({name for _, name in socket.if_nameindex()} == {'lo'}, 'Only private loopback may be available')
    for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS', 'GXDE_DSH_LAUNCH_URL'):
        require(not os.environ.get(key), 'Refusing an inherited user session: ' + key)
    with app.open('rb') as stream:
        require(stream.read(4) == b'\x7fELF', 'F050_DESKTOP must be the actual shipping ELF')
    require(not (state / 'clients').exists(), 'Client profiles must be virgin; this driver owns both generations')
    require(not (proof / 'Todo-authority.json').exists(), 'Do not overwrite a previous proof')
    return lane, app, plugin, state, proof


def private_env(lane, state, role, generation):
    keys = ('F050_SOURCE_ROOT', 'F050_BUILD_ROOT', 'F050_DESKTOP', 'F050_PLUGIN', 'F050_MODULES', 'F050_STATE',
            'F050_RUN', 'F050_OUTER_NET', 'F050_OUTER_MNT', 'F050_OUTER_PID', 'M9_LANE', 'M9_TEST_HOME', 'HOME', 'DSH_HOME')
    env = {key: os.environ[key] for key in keys}
    temporary = lane / 'tmp/f050'
    temporary.mkdir(parents=True, exist_ok=True, mode=0o700)
    env.update(PATH='/usr/local/bin:/usr/bin:/bin', LANG='C.UTF-8', LC_ALL='C.UTF-8', USERPROFILE=env['HOME'],
               TMPDIR=str(temporary), QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_ACCESSIBILITY='1',
               QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1', QT_SCALE_FACTOR='1', QT_QUICK_CONTROLS_STYLE='Fusion', GTK_USE_PORTAL='0',
               NO_PROXY='127.0.0.1,localhost', DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true',
               PYTHONDONTWRITEBYTECODE='1', F050_ROLE=role, F050_GENERATION=str(generation),
               DSH_AGENTS_HOME=str(lane / 'profile/agents'))
    private = state / ('clients' if role in ('A', 'B') else 'processes') / role
    if role in ('A', 'B'):
        home = private / 'home'
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        require(home.resolve(strict=True) == home, 'Client HOME must stay inside its own profile')
        env['HOME'] = env['USERPROFILE'] = env['M9_TEST_HOME'] = str(home)
    for key, name in (('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'), ('XDG_STATE_HOME', 'state'),
                      ('XDG_CACHE_HOME', 'cache'), ('XDG_RUNTIME_DIR', 'runtime')):
        path = private / name
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        require(path.resolve(strict=True) == path, 'Private profile contains a symlink')
        env[key] = str(path)
    env['XDG_CONFIG_DIRS'], env['XDG_DATA_DIRS'] = env['XDG_CONFIG_HOME'], env['XDG_DATA_HOME']
    Path(env['DSH_AGENTS_HOME']).mkdir(parents=True, exist_ok=True, mode=0o700)
    return env


class Process:
    def __init__(self, name, argv, env):
        self.name, self.buffer, self.ready, self.stopped = name, b'', False, False
        # Native diagnostics can contain the login capability: never persist raw stderr.
        self.child = sp.Popen([str(arg) for arg in argv], stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL,
                              cwd=env['HOME'], env=env, start_new_session=True)
        self.info = dict(wrapperPid=self.child.pid, argv=[str(arg) for arg in argv], started=stamp())

    def send(self, value):
        self.child.stdin.write((json.dumps(value, ensure_ascii=False) + '\n').encode())
        self.child.stdin.flush()

    def read(self, seconds=50):
        deadline = time.monotonic() + seconds
        while b'\n' not in self.buffer:
            remaining = deadline - time.monotonic()
            require(remaining > 0 and select.select([self.child.stdout], [], [], remaining)[0], self.name + ' reply timed out')
            chunk = os.read(self.child.stdout.fileno(), 65536)
            require(chunk, self.name + ' closed its reply pipe (exit=' + str(self.child.poll()) + ')')
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b'\n', 1)
        value = json.loads(line)
        if value.get('ready') is False:
            self.info['startupError'] = safe_error(value.get('error', 'Startup refused'))
            # The actor reports failure before its finally records Qt/Openbox exits.
            # Give that bounded cleanup a chance to finish before killing its group.
            try:
                self.info['startupExit'] = self.child.wait(timeout=15)
            except sp.TimeoutExpired:
                self.info['startupExitTimedOut'] = True
        require('error' not in value, self.name + ': ' + safe_error(value.get('error')))
        return value

    def ask(self, op, **values):
        self.send(dict(op=op, **values))
        return self.read()

    def cleanup(self):
        forced = False
        if self.child.poll() is None:
            forced = True
            os.killpg(self.child.pid, signal.SIGTERM)
            try:
                self.child.wait(timeout=3)
            except sp.TimeoutExpired:
                os.killpg(self.child.pid, signal.SIGKILL)
                self.child.wait(timeout=3)
        self.info.update(wrapperExit=self.child.returncode, forcedCleanup=forced, ended=stamp())
        self.child.stdin.close()
        self.child.stdout.close()


class Proof:
    def __init__(self, proof):
        self.proof, self.generation, self.host = proof, 0, None
        self.report = dict(feature='Todo-session-authority', started=stamp(), passed=False, steps=[], assertions=[], processes={},
                           launch='untouched --todo; no mode selection or client preference edits',
                           input='xdotool XTEST mouse/key only', observation='registration-free AT-SPI per-property Get')

    def check(self, condition, assertion):
        entry = dict(assertion=assertion, passed=bool(condition), **stamp())
        self.report['assertions'].append(entry)
        journal(self.proof / 'events.jsonl', entry)
        require(condition, assertion)

    def event(self, phase, **values):
        entry = dict(phase=phase, generation=self.generation, **stamp(), **values)
        self.report['steps'].append(entry)
        journal(self.proof / 'events.jsonl', entry)
        record(self.proof / 'Todo-authority.json', self.report)

    def observe(self, phase):
        response = self.host.ask('observe', phase=phase)
        journal(self.proof / 'observations.jsonl', dict(phase=phase, generation=self.generation, **stamp(), **response))
        validate_snapshot(response['snapshot'])
        require(response['observer'] == dict(method='GET', path=ENDPOINT, http=200, authenticated=True),
                'Observer must use the exact authenticated native GET route')
        require(response['disk']['items'] == response['snapshot']['items'], 'Native GET and durable canonical rows differ')
        digest = response['disk']['sha256']
        require(digest is None or re.fullmatch(r'[0-9a-f]{64}', digest), 'Invalid actual state-file digest')
        require(not response['snapshot']['items'] or digest is not None, 'Nonempty durable state has no file digest')
        require(isinstance(response['writes'], list), 'Missing native POST ledger')
        require(response['postCount'] == len(response['writes']) and response['pendingPosts'] == 0,
                'Native observation did not drain the exact POST ledger')
        return response

    def ui(self, actor, op, **values):
        start = stamp()
        result = actor.ask(op, **values)
        require('value' in result, 'Missing physical actor result')
        self.event(actor.name + '-' + op, actorPid=actor.info['client']['pid'], barrierStart=start,
                   command=dict(op=op, **values), observation=result['value'], actions=result.get('actions', []))
        return result['value']

    def views(self, actors, snapshot, phase):
        return {actor.name: self.ui(actor, 'view', snapshot=snapshot, artifact=phase) for actor in actors}

    def mutation(self, previous, request, phase, code=None):
        cursor, deadline = len(previous['writes']), time.monotonic() + 10
        while True:
            state = self.observe(phase)
            if len(state['writes']) > cursor:
                self.check(len(state['writes']) == cursor + 1, phase + ': exactly one physical action/native POST')
                write = state['writes'][-1]
                self.check(write['sequence'] == cursor + 1 and write['method'] == 'POST' and write['path'] == ENDPOINT and
                           write['http'] == 200 and write['authenticated'] is True, phase + ': authenticated native HTTP 200')
                self.check(write['request'] == request, phase + ': exact captured owner/id/revision/patch wire body')
                response = write['response']
                self.check(response['ok'] is (code is None) and (response.get('code') == code), phase + ': business receipt')
                self.check(response['snapshot'] == state['snapshot'], phase + ': receipt equals independent authority GET and disk')
                self.check((state['disk']['sha256'] != previous['disk']['sha256']) is (code is None),
                           phase + ': durable digest changes only for the accepted mutation')
                self.event(phase, write=write, authority=state)
                return state
            require(time.monotonic() < deadline, phase + ': no native POST from the physical action')
            time.sleep(.08)

    def quiet(self, expected, phase, seconds=2.2):
        deadline, samples = time.monotonic() + seconds, 0
        while True:
            state = self.observe(phase)
            require(state['snapshot'] == expected['snapshot'] and state['disk'] == expected['disk'], phase + ': state changed while passive')
            require(state['writes'] == expected['writes'], phase + ': unnoticed retry/reapply/import POST')
            require(state['sessions'] == expected['sessions'], phase + ': native chat history changed')
            samples += 1
            if time.monotonic() >= deadline:
                break
            time.sleep(.2)
        self.check(True, phase + ': no mutation or replay across passive observations')
        self.event(phase, seconds=seconds, samples=samples, postCount=len(state['writes']), authority=state)
        return state

    def live(self, actors, state):
        a, b = actors
        owner = state['snapshot']['owner']
        self.check(not state['snapshot']['items'] and not state['writes'], 'Virgin owner and no fixture Todo writes')
        self.report['todoIds'] = []

        self.ui(a, 'add', text=TARGET, keyboard=True)
        state = self.mutation(state, dict(op='add', owner=owner, text=TARGET), 'A-keyboard-create')
        self.check(len(state['snapshot']['items']) == 1, 'One canonical row returned after Return')
        target = state['snapshot']['items'][0]
        target_id = target['id']
        self.report['todoIds'].append(target_id)
        self.views(actors, state['snapshot'], 'created')

        captured = self.ui(b, 'edit-open', id=target_id)
        self.check(captured['captured'] == dict(ownerId=owner['hostId'], **projection(state['snapshot'])[0]),
                   'B menu captures the authoritative ID and revision')
        self.ui(b, 'edit-text', text=EDITED_TARGET, artifact='edit-draft')
        self.quiet(state, 'editor-typing-is-not-a-write', seconds=.4)
        self.ui(b, 'edit-save', keyboard=True)
        state = self.mutation(state, dict(op='update', owner=owner, id=target_id,
            expectedRevision=target['revision'], patch=dict(text=EDITED_TARGET)), 'B-control-return-edit')
        edited = by_id(state['snapshot'])[target_id]
        self.check(edited['text'] == EDITED_TARGET and edited['done'] is False and
                   edited['revision'] == target['revision'] + 1, 'Edit preserves ID and advances its confirmed revision')
        self.views(actors, state['snapshot'], 'edited')

        self.ui(a, 'toggle', id=target_id, keyboard=True)
        state = self.mutation(state, dict(op='update', owner=owner, id=target_id,
            expectedRevision=edited['revision'], patch=dict(done=True)), 'A-space-complete')
        checked = by_id(state['snapshot'])[target_id]
        self.check(checked['done'] is True and checked['text'] == EDITED_TARGET and
                   checked['revision'] == edited['revision'] + 1, 'Checkbox reflects the host-confirmed revision, not an optimistic tick')
        self.views(actors, state['snapshot'], 'completed')

        self.ui(b, 'add', text=SPARE)
        before_spare = state
        state = self.mutation(state, dict(op='add', owner=owner, text=SPARE), 'B-pointer-create-spare')
        added = set(ids(state['snapshot'])) - set(ids(before_spare['snapshot']))
        self.check(len(added) == 1, 'Spare gets its own native stable ID')
        spare_id = added.pop()
        self.report['todoIds'].append(spare_id)
        spare = by_id(state['snapshot'])[spare_id]
        self.views(actors, state['snapshot'], 'before-delete')
        captured = self.ui(a, 'delete-open', id=spare_id, artifact='delete-confirmation')
        self.check(captured['captured']['id'] == spare_id and captured['captured']['revision'] == spare['revision'],
                   'Delete confirmation retains the selected ID and revision')
        self.quiet(state, 'delete-awaits-physical-confirmation', seconds=.4)
        self.ui(a, 'delete-confirm', id=spare_id, keyboard=True)
        state = self.mutation(state, dict(op='remove', owner=owner, id=spare_id,
            expectedRevision=spare['revision']), 'A-return-delete')
        self.check(ids(state['snapshot']) == [target_id] and by_id(state['snapshot'])[target_id] == checked,
                   'Delete removes only its captured ID; survivor is unchanged')
        self.views(actors, state['snapshot'], 'deleted')

        self.ui(b, 'add', text=GUARD, keyboard=True)
        state = self.mutation(state, dict(op='add', owner=owner, text=GUARD), 'B-keyboard-create-guard')
        guard_ids = set(ids(state['snapshot'])) - {target_id}
        self.check(len(guard_ids) == 1 and spare_id not in ids(state['snapshot']), 'Deleted ID does not resurrect')
        guard_id = guard_ids.pop()
        self.report['todoIds'].append(guard_id)
        guard = by_id(state['snapshot'])[guard_id]
        self.check(guard['text'] == GUARD and guard['done'] is False and by_id(state['snapshot'])[target_id] == checked,
                   'Two distinct surviving rows retain exact pending/completed state')
        self.report['identities'] = dict(owner=owner, completed=target_id, pending=guard_id, deleted=spare_id)
        self.views(actors, state['snapshot'], 'survivors')
        self.check(len(state['writes']) == 6 and all(row['response']['ok'] for row in state['writes']),
                   'Exactly six authenticated desktop mutations; no seeding, retry or replay')
        self.check(state['sessions'] == self.report['nativeSessions'],
                   'Both actual named native chats are unchanged; owner todos are not agent tasks')
        return self.quiet(state, 'settled-survivors', seconds=.6)

    def disk_unchanged(self, expected, phase):
        path = Path(os.environ['DSH_HOME']) / 'gxde/todo/state.json'
        self.check(str(path) == expected['disk']['path'], phase + ': original private host database')
        data = path.read_bytes()
        state = json.loads(data)
        self.check(hashlib.sha256(data).hexdigest() == expected['disk']['sha256'] and
                   state['users'] == expected['snapshot']['items'], phase + ': no Qt-side business write while host is absent')
        for key in ('agents', 'links', 'imports'):
            self.check(state[key] == [], phase + ': no task mirror, link or import fallback: ' + key)
        self.event(phase, path=str(path), sha256=hashlib.sha256(data).hexdigest(), hostAbsent=True)

    def offline_rows(self, value, expected):
        known = by_id(expected['snapshot'])
        for row in value['rows']:
            self.check(row['id'] in known and all(row[key] == known[row['id']][key] for key in ('id', 'text', 'done', 'revision')),
                       'Unavailable view contains only previously confirmed rows, never draft/optimistic state')

    def stop_clients(self, actors, expected):
        for actor in actors:
            result = self.ui(actor, 'quit')
            actor.info['shutdown'] = result
            actor.info['actorExit'] = actor.child.wait(timeout=12)
            actor.stopped = True
            self.check(result['qtExit'] == 0 and result['normal'] is True and actor.info['actorExit'] == 0,
                       actor.name + ': actual Qt and actor exit zero by physical Alt+F4')
            storage = client_storage(Path(actor.info['client']['xdg']).parent, row_ids=self.report['todoIds'], scan=True)
            self.event(actor.name + '-no-local-business-or-draft-storage', storage=storage)
        return self.quiet(expected, 'clients-closed-without-replay', seconds=.4)

    def stop_host(self, expected):
        closed = self.observe('before-host-stop')
        self.check(closed['snapshot'] == expected['snapshot'] and closed['disk'] == expected['disk'] and
                   closed['writes'] == expected['writes'], 'Host shutdown starts with the last exact confirmed state')
        response = self.host.ask('quit')
        self.check(response.get('bye') is True, 'Real native host acknowledges graceful shutdown')
        self.host.info['hostExit'] = self.host.child.wait(timeout=20)
        self.host.stopped = True
        self.check(self.host.info['hostExit'] == 0, 'Real native host process drains and exits zero')


def run():
    os.umask(0o077)
    lane, app, plugin, state, directory = environment()
    proof, owned = Proof(directory), []
    node = Path(os.environ['F050_MODULES']) / 'node/bin/node'
    require(node.is_file(), 'Missing supplied Node runtime')
    proof.report['environment'] = dict(locale='C.UTF-8', source=os.environ['F050_SOURCE_ROOT'], build=os.environ['F050_BUILD_ROOT'],
        namespaces={kind: os.readlink('/proc/self/ns/' + kind) for kind in ('net', 'mnt', 'pid')})
    proof.report['binaries'] = {}
    for kind, path in (('desktop', app), ('plugin', plugin)):
        with path.open('rb') as stream:
            proof.report['binaries'][kind] = dict(path=str(path), sha256=hashlib.file_digest(stream, 'sha256').hexdigest())

    def start_host(generation, expected=None):
        proof.generation = generation
        host = Process('host-g' + str(generation), [node, HERE / 'host.mjs', generation], private_env(lane, state, 'host', generation))
        proof.host = host
        owned.append(host)
        proof.report['processes'][host.name] = host.info
        ready = host.read(seconds=90)
        require(ready.get('ready') is True, 'Native host did not become ready')
        host.ready = True
        launch = urlsplit(ready['url'])
        origin = ready['origin']
        require(launch.scheme == 'http' and launch.hostname == '127.0.0.1' and launch.port and not launch.username and
                origin == 'http://127.0.0.1:' + str(launch.port), 'One owned loopback origin is required')
        require(ready['pid'] == host.child.pid, 'Wrong actual host process')
        host.info.update(pid=ready['pid'], origin=origin, owner=ready['owner'], plugin=ready['plugin'], registration=ready['registration'])
        proof.check(ready['plugin'] == proof.report['binaries']['plugin'], 'Native host loaded the designated compiled public plugin')
        initial = proof.observe('generation-start')
        proof.check(initial['snapshot']['owner'] == ready['owner'] and not initial['writes'], 'Generation starts read-only at the same canonical owner')
        if expected is None:
            proof.report['nativeSessions'] = initial['sessions']
        else:
            proof.check(origin == expected['origin'] and ready['pid'] not in [p.info.get('pid') for p in owned if p is not host],
                        'Restart is a genuinely new host process at the original origin')
            proof.check(initial['snapshot'] == expected['snapshot'] and initial['disk'] == expected['disk'] and
                        initial['sessions'] == expected['sessions'], 'Same host state restores exact IDs, text, done, revisions and native chats')
        return ready, initial

    def start_clients(generation, ready, initial):
        actors = []
        for who in ('A', 'B'):
            actor = Process(who + '-g' + str(generation), ['xvfb-run', '-a', '-s', '-screen 0 1600x1000x24 -nolisten tcp',
                'dbus-run-session', '--', sys.executable, '-B', HERE / 'actor.py', app], private_env(lane, state, who, generation))
            actors.append(actor)
            owned.append(actor)
            proof.report['processes'][actor.name] = actor.info
            # Login capability is sent only through anonymous pipes; never argv or evidence.
            actor.send(dict(url=ready['url'], snapshot=initial['snapshot']))
            client = actor.read()
            require(client.get('ready') is True, actor.name + ' did not become ready')
            actor.ready, actor.info['client'] = True, client
            proof.check(client['argv'] == [str(app), '--todo'] and client['defaultShared'] is True and
                        not client['actions'] and client['initialView']['ownerId'] == ready['owner']['hostId'],
                        actor.name + ': untouched formal --todo opens the authenticated owner without setup navigation')
            proof.event(actor.name + '-first-read', client=client)
            observed = proof.observe(actor.name + '-after-first-read')
            proof.check(not observed['writes'] and observed['snapshot'] == initial['snapshot'] and observed['disk'] == initial['disk'],
                        actor.name + ': opening the window is not a Todo write')
            if generation == 3:
                original = proof.report['processes'][who + '-g1']['client']
                proof.check(client['pid'] != original['pid'] and client['xdg'] == original['xdg'] and client['home'] == original['home'],
                            actor.name + ': cold Qt process keeps its original independent client profile')
        ca, cb = [actor.info['client'] for actor in actors]
        for key in ('pid', 'display', 'xvfbPid', 'home', 'xdg', 'dbusSha256'):
            proof.check(ca[key] != cb[key], 'Independent physical seats have distinct ' + key)
        return actors

    exit_code = 0
    try:
        ready, initial = start_host(1)
        actors = start_clients(1, ready, initial)
        a, b = actors
        survivors = proof.live(actors, initial)
        target = proof.report['identities']['completed']
        proof.ui(a, 'draft-add', text=QUICK_BEFORE, artifact='quick-draft-before-outage', keyboard=True)
        proof.ui(b, 'edit-open', id=target)
        proof.ui(b, 'edit-text', text=EDITOR_BEFORE, artifact='editor-draft-before-outage')
        proof.quiet(survivors, 'held-drafts-not-committed', seconds=.4)
        proof.stop_host(survivors)
        proof.disk_unchanged(survivors, 'authority-absent-before-attempts')
        for actor, text, editor in ((a, QUICK_BEFORE, False), (b, EDITOR_BEFORE, True)):
            value = proof.ui(actor, 'draft-state', text=text, editor=editor, unavailable=True, attempt=True,
                             artifact='held-draft-offline')
            proof.check(value['draftText'] == text and not value['submitEnabled'], 'Existing draft stays visible with unavailable writer')
            proof.offline_rows(value, survivors)
        proof.ui(a, 'draft-add', text=QUICK_OFFLINE, artifact='new-quick-text-while-offline', keyboard=True)
        proof.ui(b, 'edit-text', text=EDITOR_OFFLINE, artifact='new-editor-text-while-offline')
        for actor, text, editor in ((a, QUICK_OFFLINE, False), (b, EDITOR_OFFLINE, True)):
            value = proof.ui(actor, 'draft-state', text=text, editor=editor, unavailable=True, attempt=True,
                             artifact='new-draft-offline-refused')
            proof.check(value['draftText'] == text and not value['submitEnabled'], 'Newly typed offline draft remains editable and uncommitted')
            proof.offline_rows(value, survivors)
        proof.disk_unchanged(survivors, 'authority-absent-after-attempts')

        _, reconnected = start_host(2, survivors)
        # Failed GET pauses polling. Cached rows are not a recovered authority:
        # each original window must physically request a fresh native snapshot.
        refreshed = proof.ui(a, 'refresh', snapshot=reconnected['snapshot'], artifact='explicit-refresh-with-quick-draft')
        value = proof.ui(a, 'draft-state', text=QUICK_OFFLINE, artifact='quick-draft-after-explicit-refresh')
        proof.check(refreshed['completionControlEnabled'] and value['draftText'] == QUICK_OFFLINE and value['submitEnabled'],
                    'A explicit Refresh recovers confirmed controls while retaining its unsaved quick-add draft')
        held = proof.ui(b, 'draft-state', text=EDITOR_OFFLINE, editor=True, unavailable=True,
                        artifact='modal-draft-held-before-explicit-refresh')
        proof.check(held['draftText'] == EDITOR_OFFLINE and not held['submitEnabled'],
                    'B retains the modal draft without treating cached rows as recovery')
        proof.ui(b, 'edit-cancel', keyboard=True)
        refreshed = proof.ui(b, 'refresh', snapshot=reconnected['snapshot'], artifact='explicit-refresh-after-editor-cancel')
        proof.check(refreshed['completionControlEnabled'] and refreshed['editor'] is None,
                    'B deliberately abandons its draft, then explicit Refresh recovers the untouched host rows')
        proof.views(actors, reconnected['snapshot'], 'both-explicitly-refreshed')
        reconnected = proof.quiet(reconnected, 'explicit-reconnect-no-local-queue-or-replay', seconds=3.2)
        proof.ui(a, 'draft-clear', artifact='quick-draft-explicitly-abandoned')
        proof.stop_clients(actors, reconnected)
        proof.stop_host(reconnected)

        ready, cold = start_host(3, reconnected)
        cold_actors = start_clients(3, ready, cold)
        proof.views(cold_actors, survivors['snapshot'], 'cold-exact-survivors')
        proof.check(cold['snapshot'] == survivors['snapshot'] and proof.report['identities']['deleted'] not in ids(cold['snapshot']),
                    'Cold clients and cold host preserve every surviving ID/text/done/revision and deleted absence exactly')
        cold = proof.quiet(cold, 'cold-no-write-or-import', seconds=2.2)
        proof.stop_clients(cold_actors, cold)
        proof.stop_host(cold)
        proof.report['nativeWriteCounts'] = dict(generation1=6, offlineReconnect=0, coldRelaunch=0)
        proof.report['scope'] = 'Todo window/service witness; named native chats are read-only controls. Selection/history/late replies use the separate official DSH harness.'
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
    print('Todo-authority=' + str(exit_code) + ' evidence=' + str(directory), flush=True)
    return exit_code


if __name__ == '__main__':
    try:
        require(len(sys.argv) == 1, 'Run desktop.py without arguments')
        result = run()
    except Exception as error:
        result = 2
        directory = Path(os.environ['F050_RUN'])
        if directory.is_dir() and not (directory / 'Todo-authority.json').exists():
            record(directory / 'Todo-authority.json', dict(feature='Todo-session-authority', passed=False, exitCode=result,
                error=safe_error(error), finished=stamp()))
            (directory / 'Todo-authority.exitcode').write_text(str(result) + '\n')
        print('Todo-authority infrastructure refusal: ' + safe_error(error), file=sys.stderr, flush=True)
    raise SystemExit(result)
