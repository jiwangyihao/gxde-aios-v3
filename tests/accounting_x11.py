#!/usr/bin/env python3
"""F088: real chat controls, retained settlements and a separate test-owned Platform wallet."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import select
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit

from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, require, stop


def read_line(pipe, timeout=12):
    end = time.monotonic() + timeout
    data = bytearray()
    while b'\n' not in data:
        require(select.select([pipe], [], [], max(0, end-time.monotonic()))[0], 'Private accounting Host timed out')
        chunk = os.read(pipe.fileno(), 8192)
        require(chunk and len(data)+len(chunk) <= 65536, 'Private accounting Host closed or exceeded its reply bound')
        data.extend(chunk)
    return data.decode().rstrip('\n')


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def inside(rect, area):
    x,y,w,h = rect; l,t,r,b = area
    return w > 0 and h > 0 and l <= x < x+w <= r and t <= y < y+h <= b


def capture(ui, nodes, name, area):
    from PIL import ImageGrab
    require(nodes and all(inside(n.rect, area) for n in nodes), 'Readout was outside the private chat client: '+name)
    left = min(n.rect[0] for n in nodes); top = min(n.rect[1] for n in nodes)
    right = max(n.rect[0]+n.rect[2] for n in nodes); bottom = max(n.rect[1]+n.rect[3] for n in nodes)
    require(bottom-top <= 420, 'Refusing a nonlocal readout crop')
    im = ImageGrab.grab(bbox=(left,top,right,bottom), xdisplay=os.environ['DISPLAY']).convert('RGB')
    for n in nodes:
        x,y,w,h=n.rect
        lo,hi = im.crop((x-left,y-top,x+w-left,y+h-top)).convert('L').getextrema()
        require(hi-lo >= 30, 'Accessible text did not paint visible ink: '+name)
    file=ui.artifacts/(name+'.png'); im.save(file)
    return {'labels':[n.text or n.name for n in nodes], 'crop':[left,top,right,bottom], 'image':file.name,
            'sha256':hashlib.sha256(file.read_bytes()).hexdigest()}


def token_fields(values, input_key):
    def quantity(k):
        return str(values[k])+' token' if k in values else '未报告'
    return ' · '.join(label+' '+quantity(k) for label,k in
                    [('非缓存输入',input_key),('缓存读','cacheReadTokens'),('缓存写','cacheWriteTokens'),('输出','outputTokens')])


def measure_ledger(ui, scope_id, session, key, area, enable):
    # All reads are ordinary authenticated bridge views; to grant the package the user must click explicitly.
    ui.click('启用本连接的费用扩展并查看账本' if enable else '查看当前会话费率账本')
    ui.find('GXDE 账本 · 会话 '+scope_id)
    viewport = ui.find('会话账本内容').rect
    x,y,w,h = viewport; bounds = (x,y,x+w,y+h)
    require(inside(viewport,area),'Ledger viewport is outside the owned window')
    host_metrics={r['label']:r for r in session['bridge']['view']['children'] if r['type']=='metric'}
    names=['Provider-reported request charges','Model tariff estimates']
    samples={}
    for _ in range(24):
        visible = [n for n in ui.nodes() if inside(n.rect,bounds)]
        for name in names:
            if name in samples: continue
            metric=host_metrics[name]
            header=next((n for n in visible if (n.text or n.name)==name),None)
            if header is None: continue
            value=next((n for n in sorted(visible,key=lambda n:n.rect[1]) if (n.text or n.name)==metric['value']
                        and header.rect[1]+header.rect[3]-1 <= n.rect[1] <= header.rect[1]+header.rect[3]+16),None)
            if value is None: continue
            caption=next((n for n in visible if (n.text or n.name)==metric['caption'] and
                          value.rect[1]+value.rect[3]-1 <= n.rect[1] <= value.rect[1]+value.rect[3]+16),None)
            if caption is not None:
                samples[name]=capture(ui,[header,value,caption],key+('-estimate' if name==names[1] else '-reported'),area)
        if len(samples)==len(names): break
        _run('xdotool','mousemove',x+w//2,y+h//2,'click',5); time.sleep(.07)
    require(len(samples)==len(names), 'Did not find the Host-scoped, visible fee rows: '+str(list(samples)))
    ui.key('Escape'); ui.absent('会话账本内容')
    return {'sessionId':scope_id,'metrics':samples}


def exercise(args, root):
    require(Path.cwd()==root and Path(os.environ['HOME']).parent==root and root.stat().st_mode & 0o077 == 0,
            'A new private profile is required')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ and
            os.readlink('/proc/self/ns/net')!=os.environ['GXDE_ACCOUNTING_OUTER_NET'] and
            os.readlink('/proc/self/ns/pid')!=os.environ['GXDE_ACCOUNTING_OUTER_PID'] and
            os.readlink('/proc/1/ns/pid')==os.readlink('/proc/self/ns/pid') and
            {v['ifname'] for v in json.loads(sp.check_output(['ip','-j','link','show']))}=={'lo'}, 'Not an isolated desktop')
    receipt = json.loads(args.receipt.read_bytes()); scopes=receipt['cold']['scopes']
    result={'status':'failed','scope':'Qt 6.10 XCB/software, isolated Xvfb/Openbox, stock DSH and existing GXDE account-cost bridge',
            'receiptSha256':hashlib.sha256(args.receipt.read_bytes()).hexdigest(),'sessions':{},'wallet':{}}
    stage='start-host'
    try:
        with ExitStack() as stack:
            home=root/'host'; home.mkdir(mode=0o700)
            env=dict(os.environ,HOME=str(home),USERPROFILE=str(home),DSH_HOME=str(home/'dsh'),DSH_AGENTS_HOME=str(home/'agents'))
            host=sp.Popen([args.node,Path(__file__).with_name('accounting_host.mjs'),home,args.receipt],cwd=home,env=env,
                          stdin=sp.PIPE,stdout=sp.PIPE,bufsize=0,stderr=stack.enter_context((root/'host.log').open('wb')))
            def close():
                try:
                    if host.poll() is None: host.stdin.write(b'quit\n'); host.wait(timeout=6)
                except (BrokenPipeError,sp.TimeoutExpired): stop(host)
            stack.callback(close)
            require(read_line(host.stdout,28)=='READY','Invalid accounting Host readiness')
            ready=json.loads((home/'ready.json').read_bytes()); url=urlsplit(ready['launchUrl'])
            require(url.scheme=='http' and url.hostname=='127.0.0.1' and url.port and not url.username,'Refusing a non-fixture Host')
            def observe():
                host.stdin.write(b'observe\n'); value=json.loads(read_line(host.stdout));
                require(value['inferenceRequests']==0 and value['wire']['blockedNetworkOperations']==0 and
                        value['wire']['unexpectedUpstreamCalls']==0,'Display caused an unplanned upstream operation')
                return value
            before=observe(); write_json(args.artifacts/'host-before.json',before)
            require(before['walletQueries']==0 and before['provenance']['ledgerBytesUnchanged'],'Fixture initialized with side effects')
            for k in ('a','b','empty'):
                require(ready['sessions'][k]['id']==scopes[k]['scope']['sessionId'] and
                        before['sessions'][k]['summary']==scopes[k]['summary'],'Historical session identity or totals changed')
            stage='start-chat'; boot_display(stack,root); work=root/'ui';work.mkdir(mode=0o700);_private_environment(work)
            ui=_Desktop(args.app,args.app,work,{},ready,args.artifacts);stack.callback(ui.close);ui.start()
            xid=ui.window(ui.main.pid,'GXDE AIOS · 桌面工作台',12,25,1450,920); geometry=_run('xwininfo','-id',xid)
            x,y,w,h=[int(re.search(r'^\s*'+re.escape(k)+r':\s*(-?\d+)',geometry,re.M)[1]) for k in
                     ('Absolute upper-left X','Absolute upper-left Y','Width','Height')]; area=(x,y,x+w,y+h)
            result.update(pid=ui.main.pid,chatXid=xid,desktopSha256=hashlib.sha256(args.app.read_bytes()).hexdigest())
            for i,key in enumerate(('b','a')):
                stage=key+'-usage'; s=before['sessions'][key]; last=scopes[key]['rows'][-1]
                ui.click('打开会话：'+s['title']); ui.find('当前会话：'+s['title']); ui.click('用量与上下文')
                source=ui.find('最近一次结算 · 宿主事件 #'+str(last['native']['seq'])+' · '+last['native']['provider']+' / '+last['model'])
                counts=ui.find('本次请求：'+token_fields(last['usage'],'inputTokens'))
                cumulative={k:v for k,v in s['projection']['tokenUsage'].items() if v>0}
                sums=ui.find('会话累计（DSH 计数）：'+token_fields(cumulative,'uncachedInputTokens'))
                usage=capture(ui,[source,counts,sums],key+'-usage',area)
                limit=ui.find('上下文上限：未知')
                require('%' not in (limit.text or limit.name), 'Invented context percentage')
                result['sessions'][key]={'usage':usage,'limit':limit.text or limit.name,'settlementId':last['id']}
                ui.click('收起用量与上下文'); stage=key+'-money'; ui.click('费用与余额')
                missing=[ui.find('单请求费用（最近结算）：未报告'),ui.find('整会话费用（宿主投影）：未报告')]
                result['sessions'][key]['nativeMoney']=capture(ui,missing,key+'-fees',area)
                result['sessions'][key]['ledger']=measure_ledger(ui,s['id'],s,key,area,i==0)
            stage='explicit-wallet'; ui.click('费用与余额');ui.click('账号余额');ui.find('未查询；打开展示面板不会查询余额。')
            not_requested=observe(); require(not_requested['walletQueries']==0 and not_requested['wire']['accountGetBalance']==0,
                                             'Opening usage, a ledger or the wallet tab triggered a balance query')
            require(not_requested['wire']['bridgeViews']-not_requested['wire']['observerBridgeViews']>=2,'No independent Qt ledger reads')
            ui.click('查询登录账号余额'); wallets=before['wallet']['expected']; rows=[]
            try:
                def completed_wallet():
                    return next(((n.text or n.name) for n in ui.nodes() if
                                 (n.text or n.name).startswith(('钱包快照 · 查询时间：','宿主未能提供余额','宿主未登录'))), None)
                state=ui.wait('wallet response through actual Qt controls', completed_wallet, timeout=8)
                require(state.startswith('钱包快照'), 'Explicit wallet query: '+state)
                for label,items in [('充值钱包：',wallets['value']),('奖励钱包：',wallets['bonusWallets'])]:
                    for money in items: rows.append(ui.find(label+money['balance']+' '+money['currency']))
            except AssertionError:
                snapshot=observe()
                result['wallet']['diagnostic']={'wire': snapshot['wire'], 'received': snapshot['walletQueries'],
                    'wallet': snapshot['wallet'], 'labels': [n.text or n.name for n in ui.nodes()
                    if any(s in (n.text or n.name) for s in ('钱包','余额','未查询','未登录','查询时间'))]}
                raise
            result['wallet']['success']=capture(ui,rows,'wallet-success',area)
            got=observe(); require(got['walletQueries']==got['wallet']['authenticatedQueries']==1 and
                                   got['wallet']['responses'][-1]['value']==wallets, 'Visible wallet does not have a real authenticated source')
            stage='refused-refresh';host.stdin.write(b'deny-wallet\n');require(read_line(host.stdout)=='OK','Could not schedule local provider refusal')
            ui.click('查询登录账号余额'); unknown=ui.find('宿主未能提供余额；金额未知，未沿用旧快照。')
            require(not any((n.text or n.name).startswith(('充值钱包：','奖励钱包：')) for n in ui.nodes()),'A failed query retained old monetary values')
            result['wallet']['refusal']=capture(ui,[unknown],'wallet-refused',area);ui.key('Escape')
            final=observe();write_json(args.artifacts/'host-after.json',final)
            require(final['walletQueries']==final['wire']['accountGetBalance']==2 and final['wallet']['deniedQueries']==1 and
                    final['wallet']['invalidClientHeaders']==final['wallet']['responseDecodeFailures']==0 and
                    final['wallet']['responses'][-1]['value']=={'status':'failed'} and final['sessions']==before['sessions'] and
                    final['provenance']['ledgerBytesUnchanged'],'Refusal, ownership or ledger invariants did not hold')
            result.update(status='passed',inferenceRequests=0,walletQueriesBeforeClick=0,walletQueries=2,
                          confirmedWalletReads=1,refusedWalletReads=1,ledgerBytesUnchanged=True)
    except Exception as e:
        result['failure']={'stage':stage,'type':type(e).__name__,'check':str(e) if isinstance(e,AssertionError) else type(e).__name__}
        log=root/'host.log'
        if log.exists(): result['failure']['hostDiagnostics']=[s for s in log.read_text(errors='replace').splitlines() if s.startswith('ACCOUNTING_HOST_FAILED')]
        print(json.dumps(result['failure'],ensure_ascii=False),file=sys.stderr);raise
    finally: write_json(args.artifacts/'result.json',result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for option in ('app','node','receipt','artifacts'): parser.add_argument('--'+option,type=Path,required=True)
    parser.add_argument('--worker',type=Path); args=parser.parse_args();os.umask(0o077)
    for key in ('app','node','receipt'): setattr(args,key,getattr(args,key).resolve(strict=True))
    if args.worker: exercise(args,args.worker.resolve(strict=True));return
    args.artifacts.mkdir(parents=True,exist_ok=True); out=Path(tempfile.mkdtemp(prefix='run-',dir=args.artifacts.resolve()))
    print('Accounting evidence:',out,flush=True)
    with tempfile.TemporaryDirectory(prefix='gxde-fees-') as temp:
        root=Path(temp);env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','QT_QUICK_CONTROLS_STYLE':'Fusion','PYTHONDONTWRITEBYTECODE':'1',
            'DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+temp+'/no-system-bus','DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true',
            'GXDE_ACCOUNTING_OUTER_NET':os.readlink('/proc/self/ns/net'),'GXDE_ACCOUNTING_OUTER_PID':os.readlink('/proc/self/ns/pid')}
        for key in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR'):
            directory=root/key;directory.mkdir(mode=0o700);env[key]=str(directory)
        sp.run(['unshare','--user','--map-root-user','--mount','--net','--pid','--fork','--mount-proc','--kill-child=KILL',
                'sh','-ec','ip link set lo up; exec dbus-run-session -- "$@"','private-accounting',sys.executable,'-B',str(Path(__file__).resolve()),
                '--app',str(args.app),'--node',str(args.node),'--receipt',str(args.receipt),'--artifacts',str(out),'--worker',temp],
               cwd=root,env=env,check=True,timeout=108)
    print('PASS: visible scoped usage, reported/estimated costs, and explicitly queried host login wallet',flush=True)


if __name__=='__main__': main()
