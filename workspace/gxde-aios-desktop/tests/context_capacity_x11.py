#!/usr/bin/env python3
"""Read the shipping Qt chat's capacity labels against an independent native Host."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
from urllib.parse import urlsplit

from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require, stop


PREFIXES = ("上次请求：", "下次选用：", "提供方报告的输入：", "上下文上限：", "下次输入估算：")


def capture(ui, case, receipt, evidence, area):
    from PIL import ImageGrab
    provider, model = receipt['provider'], receipt['model']
    used, limit = receipt['reportedTokens'], receipt['declaredWindow']
    estimated = receipt.get('projectedTokens')
    require(isinstance(used, int) and used > 0, 'Missing independent measured input')
    actual_route = PREFIXES[0] + provider + ' / ' + model
    reported = PREFIXES[2] + str(used) + ' token'
    following = receipt.get('nextProvider')
    next_route = (PREFIXES[1] + following + ' / ' + model + '（不是上次请求）'
                  if following and following != provider else None)
    projected = PREFIXES[4] + str(estimated) + ' token（非实际用量）' if estimated is not None else None
    def matched():
        rows = {(n.text or n.name): n for n in ui.nodes() if (n.text or n.name).startswith(PREFIXES)}
        if actual_route not in rows or reported not in rows or (projected and projected not in rows):
            return None
        if next_route and next_route not in rows:
            return None
        capacity = [label for label in rows if label.startswith(PREFIXES[3])]
        if len(capacity) != 1:
            return None
        label = capacity[0]
        if limit is None:
            if label != '上下文上限：未知':
                return None
        elif not re.fullmatch(r'上下文上限：' + str(limit) + r' token（模型(?:配置|目录)声明） · 上次输入占 .+', label):
            return None
        return rows
    try:
        rows = ui.wait(case + ' actual route/usage/capacity', matched, timeout=9)
    except AssertionError:
        visible = {n.text or n.name for n in ui.nodes() if (n.text or n.name).startswith(PREFIXES)}
        raise AssertionError(f'{case}: visible capacity labels {sorted(visible)}; expected {receipt}') from None
    limit_label = next(s for s in rows if s.startswith(PREFIXES[3]))
    if limit is None:
        require(not any('%' in s or '％' in s for s in rows), 'Undisclosed route showed a percentage')
    else:
        require(limit > 0 and limit == receipt['requestWindow'], 'Known fixture did not agree with the actual request')
        ratio = Decimal(used) * 100 / Decimal(limit)
        if ratio < Decimal('.01'):
            require(limit_label.endswith('低于 0.01%'), 'Small, nonzero occupancy was reported as zero')
        else:
            match = re.search(r' ([0-9.]+)%$', limit_label)
            require(match and abs(Decimal(match[1]) - ratio) <= Decimal('.005'), 'Rendered percentage disagrees with reported input')
    require({s for s in rows if s.startswith(PREFIXES[0])} == {actual_route}, 'Ambiguous last request label')
    require({s for s in rows if s.startswith(PREFIXES[1])} == ({next_route} if next_route else set()),
            'An unrelated selection was shown as a used or selected route')
    rects = [n.rect for n in rows.values()]
    left, top = min(x for x,y,w,h in rects), min(y for x,y,w,h in rects)
    right, bottom = max(x+w for x,y,w,h in rects), max(y+h for x,y,w,h in rects)
    x0, y0, x1, y1 = area
    require(x0 <= left < right <= x1 and y0 <= top < bottom <= y1 and bottom-top < 300,
            'Refusing screenshot outside the capacity labels of the test window')
    crop = ImageGrab.grab(bbox=(left, top, right, bottom), xdisplay=os.environ['DISPLAY']).convert('RGB')
    for x,y,w,h in rects:
        lo, hi = crop.crop((x-left,y-top,x+w-left,y+h-top)).convert('L').getextrema()
        require(hi-lo >= 32, 'An accessible capacity label had no visible text contrast')
    file = evidence / (case + '.png'); crop.save(file)
    return {'case': case, 'host': receipt, 'labels': sorted(rows, key=lambda r: rows[r].rect[1]),
            'image': file.name, 'crop': [left, top, right, bottom], 'sha256': hashlib.sha256(file.read_bytes()).hexdigest()}


def observe(args, root):
    require(Path.cwd() == root and Path(os.environ['HOME']).parent == root and root.stat().st_mode & 0o077 == 0,
            'A disposable private HOME is required')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ and
            os.readlink('/proc/self/ns/net') != os.environ['GXDE_CAPACITY_OUTER_NET'] and
            os.readlink('/proc/self/ns/pid') != os.environ['GXDE_CAPACITY_OUTER_PID'] and
            {r['ifname'] for r in json.loads(sp.check_output(['ip','-j','link','show']))} == {'lo'},
            'Refusing inherited display, network or PID namespace')
    result = {'status': 'failed', 'stages': [], 'scope': 'Production Qt/XCB on private Xvfb/Openbox, stock DSH and isolated loopback receivers'}
    stage = 'host-startup'
    try:
        with ExitStack() as stack:
            host_root = root / 'host'; host_root.mkdir(mode=0o700)
            environ = dict(os.environ, HOME=str(host_root), USERPROFILE=str(host_root), DSH_HOME=str(host_root/'dsh'),
                           DSH_AGENTS_HOME=str(host_root/'agents'))
            host_err = stack.enter_context((root/'host.stderr').open('w'))
            host = sp.Popen([args.node, Path(__file__).with_name('context_capacity_host.mjs'), host_root],
                            stdin=sp.PIPE, stdout=sp.PIPE, stderr=host_err, cwd=host_root, env=environ)
            def finish_host():
                try:
                    if host.poll() is None:
                        host.stdin.write(b'quit\n'); host.stdin.flush(); host.wait(timeout=5)
                except (BrokenPipeError, sp.TimeoutExpired):
                    stop(host)
            stack.callback(finish_host)
            require(line(host.stdout.fileno(), 30) == 'READY', 'Native capacity Host did not start')
            ready = json.loads((host_root/'ready.json').read_bytes())
            endpoint = urlsplit(ready['launchUrl'])
            require(endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1' and endpoint.port and not endpoint.username,
                    'Only the private authenticated Host may be opened')
            def request(command):
                host.stdin.write((command+'\n').encode()); host.stdin.flush()
                return json.loads(line(host.stdout.fileno(), 18))
            initial = request('observe'); result['initialHost'] = initial
            require(ready['known'] != ready['unknown'] and initial['known']['provider'] != initial['unknown']['provider']
                    and initial['known']['model'] == initial['unknown']['model'] == ready['model']
                    and initial['known']['declaredWindow'] and initial['unknown']['declaredWindow'] is None
                    and initial['known']['requestWindow'] == initial['unknown']['requestWindow'] == initial['known']['declaredWindow'],
                    'Fixture does not distinguish same-name routes by declared capacity')
            stage = 'production-chat'; boot_display(stack, root)
            work = root / 'ui'; work.mkdir(mode=0o700); _private_environment(work)
            ui = _Desktop(args.app, args.app, work, {}, ready, args.artifacts); stack.callback(ui.close)
            ui.start(); result['pid'] = ui.main.pid
            xid = ui.window(ui.main.pid, 'GXDE AIOS · 桌面工作台', 12, 28, 1450, 915)
            result['chatXid'] = xid; result['desktopSha256'] = hashlib.sha256(args.app.read_bytes()).hexdigest()
            geometry = _run('xwininfo','-id',xid)
            nums = [int(re.search(r'^\s*'+re.escape(k)+r':\s*(-?\d+)', geometry, re.MULTILINE)[1])
                    for k in ('Absolute upper-left X','Absolute upper-left Y','Width','Height')]
            x,y,w,h = nums; area = (x,y,x+w,y+h)
            def select(title):
                ui.click('打开会话：'+title); ui.find('当前会话：'+title)
            for key in ('known', 'unknown'):
                stage = key; select('Capacity '+key)
                result['stages'].append(capture(ui, key, initial[key], args.artifacts, area))
            stage = 'unknown-details'
            ui.click('用量与上下文'); ui.find('收起用量与上下文')
            # The expanded details must not reintroduce the adapter execution budget as a maximum.
            seen = [n.text or n.name for n in ui.nodes()]
            require(not any('contextWindow' in s or '%' in s or '％' in s for s in seen),
                    'Unknown route leaked an unqualified execution limit/percentage in the expanded panel')
            ui.click('收起用量与上下文')
            stage = 'switch'; select('Capacity known')
            ui.click('会话模型'); ui.click('选用模型：' + ready['unknownOption'])
            pending_label = PREFIXES[1] + ready['unknownProvider'] + ' / ' + ready['model'] + '（不是上次请求）'
            ui.find(pending_label)
            ui.click('消息草稿', action=False)
            _run('xdotool', 'type', '--clearmodifiers', '--', 'Check capacity with the selected route.')
            ui.click('发送')
            def rejected_turn():
                state = request('observe')
                return state if state['known']['endCode'] == 'MODEL_SWITCH_COMPACTION_FAILED' else None
            latest = ui.wait('actual native switch rejection', rejected_turn)
            result['afterSwitchHost'] = latest
            previous, current = initial['known'], latest['known']
            require(current['nextProvider'] == ready['unknownProvider'] and
                    all(current[k] == previous[k] for k in ('provider','model','reportedTokens','requestWindow',
                                                            'headerSeq','contextSeq','usageSeq','summaries')) and
                    current['asOfSeq'] > previous['asOfSeq'] and latest['receiver'] == initial['receiver']
                    and latest['unknown'] == initial['unknown'] and latest['blockedNetworkOperations'] == 0,
                    'Rejected switch replaced the previous request/usage, dispatched to a receiver, or altered the other session')
            result['switch'] = {'source':'Qt model selector and send button', 'code':current['endCode'],
                                'targetModelRequestsDelta':0,'newSummaries':0,'previousRequestPreserved':True}
            result['stages'].append(capture(ui, 'failed-switch', latest['known'], args.artifacts, area))
            result['status'] = 'passed'
    except Exception as err:
        result['failure'] = {'stage': stage, 'type': type(err).__name__, 'check': str(err) if isinstance(err, AssertionError) else type(err).__name__}
        host_log = root/'host.stderr'
        if host_log.is_file():
            # The fixture records only its own stage and error code under this prefix.
            result['failure']['hostStage'] = [s for s in host_log.read_text(errors='replace').splitlines()
                                              if s.startswith('Capacity fixture phase:')][-1:]
        print(json.dumps(result['failure'], ensure_ascii=False), file=sys.stderr)
        raise
    finally:
        (args.artifacts/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ('app','node','artifacts'):
        parser.add_argument('--'+opt, required=True, type=Path)
    parser.add_argument('--worker', type=Path); args = parser.parse_args(); os.umask(0o077)
    args.app = args.app.resolve(strict=True); args.node = args.node.resolve(strict=True)
    if args.worker:
        observe(args, args.worker.resolve(strict=True)); return
    args.artifacts.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts.resolve()))
    print('Capacity evidence:', run, flush=True)
    with tempfile.TemporaryDirectory(prefix='gxde-cap-') as tmp:
        root = Path(tmp)
        env = {'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','QT_QUICK_CONTROLS_STYLE':'Fusion',
               'PYTHONDONTWRITEBYTECODE':'1','DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true',
               'DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+tmp+'/no-system-bus',
               'GXDE_CAPACITY_OUTER_NET':os.readlink('/proc/self/ns/net'),'GXDE_CAPACITY_OUTER_PID':os.readlink('/proc/self/ns/pid')}
        for name in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR'):
            p = root / name; p.mkdir(mode=0o700); env[name] = str(p)
        sp.run(['unshare','--user','--map-root-user','--mount','--net','--pid','--fork','--mount-proc','--kill-child=KILL',
                'sh','-ec','ip link set lo up; exec dbus-run-session -- "$@"','private-capacity',sys.executable,'-B',
                str(Path(__file__).resolve()),'--worker',tmp,'--app',str(args.app),'--node',str(args.node),'--artifacts',str(run)],
               cwd=root,env=env,check=True,timeout=108)
    print('PASS: actual Qt known/unknown usage and last-request identity after unsuccessful selection', flush=True)


if __name__ == '__main__':
    main()
