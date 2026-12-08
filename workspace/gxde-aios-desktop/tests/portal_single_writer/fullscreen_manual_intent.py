"""Installed daemon: explicit dismissal vs. a window hidden by the fullscreen policy."""
from pathlib import Path

from PIL import ImageGrab

from attachments.desktop import _CHECKED, _run
from attachments.verify import require
from portal_popup_x11 import PIN, PORTAL, same_caption
from portal_single_writer import desktop as w


def exercise(ui, children):
    require(ui.app.parent == Path('/mnt/installation/bin') and ui.qt.args[-1] == '--daemon',
            'Manual-intent case requires the installed background entry')
    report = ui.report
    report['elfSha256'] = w.file_record(ui.app, ui.app.parent)['sha256']
    report['actions'] = []
    host = ui.host

    def writes(obs):
        return [r for r in obs['requests'] if r['path'].startswith(w.ROUTE) and r['method'] not in ('GET', 'HEAD')]

    baseline = host.observe('daemon-start')
    storage = w.business_storage()
    require(baseline['snapshot']['items'] == [] and baseline['snapshot']['revision'] == 0 and not writes(baseline),
            'Not a clean private staging service')

    def acts_since(mark):
        return [{'kind': event['kind'], 'xid': event['identity']['xid']} for event in ui.x.events[mark:]
                if event['kind'] in ('map', 'unmap') and event['identity'].get('pid') == ui.qt.pid
                and not event['identity'].get('ownerWindow') and same_caption(event['identity'].get('title'), PORTAL)]

    def record(name, mark):
        ui.x.pump()
        native = ui.x.snapshot()
        panel = ui.window(PORTAL)
        pin = ui.node(PORTAL, PIN) if panel else None
        obs = host.observe(name)
        row = {'phase': name, 'mapped': bool(panel), 'portal': panel, 'active': native['activeWindow'],
               'focus': native['focusWindow'], 'focusPid': native['focusPid'],
               'panelPinned': bool(pin.states & _CHECKED) if pin and pin.visible else None,
               'peers': {who: {'xid': xid, 'fullscreen': ui.x.atom('_NET_WM_STATE_FULLSCREEN') in
                               (ui.x.property(xid, '_NET_WM_STATE') or [])} for who, (_, xid) in ui.actors.items()},
               'mapEvents': acts_since(mark), 'revision': obs['snapshot']['revision'],
               'items': [{'id': item['id'], 'pinned': item['pinned']} for item in obs['snapshot']['items']],
               'writes': len(writes(obs))}
        report['actions'].append(row)
        require(obs['carrier']['status'] == 200 and obs['carrier']['body']['snapshot'] == obs['snapshot'] == baseline['snapshot']
                and writes(obs) == writes(baseline) and w.business_storage() == storage,
                'An action changed authoritative staging: ' + name)
        return row

    def peer_step(name, action, who, *, visible, full=False, edge=None, pinned=None):
        mark = ui.x.mark()
        try:
            ui.step(name, action, who=who, full=full, visible=visible, edge=edge)
        finally:
            row = record(name, mark)  # Keep the observed map and real focus even on a failing baseline.
        if pinned is not None:
            require(row['panelPinned'] is pinned, 'Unexpected pin after ' + name)

    def explicit(name, was_hidden, pinned):
        mark = ui.x.mark()
        require(bool(ui.window(PORTAL)) != was_hidden, 'Wrong mapping before explicit command: ' + name)
        client = children.start([ui.app, '--portal'], env=ui.env)
        require(children.finish(client, 'forwarded-portal-intent') == 0, 'Explicit Portal command was not acknowledged')
        def foreground():
            panel = ui.window(PORTAL)
            if not panel or panel['overrideRedirect'] or ui.x.active() != panel['xid']: return False
            focus = ui.x.snapshot()['focusWindow']
            while focus not in (0, 1, ui.x.root, panel['xid']): focus = ui.x.tree(focus)[0]
            return focus == panel['xid']
        ui.wait('forwarded manual intent mapped and focused the daemon Portal', foreground)
        ui.control(PORTAL, PIN)
        row = record(name, mark)
        require(row['mapped'] and row['panelPinned'] is pinned, 'Wrong explicit presentation: ' + name)

    def dismiss(name):
        mark = ui.x.mark()
        ui.click(PORTAL, '隐藏传送门')
        ui.wait('physical dismissal unmaps Portal', lambda: not ui.window(PORTAL))
        row = record(name, mark)
        require(any(e['kind'] == 'unmap' for e in row['mapEvents']), 'Missing native unmap after dismissal')

    require(not ui.window(PORTAL), 'Daemon startup opened Portal without intent')
    explicit('initial-explicit', True, False)
    ui.click(PORTAL, PIN)
    ui.wait('empty panel physically pinned', lambda: ui.control(PORTAL, PIN).states & _CHECKED)
    peer_step('pinned-normal', 'activate', 'A', visible=True, pinned=True)
    peer_step('policy-hides-pinned', 'alt+F11', 'A', visible=False, full=True, edge='unmap')
    peer_step('policy-restores-pinned', 'alt+F11', 'A', visible=True, edge='map', pinned=True)
    explicit('pinned-already-mapped', False, True)
    ui.stage_note()
    baseline = host.observe('single-user-save'); storage = w.business_storage()
    item, = baseline['snapshot']['items']; post, = writes(baseline)
    require(baseline['snapshot']['revision'] == 1 and item['kind'] == 'text' and not item['pinned']
            and post['source'] == 'qt' and post['method'] == 'POST' and post['status'] == 200 and storage,
            'Expected one acknowledged Qt stage, not a pinned item')
    report['original'] = {'id': item['id'], 'sha256': w.digest(item['text'].encode())}
    def selected():
        require(ui.control(PORTAL, '选择 ' + item['name']).states & _CHECKED, 'Reopened Portal lost the selected original')
    selected()
    dismiss('user-hides-pinned-with-item')
    peer_step('hidden-normal-a', 'activate', 'A', visible=False)
    peer_step('hidden-normal-b', 'activate', 'B', visible=False)
    explicit('ordinary-explicit-reopen', True, False); selected()
    dismiss('user-hides-unpinned-with-item')
    peer_step('hidden-before-full', 'activate', 'A', visible=False)
    peer_step('user-hidden-enter-full', 'alt+F11', 'A', visible=False, full=True)
    peer_step('user-hidden-exit-full', 'alt+F11', 'A', visible=False)
    explicit('explicit-after-full', True, False); selected()
    peer_step('reopened-normal', 'activate', 'A', visible=True, pinned=False)
    # Look at the displayed row on the private X11 root, not its backing pixmap.
    # The hidden fullscreen peer is the negative control for these same pixels.
    def checkbox_box():
        x, y, width, height = ui.control(PORTAL, '选择 ' + item['name']).rect
        return (x, y, x + width, y + height)

    def screen_patch(box):
        with ImageGrab.grab(bbox=box) as frame:
            return frame.convert('L')

    box = checkbox_box()
    reference = screen_patch(box)
    peer_step('policy-hides-reopened', 'alt+F11', 'A', visible=False, full=True, edge='unmap')
    hidden = screen_patch(box)
    ref = reference.tobytes()
    background = hidden.tobytes()
    # Sample contrasting detail (including the checkmark), not a flat background.
    width, height = reference.size
    detail = [i for i in range(1, len(ref)) if i % width and abs(ref[i] - ref[i-1]) >= 32
              and abs(ref[i] - background[i]) >= 32]
    require(len(detail) >= 8, 'The staged checkbox is not distinguishable from the fullscreen peer')
    peer_step('policy-restores-staged', 'alt+F11', 'A', visible=True, edge='map', pinned=False)
    def drawn():
        frame = screen_patch(checkbox_box())
        if frame.size != reference.size:
            return False
        pixels = frame.tobytes()
        matches = sum(abs(ref[i] - pixels[i]) <= 16 for i in detail)
        report['restoredRaster'] = {'numberOfDetailPixels': len(detail), 'matched': matches,
                                    'negativeMatches': sum(abs(ref[i] - background[i]) <= 16 for i in detail)}
        return matches >= 0.80 * len(detail)

    ui.wait('staged checkbox actually painted on the restored X11 panel', drawn)
    require(ui.view(False, False, 'A', True), 'Reading the restored frame must not activate Portal')
    selected()
