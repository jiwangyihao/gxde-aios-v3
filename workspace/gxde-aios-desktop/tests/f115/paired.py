"""Installed F115 pair: drive Qt, then check the actual native dispatcher and both processes."""
import hashlib
import json
import os

from ui_output import ARG_MARK, ENV_KEY, ENV_VALUE, DesktopOutput

HEALTHY = 'f115_note'
PEER = 'f115_peer'
WARNING = 'MCP stdio 启动失败。请检查程序、参数和环境，保存并启用后重启本机引擎。'


def journey(args, root, host, ui, result, driver, *, model=None):
    require = driver.require
    require(args.entry != args.cli, 'pair-requires-managed-installation')
    repair = args.pair == 'repair'
    diagnostic = repair or args.pair == 'chat'
    order = [PEER, HEALTHY] if diagnostic else [HEALTHY, PEER]
    failure = driver.HERE / 'startup-error.mjs'
    log = root / 'f115-startup-exits.jsonl'
    overlay = root / 'dsh/gxde-desktop-mcp-stdio.json'
    result.update(pair=args.pair, order=order, uiChecks=[], sampleFailureSha256=driver.digest_file(failure))
    if model is None:
        result['pairDriverSha256'] = driver.digest_file(driver.HERE / 'owned-notes.mjs')

    def entry(name, failing=False):
        sample = failure if failing else args.sample
        flag = ('--diagnostic' if diagnostic else '--exit') if failing else '--stdio'
        env = {'F115_SAMPLE': 'public', 'F115_PAIR_SERVICE': name, ENV_KEY: ENV_VALUE}
        if model and not failing:
            env['F115_CHAT_RECEIPT'] = '1'
        return {'name': name, 'command': str(args.sample_command), 'args': [str(sample), flag, ARG_MARK], 'env': env}

    def saved(names, enabled, broken):
        # Qt is the only writer. Check the exact saved identity and configuration without exporting it.
        info = overlay.lstat()
        require(overlay.is_file() and not overlay.is_symlink() and info.st_uid == os.getuid()
                and not info.st_mode & 0o077, 'pair-overlay-not-private')
        rows = [patch['insert'][0] for patch in json.loads(overlay.read_bytes())]
        require([r['config']['serverName'] for r in rows] == names, 'pair-row-membership')
        ids = {}
        for name, row in zip(names, rows):
            config = entry(name, broken and name == PEER)
            config.pop('name')
            config.update(serverName=name, transport='stdio', reconnect={'enabled': False}, failOnStartupError=True)
            require(row['name'] == '@deepseek-ai/dsh-mcp-client' and row['config'] == config
                    and row['disabled'] is (name not in enabled), 'pair-configuration-changed')
            ids[name] = row['id']
        require(len(set(ids.values())) == len(names), 'pair-duplicate-id')
        return ids

    def scan(stage):
        nodes = ui.nodes()
        labels = {s for n in nodes for s in (n.name, n.text) if s}
        hits = DesktopOutput.hits('\n'.join(labels).encode())
        result['uiChecks'].append({'stage': stage, 'nodes': len(nodes), 'markerHits': hits})
        require(not any(hits.values()), 'marker-in-pair-window')
        return nodes

    def engine_state(failed):
        ui.find(driver.RESTART, action=True)
        if failed:
            ui.wait('owned engine startup warning', lambda: any('MCP stdio 服务加载失败' in s
                    for n in ui.nodes() for s in (n.name, n.text)))
        nodes = scan('engine-failed' if failed else 'engine-restarted')
        notices = [n for n in nodes if any('MCP stdio' in s and ('失败' in s or '未能确认' in s)
                                            for s in (n.name, n.text))]
        require(len(notices) == int(failed), 'wrong-engine-failure-count')

    def reveal(label):
        # AT-SPI reports a clipped control as showing even when its centre is outside the dialog.
        window = driver._run('xdotool', 'getactivewindow')
        require(int(driver._run('xdotool', 'getwindowpid', window)) == ui.main.pid, 'foreign-focus')
        geometry = dict(line.split('=', 1) for line in
                        driver._run('xdotool', 'getwindowgeometry', '--shell', window).splitlines())
        x, y, width, height = (int(geometry[k]) for k in ('X', 'Y', 'WIDTH', 'HEIGHT'))
        low, high = y + 48, y + height - 28

        def in_view():
            # Qt retains a zero-size alert object for every healthy row.
            targets = [n for n in ui.accessibility.nodes(ui.main.pid)
                       if n.name == label and n.enabled and n.rect[2] > 0 and n.rect[3] > 0]
            if len(targets) != 1:
                return False
            node = targets[0]
            left, top, w, h = node.rect
            if low <= top and top + h <= high:
                return node.visible and x <= left and left + w <= x + width
            require(driver._run('xdotool', 'getactivewindow') == window, 'focus-changed')
            driver._run('xdotool', 'mousemove', x + 3 * width // 4, (low + high) // 2,
                        'click', 5 if top + h > high else 4)
            return False

        ui.wait('complete MCP control within settings viewport', in_view)

    def rows(stage, names, failed):
        reveal(WARNING if failed else names[-1] + ' · 已启用')
        for name in names:
            ui.find(name + ' · 已启用')
        nodes = scan(stage)
        labels = {name: [n.rect for n in nodes if n.name == name + ' · 已启用'] for name in order}
        require(all(len(labels[n]) == int(n in names) for n in order), 'unexpected-enabled-labels')
        boxes = {n: labels[n][0] for n in names}
        require(sorted(names, key=lambda n: boxes[n][1]) == names, 'wrong-visual-row-order')
        tips = [n.rect for n in nodes if WARNING in (n.name, n.text)]
        evidence = {'rows': boxes, 'warnings': tips}
        result['uiChecks'][-1].update(evidence)
        require(len(tips) == int(failed), 'wrong-row-warning-count')
        if failed:
            # The wrapped alert is directly below the failed title, beside its own actions.
            x, y, width, height = tips[0]
            owners = [n for n, (rx, ry, rw, rh) in boxes.items()
                      if abs(rx - x) <= 1 and 0 <= y - (ry + rh) <= 12]
            bx, by, bw, bh = ui.find('停用 ' + PEER, action=True).rect
            healthy = boxes[HEALTHY]
            require(owners == [PEER] and boxes[PEER][1] <= by + bh / 2 <= y + height
                    and (healthy[1] + healthy[3] <= boxes[PEER][1] or healthy[1] >= y + height),
                    'warning-attached-to-healthy-service')
            result['uiChecks'][-1]['warningOwner'] = owners[0]

    def enable(name):
        reveal('启用 ' + name)
        ui.click_settled('启用 ' + name)
        ui.find('确认启用', action=True)
        scan('confirm-' + name)
        ui.logged_click('确认启用', 'enable-' + name, 'enabled')
        ui.find(name + ' · 已启用')

    def failed_exits():
        raw = [json.loads(line) for line in log.read_bytes().splitlines()]
        expected = [hashlib.sha256(os.fsencode(v)).hexdigest() for v in
                    (args.sample_command, ARG_MARK, ENV_KEY, ENV_VALUE)]
        require(len(raw) == 2 and raw[0]['pid'] != raw[1]['pid'] and all(
            row['input'] == expected and row['code'] == (42 if diagnostic else 41)
            and row['stderrBytes'] == (35 if diagnostic else 0) for row in raw), 'unexpected-failed-child-or-retry')
        return [{k: row[k] for k in ('pid', 'ppid', 'code', 'stderrBytes')} for row in raw]

    def call(stage, repaired=False):
        result['phase'] = stage
        observed = host.exercise_pair(root, repaired)
        pid = observed['pid']
        identity = ui.processes.identity(pid, args.node, ui.main.pid,
                                         [str(args.node), str(args.entry), *host.arguments(overlay.parent)])
        ui.processes.environment_matches(pid)
        children = []
        for note in observed['calls']:
            child = ui.processes.identity(note['pid'], args.node, pid,
                    [str(args.sample_command), str(args.sample), '--stdio', ARG_MARK])
            ui.processes.environment_matches(note['pid'], sample=True)
            require(driver.process_environment(note['pid']).get('F115_PAIR_SERVICE') == note['service'],
                    'note-from-wrong-child')
            require(note['noteDigest'] == hashlib.sha256(b'F115 public local note.').hexdigest(), 'wrong-public-note')
            children.append(child)
        require(len({c['pid'] for c in children}) == len(children), 'same-child-for-distinct-services')
        require(set(ui.processes.nodes()) == {pid, *(c['pid'] for c in children)}, 'unexpected-live-child')
        row = {'stage': stage, 'host': identity, 'children': children, 'tools': observed['tools'],
               'calls': observed['calls'], 'session': observed['session'], 'executions': observed['executions'],
               'resultEvents': observed['hostToolResults'], 'modelRequests': observed['modelRequests']}
        result['stages'].append(row)
        return row

    result['phase'] = 'configure-two'
    ui.start()
    ui.mcp(opening=True)
    ui.draft(json.dumps([entry(n, n == PEER) for n in order], separators=(',', ':')))
    scan('draft')
    ui.logged_click(driver.SAVE, 'save-pair', 'saved-disabled')
    ids = saved(order, [], True)
    for name in order:
        enable(name)
    require(saved(order, order, True) == ids, 'enabled-different-entry')
    ui.processes.no_nodes()
    require(not log.exists(), 'early-spawn')
    result['phase'] = 'startup'
    ui.start_engine()
    engine_state(True)
    ui.mcp()
    rows('failed-pair', order, True)
    result['actionableFailure'] = True
    failures = result['failureExits'] = failed_exits()
    if model is not None:
        from chat import send_note
        send_note(args, root, host, ui, result, driver, model, scan)
        require(failed_exits() == failures, 'unexpected-failed-peer-restart')
        return
    first = call('healthy-during-peer-failure')
    require(all(c['ppid'] == first['host']['pid'] for c in failures), 'unrelated-failing-process')
    result['phase'] = 'edit-peer'
    if repair:
        ui.logged_click(driver.READ, 'read-before-repair', 'read')
        ui.draft(json.dumps([entry(PEER)], separators=(',', ':')))
        scan('repair-draft')
        ui.logged_click(driver.SAVE, 'repair-peer', 'saved-disabled')
        require(saved(order, [HEALTHY], False) == ids, 'healthy-entry-changed-on-repair')
        enable(PEER)
        remaining = order
    else:
        reveal('删除 ' + PEER)
        ui.click_settled('删除 ' + PEER)
        ui.find('确认删除', action=True)
        scan('delete-confirmation')
        ui.logged_click('确认删除', 'remove-peer', 'removed')
        ui.absent(PEER + ' · 已启用')
        remaining = [HEALTHY]
    wanted = {name: ids[name] for name in remaining}
    require(saved(remaining, remaining, False) == wanted, 'peer-edit-altered-healthy-entry')
    rows('awaiting-restart', remaining, False)
    pending = call('healthy-before-explicit-restart')
    require(pending['host'] == first['host'] and pending['children'] == first['children']
            and pending['session'] == first['session'] and failed_exits() == failures, 'implicit-restart')
    a, b = first['calls'][0], pending['calls'][0]
    require(a['ordinal'] == 1 and b['ordinal'] == 2 and a['requestDigest'] != b['requestDigest']
            and a['id'] != b['id'] and pending['executions'] == 2, 'old-call-reused')
    result['phase'] = 'restart'
    ui.stop_engine(first['host'], root, restart=True, note_results=2)
    host.release(root)
    engine_state(False)
    ui.mcp()
    rows('after-explicit-restart', remaining, False)
    require(saved(remaining, remaining, False) == wanted, 'restart-changed-saved-entries')
    final = call('healthy-after-explicit-restart', repaired=repair)
    require(final['host']['pid'] != first['host']['pid'] and failed_exits() == failures
            and final['executions'] == len(remaining) and all(c['ordinal'] == 1 for c in final['calls'])
            and all(driver.process_gone(c) for c in first['children']), 'restart-generation-mismatch')
    ui.stop_engine(final['host'], root, note_results=len(remaining))
    host.release(root)
    ui.finish()
