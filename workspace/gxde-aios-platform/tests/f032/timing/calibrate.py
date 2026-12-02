#!/usr/bin/python3
"""Calibrate the X clock, not the desktop product. An unmapped endpoint is not a map history."""
from contextlib import ExitStack
from pathlib import Path
import json
import os
import select
import subprocess as sp


def require(ok, why):
    if not ok:
        raise AssertionError(why)


def child(stack, *args):
    p = sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0)
    def close():
        p.stdin.close()
        try:
            p.wait(2)
        except sp.TimeoutExpired:
            p.kill(); p.wait(2)
        p.stdout.close()
    stack.callback(close)
    return p


def read(p):
    require(select.select([p.stdout], [], [], 3)[0], 'calibration peer timed out')
    line = p.stdout.readline(4096)
    require(line.endswith(b'\n'), f'incomplete calibration record from {p.args}: {line!r} (exit={p.poll()})')
    return json.loads(line)


def command(p, text):
    p.stdin.write((text+'\n').encode()); p.stdin.flush()
    return read(p)


def trial(case):
    journal = case != 'visible-timing'
    with ExitStack() as stack:
        panel = child(stack, '/w5/desktop', 'panel'); source = child(stack, '/w5/drag', 'source')
        app, src = read(panel), read(source)
        require(app['state']==src['state']==0 and app['xid']!=src['xid'], 'expected two distinct unmapped calibration windows')
        clock = child(stack, '/w5/clock', str(panel.pid), str(source.pid), *(['--journal'] if journal else []))
        require(read(clock)=={'e':'ready'}, 'observer was not armed')
        require(command(source,'claim')['xid']==src['xid'], 'wrong private selection owner')
        if journal:
            owner=read(clock); require(owner['e']=='owner' and owner['xid']==src['xid'], 'XFixes owner event missing')
        # This peer has a distinct X client/PID. Its flash must never count as a panel map.
        require(command(source,'flash')['state']==0, 'decoy remained mapped')
        final=command(panel, {'never-mapped':'state','flash-hidden':'flash','visible-timing':'show'}[case])
        if journal:
            require(final['state']==0, 'control endpoint must be hidden in both negative and positive history cases')
            fence=command(clock,'release'); require(fence['e']=='releaseFence', 'empty-button fence missing')
            event=command(clock,'end'); require(event['e']=='journal' and event['unknownOverrideMaps']==0, 'incomplete map journal')
            require(event['xdndServerMs']==owner['serverMs'] and ((fence['serverMs']-owner['serverMs'])&0xffffffff)==fence['elapsedMs'], 'timestamp domains disagree')
            history=event['maps']; span=(event['endServerMs']-owner['serverMs'])&0xffffffff
            if case=='never-mapped':
                require(not history, 'recorded a nonexistent panel mapping')
            else:
                require(len(history)==1 and history[0]['xid']==app['xid'] and history[0]['unmapped'] is True, 'lost the flash or attributed a different client')
                require(0<=history[0]['lowerMs']<=history[0]['upperMs']<=span, 'invalid transient map time bracket')
        else:
            require(final['state']==2, 'visible positive control not mapped')
            event=command(clock,str(app['xid'])); require(event['e']=='measured' and event['panelXid']==app['xid'] and 0<=event['lowerMs']<=event['upperMs']<=8000, 'visible map timing regressed')
        require(event['desktopPid']==panel.pid and event['sourcePid']==source.pid and event['ownerXid']==src['xid'] and clock.wait(2)==0, 'receipt not tied to the two live peers')
        return {'case':case,'panelFinalState':final['state'],'observation':event}


if __name__=='__main__':
    require(os.environ.get('F032_CASE')=='calibration', 'not an observer calibration session')
    record={'scope':'isolated Xvfb; instrumentation calibration only, no desktop product or real drag','cases':[],'passed':False}
    try:
        for name in ('never-mapped','flash-hidden','visible-timing'):
            record['cases'].append(trial(name))
        record['passed']=True
    finally:
        Path('/evidence/result.json').write_text(json.dumps(record,indent=2)+'\n')
        print('F032 clock calibration:', [(c['case'],c['panelFinalState']) for c in record['cases']], 'passed=',record['passed'],flush=True)
