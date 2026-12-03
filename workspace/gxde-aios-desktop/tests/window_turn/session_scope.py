#!/usr/bin/env python3
"""Watch a real DSH turn settle in A while B remains selected, then reconnect the same Qt process."""
import sys
from desktop import Journey, main
from ui import require, wait_for


class SessionSwitch(Journey):
    def view(self, key, expected_draft, *, no_a=False):
        title = self.spec[key]
        def matches():
            ui = self.ui.state(self.spec)
            if not ui['connected'] or title not in ui['currentTitles'] or ui['draft'] != expected_draft:
                return None
            self.require_binding(ui, title, self.ready['sessionId' if key == 'title' else 'guardId'])
            require(set(ui['currentTitles']) == {title}, 'Multiple active conversations')
            if no_a:
                require(not ui['stoppable'] and not any(ui['exposed'].values()) and not ui['transcriptExports'],
                        'The inactive A turn appeared in B')
            return ui
        return wait_for('selected native session, transcript and draft: ' + title, matches)

    def run(self):
        self.bootstrap()
        self.attach_host()
        self.report.update(feature='DSH-session-scope', case='switch-late-reply-reconnect')
        a, b = self.ready['sessionId'], self.ready['guardId']
        require(a != b, 'Two distinct native IDs are required')
        self.ui.put_draft(self.spec['prompt'], 'one-prompt-for-A')
        self.ui.click(self.ui.label('ChatComposer', '发送'))
        first = self.host.until('A-prefix-held', lambda r: r['running'] and r['model']['calls'] and
                                r['model']['calls'][0]['sentPrefix'] is not None)
        self.invariants(first)
        self.ui.find(self.ui.stop_name, action=True)
        self.ui.put_draft(self.spec['draft'], 'retain-A-draft')
        self.ui.choose(self.spec['guardTitle'])
        b_draft = 'Indigo unsent ' + b
        self.ui.put_draft(b_draft, 'only-B-draft')
        checks = self.report['boundaries']
        checks['B-before-late-reply'] = self.view('guardTitle', b_draft, no_a=True)
        self.ui.image('B-before')
        self.phase = 'release-A-while-B-is-current'
        require(self.host.ask('advance').get('ok'), 'A middle reply did not advance')
        middle = self.host.until('A-middle-after-switch', lambda r: r['model']['calls'][0]['sentMiddle'] is not None)
        checks['B-during-A-stream'] = self.view('guardTitle', b_draft, no_a=True)
        require(self.host.ask('release').get('ok'), 'A final reply did not release')
        final = self.host.until('A-complete-after-switch', lambda r: r['terminal'] and not r['running'])
        self.invariants(final, completed=True, middle=True)
        require(final['sessionId'] == a and final['guardId'] == b and final['guard']['unchanged'], 'Wrong native histories')
        checks['B-after-A-commit'] = self.view('guardTitle', b_draft, no_a=True)
        self.ui.image('B-after-A-commit')
        self.phase = 'native-transport-reconnect'
        old = self.host.ask('interrupt-desktop-follow')
        def new_peer():
            state = self.host.ask('desktop-follow-state')
            return state if state['live'] == 1 and state['connections'] > old['connections'] else None
        new = wait_for('a new actual DSH mux connection on the original host', new_peer)
        checks['B-after-reconnect'] = self.view('guardTitle', b_draft, no_a=True)
        self.ui.choose(self.spec['title'])
        checks['A-after-reconnect'] = self.view('title', self.spec['draft'])
        if checks['A-after-reconnect']['jump']:
            self.ui.click(self.ui.jump_name)
        def history_visible():
            native = self.native.state(self.primary.pid, self.xid, self.ui.title)
            shot = self.ui.snapshot('A-restored', self.spec, native)
            visible = ' '.join(' '.join(shot['ocrLines']).split())
            return shot if self.spec['suffix'].strip() in visible or shot['ui']['exposed']['suffix'] else None
        checks['A-rendered-history'] = wait_for('original A final reply in the reconnected transcript', history_visible)
        self.ui.choose(self.spec['guardTitle'])
        checks['B-after-return'] = self.view('guardTitle', b_draft, no_a=True)
        reread = self.host.observe('reconnected-native-histories')
        require(reread['nativeEventsSha256'] == final['nativeEventsSha256'] and
                reread['guard']['sha256'] == self.baseline['guard']['sha256'] and
                reread['assistantText'] == self.spec['prefix'] + self.spec['middle'] + self.spec['suffix'] and
                reread['counts']['prompts'] == 1 and reread['counts']['modelCalls'] == 1,
                'Reconnect changed host history, mixed sessions or replayed a write')
        self.report['verified'] = dict(A=a, B=b, hostPid=final['hostPid'], qtPid=self.primary.pid,
                                       firstMux=old, reconnectedMux=new, AHistory=reread['nativeEventsSha256'],
                                       BHistory=reread['guard']['sha256'], terminal=reread['terminal'],
                                       singleNativePrompt=True, BUnaffected=True)
        self.save()


if __name__ == '__main__':
    sys.exit(main(SessionSwitch))
