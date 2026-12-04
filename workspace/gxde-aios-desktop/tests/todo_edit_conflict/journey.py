"""Installed edit-conflict journey; all writes use the real public Todo route."""
from http.client import HTTPException
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import (
    HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request, build_opener,
)
import hashlib
import json
import os
import re
import time


ROUTE = '/api/gxde-todo/v1/users'
PRIMARY = 'primary-qt'
PEER = 'peer-http'
ROW_FIELDS = ('id', 'revision', 'text', 'done')
EDIT_NAME = '编辑待办内容'
REMOVED_LABEL = '原事项已移除。请复制要保留的草稿，然后取消编辑。'
QUIET_SECONDS = 0.15
POLL_INTERVAL_MS = 1500
# Less than even a 5%-early coarse Qt timer; server completion precedes Qt rearming it.
REFRESH_PROOF_WINDOW_MS = 1000


class JourneyFailure(RuntimeError):
    """An assertion whose message contains no authentication material."""


def require(condition, message):
    if not condition:
        raise JourneyFailure(message)


def projection(snapshot):
    return [{key: row[key] for key in ROW_FIELDS} for row in snapshot['items']]


def row_by_id(snapshot, identity):
    matches = [row for row in snapshot['items'] if row['id'] == identity]
    require(len(matches) == 1, 'Expected exactly one native row with the selected ID')
    return matches[0]


def title_ids(snapshot, text):
    return [row['id'] for row in snapshot['items'] if row['text'] == text]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class _Peer:
    """A separate login and cookie jar, never the host observer's credentials."""

    def __init__(self, authority):
        self.endpoint = authority.endpoint
        self.launch_url = authority.launch_env()['GXDE_DSH_LAUNCH_URL']
        endpoint = urlsplit(self.endpoint)
        launch = urlsplit(self.launch_url)
        require(endpoint.scheme == launch.scheme == 'http'
                and endpoint.hostname == launch.hostname == '127.0.0.1'
                and endpoint.port == launch.port and endpoint.port
                and not endpoint.username and not endpoint.password
                and not launch.username and not launch.password
                and endpoint.path == ROUTE and not endpoint.query and not endpoint.fragment,
                'The independent client must use the native private-loopback route')
        self.origin = 'http://127.0.0.1:' + str(endpoint.port)
        self.jar = CookieJar()
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.jar), _NoRedirect())
        self.owner = None
        self.secrets = {self.launch_url}
        self.secrets.update(value for key, value in parse_qsl(launch.query)
                            if value and re.search(r'token|auth|key|capability', key, re.I))

    def _request(self, method, url, body=None, *, decode=True):
        payload = None if body is None else json.dumps(
            body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        headers = {'Accept': 'application/json'}
        if payload is not None:
            headers['Content-Type'] = 'application/json'
        request = Request(url, data=payload, headers=headers, method=method)
        try:
            try:
                response = self.opener.open(request, timeout=3)
            except HTTPError as error:
                response = error  # Native refusal/redirect, not a replacement response.
            with response:
                status = response.code
                data = response.read()
        except (OSError, HTTPException) as error:
            raise JourneyFailure('Independent HTTP request failed: ' + type(error).__name__) from None
        # Neither login response bytes, headers, cookies nor capability URLs leave this object.
        if decode:
            require(status == 200, 'Authenticated peer HTTP route did not return 200')
            try:
                value = json.loads(data)
            except (ValueError, UnicodeError):
                raise JourneyFailure('Native HTTP response was not JSON') from None
            require(isinstance(value, dict), 'Native HTTP response was not an object')
        else:
            value = None
        receipt = dict(method=method, path=ROUTE if url == self.endpoint else None,
                       http=status, response=value)
        if payload is not None:
            receipt.update(request=body, requestBodyUtf8=payload.decode('utf-8'),
                           requestSha256=hashlib.sha256(payload).hexdigest())
        return receipt

    def anonymous_get(self):
        require(not list(self.jar), 'The independent cookie jar was not initially empty')
        return self._request('GET', self.endpoint, decode=False)

    def login(self):
        require(not list(self.jar), 'Peer login must start with an empty cookie jar')
        receipt = self._request('GET', self.launch_url, decode=False)
        cookies = [cookie for cookie in self.jar if cookie.name.startswith('dsh-auth-')]
        self.secrets.update(cookie.value for cookie in self.jar if cookie.value)
        self.secrets.update(cookie.name + '=' + cookie.value for cookie in self.jar)
        require(receipt['http'] in (302, 303) and cookies,
                'Independent native login did not issue its own authentication cookie')
        return dict(kind='independent-login', method='GET', http=receipt['http'],
                    freshCookieJar=True, authenticationCookieCount=len(cookies),
                    redirectsFollowed=False, proxiesEnabled=False,
                    credentialsPersisted=False)

    def select_owner(self):
        receipt = self._request('GET', self.endpoint)
        require(receipt['response'].get('ok') is True,
                'Independent authenticated GET did not select an owner')
        self.owner = receipt['response']['snapshot']['owner']
        return receipt

    def add(self, text):
        require(self.owner is not None, 'Select the native owner by GET before writing')
        return dict(op='add', owner=self.owner, text=text)

    def update(self, row, text):
        require(self.owner is not None, 'Select the native owner by GET before writing')
        return dict(op='update', owner=self.owner, id=row['id'],
                    expectedRevision=row['revision'], patch={'text': text})

    def remove(self, row):
        require(self.owner is not None, 'Select the native owner by GET before writing')
        return dict(op='remove', owner=self.owner, id=row['id'], expectedRevision=row['revision'])

    def post(self, body):
        return self._request('POST', self.endpoint, body)

    def safe_json(self, value):
        text = json.dumps(value, ensure_ascii=False, indent=2) + '\n'
        require(not any(secret in text for secret in self.secrets)
                and not re.search(r'dsh-auth-|[?&]token=|Bearer\s+\S+', text, re.I),
                'Refusing to persist authentication material in journey evidence')
        return text


class _Witness:
    def __init__(self, ui, authority, peer, result):
        self.ui, self.authority, self.peer, self.result = ui, authority, peer, result
        self.current = None
        self.baseline = None
        self.phase_name = 'initial'
        initial = self.barrier('initial')
        require(initial['postCount'] == 0 and initial['snapshot']['items'] == []
                and initial['disk']['items'] == [], 'The journey must start without seeded Todos')
        initial_clients = [item for item in initial['gets'] if item['source'] == 'client']
        require(initial_clients and all(item['http'] == 200 and not item['aborted'] for item in initial_clients),
                'The runner must finish the primary Qt authenticated GET before the peer starts')
        view = self.view()
        require(view['rows'] == [] and not view['editor']['open'],
                'The actual primary Todo surface must start empty with no editor')
        result['initial'] = dict(barrier=0, ui=view,
                                primaryClientGetSequences=[item['sequence'] for item in initial_clients],
                                attribution='runner launch before peer login, not transport-to-PID attribution')
        namespaces = {}
        for kind in ('net', 'mnt', 'pid'):
            own = os.readlink('/proc/self/ns/' + kind)
            native = os.readlink('/proc/' + str(initial['pid']) + '/ns/' + kind)
            outer = os.environ.get('F050_OUTER_' + kind.upper())
            require(outer is not None and own == native and own != outer,
                    'The peer and native authority must share the isolated ' + kind + ' namespace')
            namespaces[kind] = dict(journey=own, authority=native, outer=outer)
        result['namespaces'] = dict(kernel=namespaces, todoOwner=initial['snapshot']['owner'],
                                    nativeSessions=initial['sessions'],
                                    durablePath=initial['disk']['path'])

    def barrier(self, suffix):
        name = 'edit-conflict.' + suffix
        observation = self.authority.observations(name)
        self.result['barriers'].append(dict(phase=name, observation=observation))
        self.validate_observation(observation)
        self.current = observation
        if self.baseline is None:
            self.baseline = observation
        return observation

    def validate_observation(self, value):
        require(value['origin'] == self.peer.origin, 'Authority origin changed')
        require(value['observer'] == dict(method='GET', path=ROUTE, http=200, authenticated=True),
                'A barrier did not use the native authenticated read-only observer')
        require(all(value[key] == 0 for key in ('pendingPosts', 'pendingReplies', 'pendingGets',
                                               'intentionalAbortCount', 'unexpectedAbortCount', 'extraResponseWrites'))
                and value['droppedReplySequence'] is None,
                'An unfinished, aborted, held or fabricated response crossed a journey barrier')
        require(value['postCount'] == len(value['writes'])
                and [item['sequence'] for item in value['writes']] == list(range(1, value['postCount'] + 1)),
                'The complete native POST ledger is missing a sequence')
        require([item['sequence'] for item in value['gets']] == list(range(1, len(value['gets']) + 1)),
                'The complete native GET ledger is missing a sequence')
        for source in ('client', 'observer', 'probe'):
            require(value[source + 'GetCount'] == sum(item['source'] == source for item in value['gets']),
                    'Native GET count differs from its unfiltered ledger')
        snapshot, disk = value['snapshot'], value['disk']
        owner = snapshot['owner']
        require(isinstance(owner.get('hostId'), str) and owner['hostId']
                and owner == dict(namespace='user', hostId=owner['hostId'], workspaceId=None, sessionId=None),
                'The native owner is not the canonical user namespace')
        require(isinstance(snapshot['orderRevision'], str) and snapshot['orderRevision'],
                'The native owner omitted its order revision')
        require(disk['items'] == snapshot['items'], 'Native GET and durable disk rows/order differ')
        require(disk['path'] == str(Path(os.environ['DSH_HOME']) / 'gxde/todo/state.json'),
                'The disk witness is not the native private Todo state file')
        require(disk['sha256'] is None or re.fullmatch(r'[0-9a-f]{64}', disk['sha256']),
                'Invalid native durable state digest')
        ids = set()
        for row in snapshot['items']:
            require(isinstance(row['id'], str) and row['id'] and row['id'] not in ids,
                    'Native row IDs must be nonempty and distinct')
            ids.add(row['id'])
            require(all(row[key] == item for key, item in owner.items()), 'A Todo escaped the selected owner')
            require(type(row['revision']) is int and row['revision'] > 0
                    and isinstance(row['text'], str) and type(row['done']) is bool
                    and type(row['createdAt']) is int and type(row['updatedAt']) is int
                    and 0 <= row['createdAt'] <= row['updatedAt'], 'Malformed native row record')
        if ids:
            require(disk['sha256'] is not None, 'Nonempty native rows lack a durable state digest')
        if self.baseline is not None:
            require(owner == self.baseline['snapshot']['owner'] and value['pid'] == self.baseline['pid'],
                    'The journey changed native authority or Todo owner')
            require(value['sessions'] == self.baseline['sessions'],
                    'A user Todo action changed unrelated native session identities/history')

    def view(self):
        editor, rows = self.ui.editor(), self.ui.rows()
        require(all(type(editor[key]) is bool for key in ('open', 'saveEnabled', 'canRebase'))
                and isinstance(editor['draft'], str) and isinstance(editor['text'], list)
                and all(isinstance(text, str) for text in editor['text']),
                'The Qt driver returned an invalid physical editor observation')
        require(isinstance(rows, list) and all(all(key in row for key in ROW_FIELDS) for row in rows),
                'The Qt driver omitted physical row identity/revision fields')
        require(len({row['id'] for row in rows}) == len(rows), 'The physical list contains a duplicate row ID')
        return dict(editor=editor, rows=rows)

    def wait_view(self, predicate, *, quiet=0):
        deadline, stable_since = time.monotonic() + 3, None
        while True:
            view = self.view()
            # Keep the last actual view even if the condition times out.
            self.result['lastUi'] = view
            now = time.monotonic()
            if predicate is None or predicate(view):
                if stable_since is None:
                    stable_since = now
                if now - stable_since >= quiet:
                    return view
            else:
                stable_since = None
            require(now < deadline, 'Physical UI state did not settle in phase ' + self.phase_name)
            time.sleep(0.025)

    @staticmethod
    def unchanged(before, after):
        require(after['snapshot'] == before['snapshot'] and after['disk'] == before['disk'],
                'A read-only, refused or idle interval changed native rows, order or durable bytes')

    def refresh_anchor(self, name):
        """Observe a new Qt receipt while the peer performs no HTTP operations."""
        baseline = self.current
        first_barrier = len(self.result['barriers'])
        deadline = time.monotonic() + 3
        while True:
            time.sleep(0.05)
            observed = self.barrier(name + '.await-poll')
            require(observed['writes'] == baseline['writes'],
                    'An unassigned POST occurred while synchronizing with the Qt poll')
            self.unchanged(baseline, observed)
            clients = [item for item in observed['gets'][len(baseline['gets']):]
                       if item['source'] == 'client']
            require(all(item['http'] == 200 and not item['aborted']
                        and item['actor'] is None and item['attribution'] == 'transport-only'
                        for item in clients), 'Qt poll synchronization saw an invalid client GET')
            if clients:
                latest = max(clients, key=lambda item: item['completedAt'])
                age = time.time_ns() // 1000000 - latest['completedAt']
                if 0 <= age < REFRESH_PROOF_WINDOW_MS // 2:
                    return dict(actor=PRIMARY, getSequence=latest['sequence'],
                                completedAt=latest['completedAt'], observedAgeMs=age,
                                firstBarrier=first_barrier, lastBarrier=len(self.result['barriers']) - 1,
                                basis='only primary Qt may issue a client GET while peer HTTP is idle',
                                nominalPollIntervalMs=POLL_INTERVAL_MS,
                                refreshProofWindowMs=REFRESH_PROOF_WINDOW_MS)
            require(time.monotonic() < deadline,
                    'No fresh completed Qt poll arrived for explicit-refresh attribution')

    def phase(self, name, actor, action, *, body=None, code=None, editor=None,
              match_rows=False, quiet=0, refresh=False, denied=False):
        self.phase_name = name
        previous = self.current
        anchor = self.refresh_anchor(name) if refresh else None
        before = self.barrier(name)
        require(before['writes'] == previous['writes'], 'An unassigned POST occurred between action barriers')
        self.unchanged(previous, before)
        entry = dict(name=name, actor=actor, attribution='exclusive scripted action between read-only barriers',
                     before=len(self.result['barriers']) - 1, expectedPost=body,
                     expectedNativeCode=code, quietSeconds=quiet, status='running')
        self.result['phases'].append(entry)
        if anchor is not None:
            entry['refreshAnchor'] = anchor
        try:
            entry['actionStartedAt'] = time.time_ns() // 1000000
            receipt = action()
            entry['actionFinishedAt'] = time.time_ns() // 1000000
            if actor == PEER:
                entry['clientReceipt'] = receipt
            view = self.wait_view(editor, quiet=quiet)
            entry['uiAfter'] = view
        finally:
            after = self.barrier(name + '.after')
            entry['after'] = len(self.result['barriers']) - 1
        require(after['writes'][:before['postCount']] == before['writes']
                and after['gets'][:len(before['gets'])] == before['gets'],
                'A completed native transport receipt changed after its barrier')
        posts = after['writes'][before['postCount']:]
        require(len(posts) == (1 if body is not None else 0),
                'Unexpected POST count in phase ' + name)
        clients = [item for item in after['gets'][len(before['gets']):] if item['source'] == 'client']
        assigned_gets = set()
        for item in clients:
            require(item['method'] == 'GET' and item['path'] == ROUTE and not item['aborted']
                    and item['actor'] is None and item['attribution'] == 'transport-only',
                    'A client GET has an invalid receipt or invented actor attribution')
        denied_clients = [item for item in clients if item['http'] != 200]
        if denied:
            require(actor == PEER and receipt['http'] in (401, 403, 302, 303)
                    and len(denied_clients) == 1
                    and denied_clients[0]['http'] == receipt['http']
                    and denied_clients[0]['phaseAtRequest'] == 'edit-conflict.' + name,
                    'The empty-cookie-jar denial lacks its matching native status receipt')
            entry['peerDeniedGetSequence'] = denied_clients[0]['sequence']
            assigned_gets.add(denied_clients[0]['sequence'])
        else:
            require(not denied_clients, 'Unexpected native HTTP denial for a client GET')
        if refresh:
            require(actor == PRIMARY, 'Only the physical Qt action may prove explicit refresh')
            matches = [item for item in clients
                       if item['phaseAtRequest'] == 'edit-conflict.' + name
                       and item['startedAt'] >= entry['actionStartedAt']
                       and 0 <= item['startedAt'] - anchor['completedAt'] < REFRESH_PROOF_WINDOW_MS]
            require(matches, 'Explicit refresh lacked an action-phase GET before another Qt poll was due')
            entry['refreshGetSequences'] = [item['sequence'] for item in matches]
            entry['refreshElapsedFromAnchorMs'] = [item['startedAt'] - anchor['completedAt'] for item in matches]
            assigned_gets.update(item['sequence'] for item in matches)
        elif actor == PEER and receipt.get('path') == ROUTE and receipt['method'] == 'GET' and not denied:
            candidates = [item['sequence'] for item in clients
                          if item['phaseAtRequest'] == 'edit-conflict.' + name and item['http'] == receipt['http']]
            require(candidates, 'The independent authenticated GET lacks a native action-phase receipt')
            # The peer's actual response proves its GET, but same-status polls cannot be assigned by socket.
            entry['peerGetCandidateSequences'] = candidates
        # A legitimate timer GET may start during the action or its .after barrier.
        entry['unassignedClientGetSequences'] = [item['sequence'] for item in clients
                                                if item['sequence'] not in assigned_gets]
        if body is None or code is not None:
            self.unchanged(before, after)
        if posts:
            post = posts[0]
            expected_response = dict(ok=code is None, snapshot=after['snapshot'])
            if code is not None:
                expected_response['code'] = code
            require(post['request'] == body and post['phaseAtRequest'] == 'edit-conflict.' + name,
                    'Native POST body or phase did not match the deliberate action')
            require(post['method'] == 'POST' and post['path'] == ROUTE and post['generation'] == 1
                    and post['actor'] is None and post['attribution'] == 'transport-only'
                    and post['http'] == 200 and post['authenticated'] is True
                    and post['nativeEnded'] is True and post['nativeAccepted'] is (code is None)
                    and post['response'] == expected_response and post['aborted'] is False,
                    'The native response/admission did not match the expected real CAS result')
            delivery = post['delivery']
            require(delivery['state'] == 'delivered' and delivery['finished'] is True
                    and delivery['bytes'] > 0 and delivery['intentionalAbort'] is False,
                    'The real native response was not normally delivered')
            require(body['owner'] == self.peer.owner == before['snapshot']['owner'],
                    'The POST did not use the independently GET-selected owner')
            entry['postSequence'] = post['sequence']
            entry['effect'] = self.effect(before, after, body, code)
            if actor == PEER:
                require(receipt['request'] == post['request'] and receipt['http'] == post['http']
                        and receipt['response'] == post['response']
                        and receipt['requestSha256'] == post['requestSha256'],
                        'Independent HTTP bytes/response disagree with the stock native receipt')
        elif actor == PEER and receipt.get('response') is not None:
            require(receipt['response'] == dict(ok=True, snapshot=after['snapshot']),
                    'Independent authenticated GET differs from the observer/disk snapshot')
        if match_rows:
            expected = projection(after['snapshot'])
            def matches(view):
                return (editor is None or editor(view)) and view['rows'] == expected
            entry['uiAfter'] = self.wait_view(matches)
        entry['status'] = 'passed'
        return entry

    @staticmethod
    def effect(before, after, body, code):
        old, new = before['snapshot'], after['snapshot']
        if code is not None:
            return dict(nativeCode=code, changedIds=[], unchangedIds=[row['id'] for row in old['items']])
        require(after['disk']['sha256'] != before['disk']['sha256'],
                'A successful non-no-op mutation did not change durable bytes')
        if body['op'] == 'add':
            old_ids = {row['id'] for row in old['items']}
            added = [row for row in new['items'] if row['id'] not in old_ids]
            require(len(added) == 1, 'Native add did not create exactly one new ID')
            target = added[0]
            require(target['text'] == body['text'] and target['revision'] == 1 and target['done'] is False
                    and new['items'] == [target, *old['items']]
                    and new['orderRevision'] != old['orderRevision'],
                    'Native add changed another record, used a duplicate ID or lost prepend order')
            return dict(targetId=target['id'], revision=target['revision'],
                        unchangedIds=[row['id'] for row in old['items']])
        target = row_by_id(old, body['id'])
        require(target['revision'] == body['expectedRevision'], 'Accepted mutation used an unexpected revision')
        unrelated = [row for row in old['items'] if row['id'] != target['id']]
        if body['op'] == 'remove':
            require(new['items'] == unrelated and new['orderRevision'] != old['orderRevision'],
                    'Native removal changed unrelated records/order or retained its target ID')
            return dict(targetId=target['id'], removedRevision=target['revision'],
                        unchangedIds=[row['id'] for row in unrelated])
        require(body['op'] == 'update' and set(body['patch']) == {'text'}
                and body['patch']['text'] != target['text'], 'Expected a real text-only edit')
        updated = row_by_id(new, target['id'])
        require(updated['text'] == body['patch']['text'] and updated['revision'] == target['revision'] + 1
                and updated['updatedAt'] >= target['updatedAt']
                and {key: item for key, item in updated.items() if key not in ('text', 'revision', 'updatedAt')}
                == {key: item for key, item in target.items() if key not in ('text', 'revision', 'updatedAt')}
                and new['items'] == [updated if row['id'] == target['id'] else row for row in old['items']]
                and new['orderRevision'] == old['orderRevision'],
                'Accepted edit changed identity, owner, completion, unrelated records or order')
        return dict(targetId=target['id'], beforeRevision=target['revision'], revision=updated['revision'],
                    unchangedIds=[row['id'] for row in unrelated])

    def peer_post(self, name, body):
        return self.phase(name, PEER, lambda: self.peer.post(body), body=body)

    def row(self, identity):
        return row_by_id(self.current['snapshot'], identity)


def closed(view):
    return not view['editor']['open']


def normal(draft):
    def matches(view):
        editor = view['editor']
        return (editor['open'] and editor['draft'] == draft and editor['saveEnabled']
                and not editor['canRebase'] and EDIT_NAME in editor['text']
                and '保存' in editor['text'] and '取消' in editor['text']
                and '本地草稿' not in editor['text']
                and not any(text.startswith(('原事项 ID：', '服务端当前内容：', '当前版本：'))
                            or '原事项已移除' in text for text in editor['text']))
    return matches


def conflict(captured, draft, current=None):
    required = {EDIT_NAME, '本地草稿', '刷新编辑状态', '按此版本编辑', '保存', '取消',
                '原事项 ID：' + captured['id'] + ' · 原版本 ' + str(captured['revision'])}
    if current is not None:
        required.update({'服务端当前内容：' + current['text'], '当前版本：' + str(current['revision'])})
        required.add('待办已在别处修改，你的草稿未保存。核对后选择“按此版本编辑”，再点“保存”。')
    else:
        required.add(REMOVED_LABEL)
        required.add('本次修改未保存。草稿仍在下方。')

    def matches(view):
        editor = view['editor']
        texts = set(editor['text'])
        return (editor['open'] and editor['draft'] == draft and not editor['saveEnabled']
                and editor['canRebase'] is (current is not None) and required <= texts
                and (REMOVED_LABEL not in texts if current is not None else
                     not any(text.startswith(('服务端当前内容：', '当前版本：')) for text in texts)))
    return matches


def _exercise(witness):
    w, ui, peer = witness, witness.ui, witness.peer
    w.phase('peer-anonymous-get', PEER, peer.anonymous_get, denied=True)
    w.phase('peer-login', PEER, peer.login)
    w.phase('peer-select-owner', PEER, peer.select_owner)
    require(peer.owner == w.current['snapshot']['owner'], 'Peer and observer selected different Todo owners')

    # The control deliberately shares the title used by the rename scenario.
    # A duplicate label is not a duplicate identity, nor evidence of absence.
    shared_title = 'W8 编辑冲突 · 同名原文'
    ordinary_title = 'W8 普通编辑 · 初始内容'
    control_step = w.peer_post('seed-unrelated-control', peer.add(shared_title))
    control = w.row(control_step['effect']['targetId'])
    seed = w.peer_post('seed-ordinary-A', peer.add(ordinary_title))
    first = w.row(seed['effect']['targetId'])
    w.phase('initial-primary-refresh', PRIMARY, ui.refresh, editor=closed,
            refresh=True, match_rows=True, quiet=QUIET_SECONDS)

    ordinary = dict(owner=peer.owner, captured=first, localDraft=shared_title)
    w.result['scenarios']['ordinary'] = ordinary
    w.phase('ordinary-open', PRIMARY, lambda: ui.open_edit(first['id'], first['text']),
            editor=normal(first['text']), match_rows=True)
    w.phase('ordinary-draft', PRIMARY, lambda: ui.fill_draft(shared_title), editor=normal(shared_title))
    ordinary['save'] = w.phase('ordinary-save', PRIMARY, ui.save, body=peer.update(first, shared_title),
                               editor=closed, match_rows=True)
    ordinary['saved'] = w.row(first['id'])
    ordinary['unrelatedControl'] = control
    ordinary['sameTitleIdsAfterSave'] = title_ids(w.current['snapshot'], shared_title)
    require(set(ordinary['sameTitleIdsAfterSave']) == {control['id'], first['id']},
            'The ordinary edit did not preserve two distinct same-title rows')

    captured = w.row(first['id'])
    draft = 'W8 本地草稿 · 重命名后仍完整保留'
    server_text = 'W8 同行修改 · 服务端当前内容'
    rename = dict(owner=peer.owner, A=captured, localDraft=draft, sharedOriginalTitle=shared_title,
                  sameTitleIdsAtOpen=title_ids(w.current['snapshot'], captured['text']))
    w.result['scenarios']['rename'] = rename
    w.phase('rename-open-A', PRIMARY, lambda: ui.open_edit(captured['id'], captured['text']),
            editor=normal(captured['text']), match_rows=True)
    w.phase('rename-local-draft', PRIMARY, lambda: ui.fill_draft(draft), editor=normal(draft))
    rename['peerRename'] = w.peer_post('rename-peer-renames-A', peer.update(captured, server_text))
    current_a = w.row(captured['id'])
    rename['currentA'] = current_a
    rename['peerAdd'] = w.peer_post('rename-peer-adds-same-title-B', peer.add(captured['text']))
    same_name_b = w.row(rename['peerAdd']['effect']['targetId'])
    rename['B'] = same_name_b
    rename['sameTitleIdsAfterPeer'] = title_ids(w.current['snapshot'], captured['text'])
    require(same_name_b['id'] != captured['id']
            and set(rename['sameTitleIdsAfterPeer']) == {same_name_b['id'], control['id']},
            'Rename must leave A present by ID and duplicate original-title labels on unrelated IDs')
    review = conflict(captured, draft, current_a)
    rename['refusal'] = w.phase('rename-stale-save', PRIMARY, ui.save,
                               body=peer.update(captured, draft), code='todo/stale-row',
                               editor=review, match_rows=True, quiet=QUIET_SECONDS)
    rename['shortcutBeforeRefresh'] = w.phase('rename-guarded-shortcut-before-refresh', PRIMARY,
                                              ui.press_save_shortcut, editor=review,
                                              match_rows=True, quiet=QUIET_SECONDS)
    rename['refresh'] = w.phase('rename-explicit-refresh', PRIMARY, ui.refresh, editor=review,
                               refresh=True, match_rows=True, quiet=QUIET_SECONDS)
    rename['guardedShortcuts'] = []
    for index in range(3):
        rename['guardedShortcuts'].append(w.phase('rename-guarded-shortcut-' + str(index + 1), PRIMARY,
                                                  ui.press_save_shortcut, editor=review,
                                                  match_rows=True, quiet=QUIET_SECONDS))
    rename['rebase'] = w.phase('rename-explicit-read-only-rebase', PRIMARY, ui.rebase,
                              editor=normal(draft), match_rows=True, quiet=QUIET_SECONDS)
    require(w.row(captured['id']) == current_a and w.row(same_name_b['id']) == same_name_b,
            'Explicit rebase wrote A or silently rebound the editor to same-name B')
    # A separate physical 保存 is the only operation allowed to use the newly selected revision.
    rename['explicitSaveAfterRebase'] = w.phase('rename-separate-save-after-rebase', PRIMARY, ui.save,
                                               body=peer.update(current_a, draft), editor=closed,
                                               match_rows=True)
    rename['savedA'] = w.row(captured['id'])
    require(w.row(same_name_b['id']) == same_name_b and w.row(control['id']) == control,
            'Rebased save modified an unrelated same-name record')
    rename['unchangedB'] = same_name_b

    # Reuse the successfully rebased A: removal must not transfer its captured ID
    # to a newly added row even though the new row has precisely its old title.
    captured = w.row(captured['id'])
    removed_draft = 'W8 本地草稿 · 原事项删除后仍完整保留'
    removal = dict(owner=peer.owner, A=captured, localDraft=removed_draft,
                   titleIdsAtOpen=title_ids(w.current['snapshot'], captured['text']))
    w.result['scenarios']['remove'] = removal
    w.phase('remove-open-A', PRIMARY, lambda: ui.open_edit(captured['id'], captured['text']),
            editor=normal(captured['text']), match_rows=True)
    w.phase('remove-local-draft', PRIMARY, lambda: ui.fill_draft(removed_draft), editor=normal(removed_draft))
    removal['peerRemove'] = w.peer_post('remove-peer-removes-A', peer.remove(captured))
    removal['remainingIdsAfterRemove'] = [row['id'] for row in w.current['snapshot']['items']]
    require(captured['id'] not in removal['remainingIdsAfterRemove'], 'Removed A is still present by ID')
    removal['peerRecreate'] = w.peer_post('remove-peer-recreates-title-as-B', peer.add(captured['text']))
    replacement = w.row(removal['peerRecreate']['effect']['targetId'])
    removal['B'] = replacement
    removal['sameTitleIdsAfterRecreate'] = title_ids(w.current['snapshot'], captured['text'])
    require(replacement['id'] != captured['id']
            and captured['id'] not in [row['id'] for row in w.current['snapshot']['items']]
            and replacement['id'] in removal['sameTitleIdsAfterRecreate'],
            'Recreated title did not have a new identity while captured A remained absent')
    removed_review = conflict(captured, removed_draft)
    removal['refusal'] = w.phase('remove-stale-save', PRIMARY, ui.save,
                                body=peer.update(captured, removed_draft), code='todo/not-found',
                                editor=removed_review, match_rows=True, quiet=QUIET_SECONDS)
    removal['shortcutBeforeRefresh'] = w.phase('remove-guarded-shortcut-before-refresh', PRIMARY,
                                               ui.press_save_shortcut, editor=removed_review,
                                               match_rows=True, quiet=QUIET_SECONDS)
    removal['refresh'] = w.phase('remove-explicit-refresh', PRIMARY, ui.refresh, editor=removed_review,
                                refresh=True, match_rows=True, quiet=QUIET_SECONDS)
    removal['guardedShortcuts'] = []
    for index in range(3):
        removal['guardedShortcuts'].append(w.phase('remove-guarded-shortcut-' + str(index + 1), PRIMARY,
                                                   ui.press_save_shortcut, editor=removed_review,
                                                   match_rows=True, quiet=QUIET_SECONDS))
    removal['cancel'] = w.phase('remove-cancel-without-write', PRIMARY, ui.cancel,
                               editor=closed, match_rows=True, quiet=QUIET_SECONDS)
    require(w.row(replacement['id']) == replacement and w.row(same_name_b['id']) == same_name_b
            and w.row(control['id']) == control, 'Removal review/cancel changed an unrelated or replacement row')

    reset_draft = 'W8 主动选择新事项 · 键盘保存成功'
    removal['freshEdit'] = dict(captured=replacement, localDraft=reset_draft)
    removal['freshEdit']['open'] = w.phase('reset-deliberately-open-B', PRIMARY,
                                           lambda: ui.open_edit(replacement['id'], replacement['text']),
                                           editor=normal(replacement['text']), match_rows=True)
    w.phase('reset-new-B-draft', PRIMARY, lambda: ui.fill_draft(reset_draft), editor=normal(reset_draft))
    removal['freshEdit']['save'] = w.phase('reset-keyboard-save-B', PRIMARY,
                                           lambda: ui.save(keyboard=True), body=peer.update(replacement, reset_draft),
                                           editor=closed, match_rows=True, quiet=QUIET_SECONDS)
    removal['freshEdit']['savedB'] = w.row(replacement['id'])
    require(w.row(control['id']) == control and w.row(same_name_b['id']) == same_name_b,
            'The reset control edit changed an unrelated full row record')

    previous = w.current
    final = w.barrier('complete')
    require(final['writes'] == previous['writes'], 'A late replay crossed the final read-only barrier')
    w.unchanged(previous, final)
    view = w.wait_view(lambda value: closed(value) and value['rows'] == projection(final['snapshot']))
    require(final['postCount'] == 11
            and sum(item['nativeAccepted'] for item in final['writes']) == 9,
            'The complete journey must contain nine accepted writes and exactly two native refusals')
    require([item['response']['code'] for item in final['writes'] if not item['nativeAccepted']]
            == ['todo/stale-row', 'todo/not-found'], 'Unexpected refusal code or auto-replayed edit')
    w.result['final'] = dict(barrier=len(w.result['barriers']) - 1, ui=view,
                            postCount=final['postCount'], accepted=9, refused=2,
                            postSequencesByActor={actor: [phase['postSequence'] for phase in w.result['phases']
                                                         if phase['actor'] == actor and 'postSequence' in phase]
                                                  for actor in (PRIMARY, PEER)},
                            unrelatedRowsUnchanged=[control, same_name_b],
                            absentOriginalId=captured['id'])


def run(ui, authority, artifacts: Path):
    """Run against the runner-owned installed Qt client and unchanged native host.

    Returns the raw result and writes journey-result.json, including partial
    native/UI evidence if an assertion fails. This module never launches a
    process, substitutes a response, manipulates a store, or closes the runner's
    clients. Authentication material remains in the peer object's memory.
    """
    artifacts = Path(artifacts).resolve(strict=True)
    result = dict(schema='todo-edit-conflict/1', status='running',
                  actors={PRIMARY: dict(kind='installed Qt', driver='physical UI contract'),
                          PEER: dict(kind='independent authenticated HTTP', ownerSelection='native GET',
                                     cookieJar='fresh, private, in-memory', proxies=False)},
                  scenarios={}, phases=[], barriers=[],
                  limits=[
                      'Installed desktop entry, binary/plugin provenance, X11 and lifecycle are the runner/stock-host witnesses; this journey does not infer them from HTTP success.',
                      'Actor labels identify exclusive scripted action intervals. Stock actor:null, transport-only receipts are retained verbatim and never attributed to a Qt PID by socket.',
                      'Incidental authenticated Qt polls, including polls during a closing barrier, remain unassigned. Each explicit refresh must produce an action-phase GET within 1000 ms of a newly observed Qt receipt, before the 1500 ms poll can recur.',
                      'Both clients use the same native owner capability. The peer performs its own login with a fresh cookie jar; this does not assert that issued cookie values differ.',
                      'All setup and peer mutations use the stock authenticated public endpoint. Barriers use unchanged native GET/disk/session observations, never an injected snapshot or proxy-generated rejection.',
                      'Same-title labels can be duplicated. Presence, absence, revision selection and unchanged-row checks use complete native IDs/records and actual physical UI rows in order.',
                      'No restart, alternate-owner, network-loss or arbitrary delayed-retry coverage is claimed. No-replay assertions cover the named barriers and bounded physical UI quiescence.',
                  ])
    peer = _Peer(authority)
    started = time.monotonic()
    witness = None
    try:
        witness = _Witness(ui, authority, peer, result)
        _exercise(witness)
        result['status'] = 'passed'
        return result
    except BaseException as error:
        result['status'] = 'failed'
        result['failure'] = dict(type=type(error).__name__,
                                 phase=witness.phase_name if witness is not None else 'initialization')
        if isinstance(error, JourneyFailure):
            result['failure']['message'] = str(error)
        raise
    finally:
        result['elapsedSeconds'] = time.monotonic() - started
        payload = peer.safe_json(result)
        with (artifacts / 'journey-result.json').open('x', encoding='utf-8') as stream:
            stream.write(payload)
