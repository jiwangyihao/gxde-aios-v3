"""F081: native reconnect, fixed-cut replay, and two-session accounting reads."""

TAGS = ('F081 A measured', 'F081 B missing', 'F081 B measured')
MEASURED = {TAGS[0]: (160, 24, 8, 12, 0.31, 'USD'),
            TAGS[2]: (77, 9, 5, 7, 0.47, 'EUR')}
SNAPSHOT_FIELDS = ('sessionId', 'requestId', 'responseId', 'seq', 'usage', 'tokenUsage', 'cost',
                   'sessionStats', 'records', 'end', 'answer', 'lastUser', 'turns', 'contextWindow',
                   'contextPressure', 'contextBreakdown', 'moneyScopes')
READ_FIELDS = ('context.providerInput', 'context.capacity', 'request.record', 'request.tokens',
               'request.total', 'session.tokens', 'request.cost', 'session.cost')


def endpoint_case(tag):
    if tag == TAGS[1]:
        return {'usage': None, 'moneyScope': None}
    total, cached, written, output, amount, currency = MEASURED[tag]
    return {'usage': {'prompt_tokens': total, 'completion_tokens': output, 'total_tokens': total + output,
                      'prompt_tokens_details': {'cached_tokens': cached, 'cache_write_tokens': written},
                      'cost': amount, 'currency': currency}, 'moneyScope': 'synthetic-endpoint-only'}


class Reconnect:
    def __init__(self, win, ctl, shared):
        self.win, self.ui, self.ctl, self.w = win, win.ui, ctl, shared
        self.owner = {'pid': self.ui.main.pid, 'xid': win.xid, 'hostPid': ctl.child.pid}

    def logical(self, session, tags):
        w = self.w
        records, stats = session['records'], session['sessionStats']
        users = [row for row in records if row['type'] == 'user/message']
        answers = [row for row in records if row['type'] == 'assistant/message']
        w.require(len(records) == 2 * len(tags) and [row['tag'] for row in users] == list(tags)
                  and [row['tag'] for row in answers] == list(tags), 'reconnect-logical-message-count-or-order')
        w.require(all(type(row['seq']) is int for row in records)
                  and [row['seq'] for row in records] == sorted({row['seq'] for row in records}),
                  'reconnect-logical-event-sequences')
        requests, responses = [row['requestId'] for row in users], [row['responseId'] for row in answers]
        w.require(len(set(requests)) == len(set(responses)) == len(tags)
                  and requests == [row['requestId'] for row in answers]
                  and all(user['seq'] < answer['seq'] for user, answer in zip(users, answers)),
                  'reconnect-duplicate-or-unbound-logical-message')
        w.require(session['requestId'] == session['lastUser']['id'] == requests[-1]
                  and session['responseId'] == responses[-1] and session['seq'] == answers[-1]['seq']
                  and session['usage'] == answers[-1]['usage'], 'reconnect-latest-request-response-identity')
        w.require(session['provenance'].get('sessionStatsPresent') is True and isinstance(stats, dict)
                  and type(stats.get('turns')) is int and type(stats.get('steps')) is int
                  and stats['turns'] == stats['steps'] == session['turns'] == len(tags),
                  'reconnect-missing-or-wrong-official-session-stats')

    def native_turn(self, ctl, state, key, tag, total_input, total_output):
        w = self.w
        session = state['sessions'][key]
        w.native_binding(state, key)
        w.require(session['sessionId'] == ctl.ready['ids'][key] and session['lastUser']['tag'] == tag
                  and session['end'] == 'completed' and session['answer'] == 'Ack ' + tag
                  and session['contextWindow'] == w.CAPACITY, 'reconnect-wrong-native-completed-turn')
        self.logical(session, (TAGS[0],) if key == 'A' else TAGS[1:2] if tag == TAGS[1] else TAGS[1:])
        usage, aggregate = session['usage'] or {}, session['tokenUsage'] or {}
        upstream = session['moneyScopes']['upstreamReported']
        if tag in MEASURED:
            total, cached, written, output, amount, currency = MEASURED[tag]
            expected = {'inputTokens': total - cached - written, 'cacheReadTokens': cached,
                        'cacheWriteTokens': written, 'outputTokens': output, 'totalTokens': total + output}
            w.require(all(type(usage.get(name)) is int and usage[name] == value for name, value in expected.items()),
                      'reconnect-wrong-native-disjoint-usage')
            w.require(all(type(aggregate.get(name)) is int and aggregate[name] == value for name, value in (
                ('uncachedInputTokens', total_input), ('outputTokens', total_output),
                ('cacheReadTokens', cached), ('cacheWriteTokens', written))), 'reconnect-wrong-native-aggregate')
            w.require(upstream['amountFieldPresent'] is True and upstream['amount'] == amount
                      and upstream['currencyFieldPresent'] is True and upstream['currency'] == currency
                      and upstream['scope'] == 'synthetic-endpoint-only', 'reconnect-endpoint-money-boundary')
        else:
            # The adapter may initialize absent counters; absence is not a measured zero.
            w.require(not w.measured_usage(usage) and not any(type(aggregate.get(name)) is int
                      and aggregate[name] > 0 for name in (*w.TOKEN_KEYS, 'uncachedInputTokens')),
                      'reconnect-missing-usage-became-measured')
            w.require(upstream['amountFieldPresent'] is False and upstream['currencyFieldPresent'] is False
                      and upstream['amount'] is None and upstream['currency'] is None,
                      'reconnect-missing-response-acquired-money')
        w.require(usage.get('cost') is None and usage.get('currency') is None and session['cost'] is None
                  and session['provenance']['nativeUsageHasCost'] is False
                  and session['provenance']['nativeUsageHasCurrency'] is False,
                  'reconnect-stock-money-forwarding-boundary-changed')
        return session

    def send(self, key, tag):
        sample = MEASURED.get(tag)
        uncached, output = (sample[0] - sample[1] - sample[2], sample[3]) if sample else (None, None)
        return self.w.send(self.win, self.ctl, key, tag, uncached, output,
                           validate=self.native_turn, case=endpoint_case(tag))

    def body(self, state, key, phase):
        w, access = self.w, self.ui.accessibility
        selection = self.win.selection(key)
        binding = w.native_binding(state, key)
        expected = state['sessions'][key]['answer']
        w.require(selection['sessionId'] == binding['sessionId'], 'reconnect-body-session-binding')

        def visible():
            w.require(w.active_owned(self.ui, self.win.xid), 'reconnect-body-window-owner')
            tree = w._scan(access, self.ui.main.pid, self.win.ref)
            groups = []
            for ref, node in tree.nodes.items():
                if not node.visible or not w.seat.inside(node.rect, w.bounds(tree.nodes[tree.root].rect)):
                    continue
                w.require(w._ancestry_current(access, tree, ref), 'reconnect-body-ancestry')
                name = str(access._call(*ref, w._PROPERTIES, 'Get', w._ACCESSIBLE, 'Name'))
                if name == '消息正文':
                    groups.append((ref, node))
            for group_ref, group in groups:
                for ref, node in tree.nodes.items():
                    if (ref == group_ref or not tree.in_dialog(ref, group_ref) or not node.visible
                            or not w.seat.inside(node.rect, w.bounds(group.rect))):
                        continue
                    w.require(w._ancestry_current(access, tree, ref), 'reconnect-message-body-ancestry')
                    name = str(access._call(*ref, w._PROPERTIES, 'Get', w._ACCESSIBLE, 'Name'))
                    text = w.native_text(access, ref, node)
                    observed = text if text.strip() == expected else name if name.strip() == expected else None
                    if observed is not None:
                        w.require(w.safe_text(observed, self.ctl.secrets), 'reconnect-unsafe-message-body')
                        return {'value': observed, 'role': node.role, 'rect': node.rect,
                                'source': 'Accessible.Text' if text.strip() == expected else 'Accessible.Name',
                                'bodyScope': {'name': '消息正文', 'role': group.role, 'rect': group.rect,
                                              'descendant': True},
                                'owner': selection['owner'], 'binding': binding, 'phase': phase}
            return None

        w.record.setdefault('bodies', []).append(self.ui.wait('owned native answer for selected request', visible))
        w.persist()

    def read(self, key, phase):
        self.body(self.ctl.ask(), key, phase)
        state = self.w.read_accounting(self.win, self.ctl, key, phase, capture=True, wallet=False)
        proof = self.w.record['reads'][-1]
        self.w.require({page['page'] for page in proof['pages']} == {'上下文', '会话费用'},
                       'reconnect-unneeded-accounting-page')
        return state, proof

    @staticmethod
    def fields(proof):
        return {name: value['value'] for page in proof['pages'] for name, value in page['fields'].items()}

    def restored(self, original, original_read, current, current_read):
        w = self.w
        w.require(w.same_session(original['sessions']['A'], current['sessions']['A']),
                  'reconnect-A-native-accounting-not-identical')
        first, last = original_read['selectionBefore'], current_read['selectionBefore']
        w.require(first['sessionId'] == last['sessionId'] == self.ctl.ready['ids']['A']
                  and first['owner'] == last['owner'] == {'pid': self.owner['pid'], 'xid': self.owner['xid']},
                  'reconnect-A-not-in-original-selected-view')
        before, after = self.fields(original_read), self.fields(current_read)
        w.require(all(before[name] == after[name] for name in READ_FIELDS),
                  'reconnect-A-visible-request-or-cumulative-fields-changed')

    def settings_owned(self):
        w = self.w
        return (w.active_owned(self.ui, self.settings_xid)
                and w._window_current(self.ui.accessibility, self.ui.main.pid, self.settings_window))

    def settings_tree(self):
        w = self.w
        w.require(self.settings_owned(), 'reconnect-settings-owner')
        tree = w._scan(self.ui.accessibility, self.ui.main.pid, self.settings_window.ref)
        root = tree.nodes[tree.root]
        w.require(root.visible and root.rect[2] > 100 and root.rect[3] > 100
                  and w.seat.inside(root.rect, (0, 0, *self.ui.screen)), 'reconnect-settings-geometry')
        return tree

    def named(self, tree, name, action=False):
        w, access = self.w, self.ui.accessibility
        matches = []
        for ref, node in tree.nodes.items():
            if not node.visible or not w.seat.inside(node.rect, w.bounds(tree.nodes[tree.root].rect)):
                continue
            w.require(w._ancestry_current(access, tree, ref), 'reconnect-settings-ancestry')
            if str(access._call(*ref, w._PROPERTIES, 'Get', w._ACCESSIBLE, 'Name')) != name:
                continue
            if action and (not node.states & w.ENABLED or not node.states & w.SENSITIVE
                           or not any(value in ('press', 'click', 'activate')
                                      for value in w.action_names(access, ref, node))):
                continue
            matches.append((tree, ref, node))
        w.require(len(matches) <= 1, 'reconnect-ambiguous-settings-control')
        return matches[0] if matches else None

    def control(self, name, action=False):
        return self.ui.wait('owned settings control ' + name,
                            lambda: self.named(self.settings_tree(), name, action))

    def settings_key(self, key):
        self.w.require(self.settings_owned(), 'reconnect-settings-key-owner')
        self.ui.key(key)
        self.w.record['inputs'].append({'key': key, 'surface': '工作台设置'})

    def settings_click(self, located, label):
        w = self.w
        tree, ref, node = located
        w.require(self.settings_owned() and w._ancestry_current(self.ui.accessibility, tree, ref)
                  and node.states & w.ENABLED and node.states & w.SENSITIVE
                  and w.seat.inside(node.rect, w.bounds(self.settings_rect)), 'reconnect-settings-click-owner')
        x, y, width, height = node.rect
        w._run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        w.record['inputs'].append({'click': label, 'rect': node.rect, 'surface': '工作台设置',
                                   'owner': {'pid': self.ui.main.pid, 'xid': self.settings_xid}})

    def open_settings(self):
        w = self.w
        baseline = w.capture_window_baseline(self.ui.accessibility, self.ui.main.pid)
        w.require(baseline is not None, 'reconnect-settings-window-baseline')
        previous = w.owned_windows(self.ui)
        self.win.key('ctrl+comma')
        self.settings_window = self.ui.wait('new formal settings window', lambda: w.find_opened_window(
            self.ui.accessibility, self.ui.main.pid, baseline))

        def opened():
            xid = w._run('xdotool', 'getactivewindow')
            return xid if w.owned_windows(self.ui) - previous == {xid} and w.active_owned(self.ui, xid) else None

        self.settings_xid = self.ui.wait('one new owned settings XID', opened)
        title = w._run('xdotool', 'getwindowname', self.settings_xid)
        w.require(w.safe_text(title, self.ctl.secrets)
                  and (title == '工作台设置' or title.startswith('工作台设置 — ')), 'reconnect-formal-settings-title')
        transient = w._run('xprop', '-id', self.settings_xid, 'WM_TRANSIENT_FOR')
        parent = w.re.search(r'window id # (0x[0-9a-fA-F]+)', transient)
        w.require(parent and int(parent[1], 16) == int(self.win.xid), 'reconnect-settings-transient-parent')
        geometry = w._run('xwininfo', '-id', self.settings_xid)
        self.settings_rect = tuple(int(w.re.search(r'^\s*' + w.re.escape(name) + r':\s*(-?\d+)',
                                                  geometry, w.re.M)[1]) for name in
                                   ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))
        self.control('连接')
        w.record['settings'] = {'owner': {'pid': self.ui.main.pid, 'xid': self.settings_xid},
                                'mainXid': self.win.xid, 'title': title, 'rect': self.settings_rect}
        w.persist()

    def enter_private_link(self):
        w, access = self.w, self.ui.accessibility

        def editable():
            tree = self.settings_tree()
            heading = self.named(tree, '启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。')
            login = self.named(tree, '连接')
            if not heading or not login:
                return None
            fields = []
            for ref, node in tree.nodes.items():
                if (not node.visible or not node.states & (1 << 7) or not node.states & w.ENABLED
                        or not node.states & w.SENSITIVE
                        or not w.seat.inside(node.rect, w.bounds(self.settings_rect))
                        or node.rect[1] < heading[2].rect[1] + heading[2].rect[3]
                        or node.rect[1] + node.rect[3] > login[2].rect[1]):
                    continue
                w.require(w._ancestry_current(access, tree, ref), 'reconnect-protected-input-ancestry')
                name = str(access._call(*ref, w._PROPERTIES, 'Get', w._ACCESSIBLE, 'Name'))
                if name in ('', 'DSH 启动链接'):
                    fields.append((tree, ref, node))
            w.require(len(fields) <= 1, 'reconnect-ambiguous-protected-input')
            return fields[0] if fields else None

        located = self.ui.wait('owned protected launch input', editable)
        self.settings_click(located, 'DSH 启动链接')
        ref = located[1]
        self.ui.wait('protected input owns keyboard', lambda: self.settings_tree().nodes[ref].states & w.FOCUSED)
        self.settings_key('ctrl+a')
        w.require(self.settings_owned(), 'reconnect-private-input-owner')
        w.sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '1', '--file', '-'],
                 input=self.ctl.launch_url.encode('utf-8'), stdout=w.sp.DEVNULL, stderr=w.sp.DEVNULL,
                 check=True, timeout=5)
        w.record['inputs'].append({'privateLinkViaStdin': True, 'sameHostLink': True, 'surface': '工作台设置'})
        self.settings_key('Return')
        self.control('断开', True)
        self.settings_key('Escape')
        self.ui.wait('settings closed', lambda: not w._window_current(access, self.ui.main.pid, self.settings_window))
        self.ui.wait('original main window active', lambda: w.active_owned(self.ui, self.win.xid))

    def follow(self, state, exclude=None):
        matches = [(connection, follow) for connection in state['connections']
                   if connection['id'] != exclude and connection['closedOrder'] is None
                   for follow in connection['follows'] if follow['sessionId'] == self.ctl.ready['ids']['A']
                   and follow['closedOrder'] is None and follow['cancelledOrder'] is None
                   and type(follow['snapshotCursor']) is int]
        return max(matches, key=lambda pair: (pair[0]['openedOrder'], pair[1]['openedOrder'])) if matches else None

    def reconnect(self, before):
        w = self.w
        w.stage('A-native-disconnect-reconnect')
        old = self.follow(before)
        w.require(old is not None, 'reconnect-missing-original-A-follow')
        old_connection, old_follow = old
        w.require(0 <= old_follow['snapshotCursor'] <= before['sessions']['A']['provenance']['asOfSeq'],
                  'reconnect-original-follow-cursor')
        self.open_settings()
        self.settings_click(self.control('断开', True), '断开')

        def closed():
            state = self.ctl.ask()
            w.require(w.same_state(before, state), 'reconnect-disconnect-mutated-accounting')
            connection = next((row for row in state['connections'] if row['id'] == old_connection['id']), None)
            w.require(connection is not None, 'reconnect-lost-old-socket-evidence')
            return (state, connection) if connection['closedOrder'] is not None else None

        disconnected, closed_connection = self.ui.wait('old native socket actually closed', closed)
        w.record['disconnect'] = {'connection': closed_connection, 'native': disconnected,
                                   'originalFollowStreamId': old_follow['streamId']}
        w.persist()
        self.enter_private_link()
        row = w.find_any(self.ui, {'打开会话：' + self.ctl.ready['titles']['A']}, action=True)
        if not row.states & w.SELECTED:
            self.win.sidebar('A')
        else:
            w.record['selections'].append(self.win.selection('A'))

        def delivered():
            state = self.ctl.ask()
            w.require(w.same_state(before, state), 'reconnect-resubscription-mutated-accounting')
            found = self.follow(state, old_connection['id'])
            return (state, *found) if found else None

        state, connection, follow = self.ui.wait('new native A follow delivers its snapshot', delivered)
        snapshot, original = follow['snapshot'], before['sessions']['A']
        w.require(old_connection['id'] != connection['id']
                  and old_connection['openedOrder'] < old_follow['openedOrder'] < closed_connection['closedOrder']
                  < connection['openedOrder'] < follow['openedOrder'] < follow['snapshotOrder'],
                  'reconnect-socket-close-open-follow-order')
        source = snapshot['provenance']
        w.require(source['asOfSeq'] == source['eventCursor'] == follow['snapshotCursor']
                  == original['provenance']['asOfSeq']
                  and all(snapshot[name] == original[name] for name in SNAPSHOT_FIELDS),
                  'reconnect-delivered-snapshot-not-original-fixed-cut')
        self.logical(snapshot, TAGS[:1])
        w.require(self.ui.main.pid == self.owner['pid'] and self.ctl.child.pid == self.owner['hostPid']
                  and self.ui.main.poll() is None and self.ctl.child.poll() is None,
                  'reconnect-replaced-installed-process-or-host')
        w.record['reconnect'] = {'owner': self.owner, 'oldConnection': old_connection,
                                 'closedConnection': closed_connection, 'newConnection': connection,
                                 'newFollowStreamId': follow['streamId'], 'fixedCut': source,
                                 'samePrivateLink': True, 'nativeStateUnchanged': True}
        w.persist()
        return state

    def run(self, initial):
        w = self.w
        w.require(isinstance(initial.get('connections'), list), 'reconnect-missing-transport-witness')
        w.record['scenario'] = 'F081-native-reconnect'
        self.win.sidebar('A')
        self.send('A', TAGS[0])
        a_before, a_read = self.read('A', 'A-before-reconnect')
        self.reconnect(a_before)
        a_after, a_after_read = self.read('A', 'A-after-reconnect')
        self.restored(a_before, a_read, a_after, a_after_read)
        self.win.sidebar('B')
        self.send('B', TAGS[1])
        missing, missing_read = self.read('B', 'B-missing')
        self.send('B', TAGS[2])
        measured, measured_read = self.read('B', 'B-measured')
        w.require(all(w.same_session(state['sessions']['A'], a_before['sessions']['A'])
                      for state in (missing, measured)), 'reconnect-B-mutated-A-accounting')
        self.win.sidebar('A')
        final, final_read = self.read('A', 'A-return')
        self.restored(a_before, a_read, final, final_read)
        self.logical(final['sessions']['A'], TAGS[:1])
        self.logical(final['sessions']['B'], TAGS[1:])
        w.require(w.same_session(final['sessions']['B'], measured['sessions']['B']), 'reconnect-A-return-mutated-B')
        w.require(len(final['prompts']) == len(final['receipts']) == len(w.record['turns']) == 3
                  and [row['tag'] for row in final['prompts']] == list(TAGS)
                  and [row['tag'] for row in final['receipts']] == list(TAGS), 'reconnect-extra-or-missing-send')
        requests = [row['requestId'] for row in final['prompts']]
        responses = [row['sourceId'] for row in final['receipts']]
        w.require(len(set(requests)) == len(set(responses)) == 3
                  and requests == [row['requestId'] for row in final['receipts']], 'reconnect-duplicate-request-or-response')
        w.record['requestLedger'] = {'requestCount': 3, 'receiptCount': 3, 'requestIds': requests, 'sourceIds': responses}
        w.record['availability'] = {'missingPhase': missing_read['phase'], 'measuredPhase': measured_read['phase'],
                                    'missing': self.fields(missing_read), 'measured': self.fields(measured_read),
                                    'policy': 'Absent usage is unavailable, never a measured zero.'}
        w.record['final'] = final
        w.record['scope'] = {
            'nativeHost': 'one installed --chat and stock packaged Host; original sequenced projections/events only',
            'reconnect': 'physical Ctrl+, / disconnect / same protected link; closed old socket, new native A follow and delivered snapshot',
            'binding': 'original selected Accessible.Description sessionId, state bit 23, PID/XID, official cursor and visible answer',
            'usage': 'nonzero disjoint cache reads/writes; actual latest-request and cumulative native labels',
            'context': 'provider input, model capacity and next-input estimates have independent native sources',
            'cost': 'request and session money remain unknown when the stock adapter strips source money',
            'positivePricesAndFX': 'synthetic endpoint USD/EUR metadata only; no FX conversion or real-invoice claim',
            'wallet': 'no wallet page or query; no tariff or market-rate lookup',
            'success': 'three distinct logical prompts/completions; identical A identity, accounting and stats across reconnect and B',
        }
        w.record['accountingVerified'] = True
        w.persist()


def exercise(win, ctl, initial, shared):
    Reconnect(win, ctl, shared).run(initial)
