#!/usr/bin/env python3
"""F010: lost admission on A, an explicit send on B, then cold Qt and Host."""
import sys
from pathlib import Path

from seat import Host, Journey, digest, main, require, same_process, save, wait_for

SELECTED = 1 << 23
PROMPT = {'A': 'Read alpha once.', 'B': 'Read bravo once.'}
DRAFT = {'A': 'Unsent alpha draft.', 'B': 'Unsent bravo draft.'}
ANSWER = {'A': 'Composer local reply 1. Complete.', 'B': 'Composer local reply 2. Complete.'}


def history(view):
    return {s['sessionId']: [row for row in s['events'] if row['type'] in
            ('user/message', 'assistant/message', 'turn/start', 'turn/end')] for s in view['sessions']}


def followed(view, sid, ids, completed):
    connections = view['connections']
    return connections and connections[-1]['closedOrder'] is None and any(
        row['sessionId'] == sid and row['snapshot'] and row['closedOrder'] is None
        and row['snapshot']['requestIds'] == ids and row['snapshot']['completed'] == completed
        for row in connections[-1]['follows'])


class CrossSession(Journey):
    def start_primary(self):
        self.report['case'] = 'F010-cross-session'
        self.phase = 'start-cold' if self.report.get('desktopIdentities') else 'start-hot'
        super().start_primary()
        mapped = {Path(line.split(None, 5)[5]) for line in Path(f'/proc/{self.primary.pid}/maps').read_text().splitlines()
                  if len(line.split(None, 5)) == 6 and 'x' in line.split()[1]}
        libs = {}
        for name in ('libQt6Core.so.6.8.2', 'libgxde_style_plugin.so', 'libgxde-bernese-qt6.so.0.1.1'):
            paths = [path for path in mapped if path.name == name]
            require(len(paths) == 1, 'Expected one loaded ' + name)
            libs[name] = digest(paths[0].read_bytes())
        self.report['desktopIdentities'][-1]['libraries'] = libs

    def owned(self):
        state = self.native.state(self.primary.pid, self.xid, self.ui.title)
        require(same_process(self.primary_identity, state['process']) and state['ownerPid'] == self.primary.pid
                and state['activeXid'] == self.xid and state['mapState'] == 'IsViewable'
                and state['mappedChatXids'] == [self.xid], 'Expected sole active private Chat window')

    def selected(self, key, choose=False):
        self.owned()
        target = self.targets[key]
        name = '打开会话：' + target['title']
        row = self.ui.find(name, action=True)
        bindings = self.ui.accessibility.descriptions(self.primary.pid, {name})
        require(len(bindings) == 1 and target['sessionId'] in bindings[0]['description'].split(' · '),
                'Sidebar row not bound to the intended native session')
        if choose and not row.states & SELECTED:
            self.ui.choose(target['title'])
        wait_for('selected ' + key, lambda: self.ui.find(name).states & SELECTED)
        self.ui.find('当前会话：' + target['title'])

    def checkpoint(self, label, key, draft, *, complete=False):
        self.phase = label
        self.selected(key)
        self.ui.exact(draft)
        other = 'B' if key == 'A' else 'A'
        if complete:
            self.ui.absence('停止')
            self.ui.find('发送')
            wait_for('visible reply ' + key, lambda: any(ANSWER[key] in (n.text or n.name)
                     for n in self.ui.nodes() if n.name != self.ui.draft_name))
        surface, view = self.stage(label)
        target = next(s for s in view['sessions'] if s['sessionId'] == self.targets[key]['sessionId'])
        self.displayed_session(surface, target)
        require(surface['draft'] == draft, 'Wrong draft at ' + label)
        visible = '\n'.join(surface['visibleText'] + surface['a11yNames'])
        require(all(text not in visible for text in (PROMPT[other], ANSWER[other], DRAFT[other])),
                'Other session appeared at ' + label)
        if complete:
            require(PROMPT[key] in visible and ANSWER[key] in visible and not target['running'],
                    'Completed transcript missing at ' + label)
        return view

    def submit(self, key):
        self.phase = 'send-' + key
        self.selected(key)
        self.ui.exact('')
        self.ui.put(PROMPT[key])
        self.ui.find('发送', action=True)
        self.checkpoint('before-send-' + key, key, PROMPT[key])
        self.phase = 'dispatch-' + key
        self.owned()
        for name in ('prompts', 'userMessages', 'starts', 'model'):
            self.expected[name] += 1
        self.ui.click('发送')
        sid = self.targets[key]['sessionId']
        view = self.settled(lambda v: len(v['prepared']) == self.expected['model']
                            and any(s['sessionId'] == sid and s['running'] for s in v['sessions']))
        save('dispatch-' + key + '.json', view)
        posts = [r for r in view['wire'] if r['method'] == 'session/prompt' and r.get('sessionId') == sid]
        inputs = [r for r in history(view)[sid] if r['type'] == 'user/message']
        users = [r for r in inputs if r['source'] == 'user']
        calls = [r for r in view['modelCalls'] if r['sessionId'] == sid]
        require(len(posts) == len(users) == len(calls) == 1 and posts[0]['methodMatches']
                and users[0]['text'] == PROMPT[key]
                and posts[0]['requestId'] and posts[0]['requestId'] == users[0]['requestId']
                and all(r['source'] in ('user', 'runtime-context') for r in inputs)
                and calls[0]['userTextHashes'] == [r['sha256'] for r in inputs], 'Wrong native prompt or model target')
        call = calls[0]
        require(any(p['sessionId'] == sid and p['routeMatches'] and p['id'] == call['preparationId']
                    for p in view['prepared']), 'Native model route mismatch')
        self.report['checks'][key] = {'sessionId': sid, 'requestId': posts[0]['requestId'],
                                     'rpcId': posts[0]['rpcId'], 'modelId': call['id'], 'userSeq': users[0]['seq']}
        return posts[0]

    def complete_one(self, key):
        self.phase = 'finish-' + key
        call = self.report['checks'][key]['modelId']
        require(self.host.ask('release ' + key)['released'] == call, 'Wrong model stream completed')
        self.expected['ends'] += 1
        sid = self.targets[key]['sessionId']
        view = self.settled(lambda v: call not in v['pending'] and not any(
            s['running'] for s in v['sessions'] if s['sessionId'] == sid))
        messages = history(view)[sid]
        answers = [r for r in messages if r['type'] == 'assistant/message']
        ends = [r for r in messages if r['type'] == 'turn/end']
        require(len(answers) == len(ends) == 1 and answers[0]['text'] == ANSWER[key]
                and not answers[0]['interrupted'] and ends[0]['reason'] == 'completed'
                and self.report['checks'][key]['userSeq'] < answers[0]['seq'] < ends[0]['seq'],
                'Unexpected assistant history')
        self.report['checks'][key].update(replySeq=answers[0]['seq'], endSeq=ends[0]['seq'])

    def exit_pair(self, phase):
        self.phase = phase + '-quit'
        self.owned()
        self.ui.click('桌面菜单')
        self.ui.find('退出', action=True)
        self.owned()
        self.ui.click('退出')
        require(self.primary.wait(10) == 0, 'Chat did not exit naturally')
        self.primary = None
        view = self.settled(lambda v: v['connections'] and all(c['closedOrder'] for c in v['connections']))
        final = self.host.ask('quit')
        save(phase + '-exit.json', final)
        require(self.host.child.wait(12) == 0 and final['bye'], 'Host did not exit cleanly')
        self.counts(final)
        require(history(view) == history(final) == self.committed, 'History changed at shutdown')
        self.host = None
        return final

    def cleanup(self):
        # Never try a second quit or a global shortcut on a failed scene. The
        # base class records private fixture teardown separately from success.
        if not self.report['passed']:
            self.primary = None
        super().cleanup()

    def run(self):
        self.bootstrap()
        self.report['provenance'] = self.host.ready['provenance']
        self.targets = self.report['provenance']['targets']
        self.session_id = a = self.targets['A']['sessionId']
        self.guard_session_id = b = self.targets['B']['sessionId']
        self.counts(self.host.ready)
        self.selected('A', choose=True)
        self.settled(lambda v: followed(v, a, [], 0))
        hold_id = self.host.ask('hold-prompt')['armed']
        first = self.submit('A')
        view, hold = self.held_receipt(hold_id)
        save('held-A.json', view)
        require(hold['native']['ok'] and hold['native']['accepted'] and hold['native']['rpcId'] == first['rpcId'],
                'Not an accepted original request')
        self.phase = 'lost-ack'
        checks = self.report['checks']
        checks['loss'] = self.host.ask('drop-accepted')
        require(checks['loss']['sent'] == 0 and checks['loss']['requestId'] == first['requestId'],
                'Acceptance did not stay on the server')
        self.settled(lambda v: any(r.get('rpcId') == first['rpcId'] and r.get('finished') is False for r in v['wire']))
        checks['cut'] = self.host.ask('cut-follow')
        self.phase = 'refollow-A'
        recovery = self.settled(lambda v: len(v['connections']) == 2 and v['connections'][0]['closedOrder']
                                and followed(v, a, [first['requestId']], 0))
        save('refollow-A.json', recovery)
        self.ui.find('停止', action=True)
        self.checkpoint('refollow-A', 'A', PROMPT['A'])
        self.ui.put(DRAFT['A'])
        self.selected('B', choose=True)
        self.settled(lambda v: followed(v, b, [], 0))
        second = self.submit('B')
        require(first['requestId'] != second['requestId'] and first['rpcId'] != second['rpcId'], 'Reused prompt identity')
        self.ui.exact('')
        self.ui.put(DRAFT['B'])
        both = self.checkpoint('both-running', 'B', DRAFT['B'])
        require(len(both['pending']) == 2 and all(s['running'] for s in both['sessions']), 'Streams did not overlap')
        self.complete_one('B')
        self.checkpoint('B-first', 'B', DRAFT['B'], complete=True)
        self.complete_one('A')
        self.checkpoint('late-A-on-B', 'B', DRAFT['B'], complete=True)
        self.selected('A', choose=True)
        warm = self.checkpoint('back-A', 'A', DRAFT['A'], complete=True)
        self.committed = history(warm)
        hot_pid, qt_pid = self.host.child.pid, self.primary.pid
        hot = self.exit_pair('hot')
        receipts = [r for r in hot['receipts'] if r['method'] == 'session/prompt']
        require(len(hot['connections']) == 2 and len(receipts) == 1 and receipts[0]['sessionId'] == b
                and receipts[0]['rpcId'] == second['rpcId'] and receipts[0]['requestId'] == second['requestId']
                and receipts[0]['status'] == 200 and receipts[0]['ok'] and receipts[0]['accepted']
                and len(hot['prepared']) == 2 and all(c['finished'] and not c['aborted'] for c in hot['modelCalls']),
                'Unexpected native admissions, model completions or reconnects')
        self.phase = 'cold-read'
        self.host = Host(self.report, cold=True)
        self.expected.update(prompts=0, model=0)
        cold = self.counts(self.host.ready)
        require(self.host.child.pid != hot_pid and cold['provenance'] == self.report['provenance']
                and history(cold) == self.committed, 'Cold Host did not read the original sessions')
        self.start_primary()
        require(self.primary.pid != qt_pid, 'Not a cold Qt process')
        for key in ('A', 'B'):
            self.selected(key, choose=True)
            self.settled(lambda v: followed(v, checks[key]['sessionId'], [checks[key]['requestId']], 1))
            self.checkpoint('cold-' + key, key, '', complete=True)
        final = self.exit_pair('cold')
        require(len(final['connections']) == 1 and not final['prepared'] and not final['receipts']
                and not final['pending'], 'Unexpected cold request')
        checks['hotCounts'], checks['coldCounts'] = hot['counts'], final['counts']
        self.report['passed'] = True


if __name__ == '__main__':
    sys.exit(main(CrossSession))
