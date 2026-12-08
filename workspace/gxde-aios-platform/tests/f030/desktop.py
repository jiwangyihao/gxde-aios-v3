#!/usr/bin/python3
"""Test an installed desktop, never a controller-issued BeginPortal or a clipboard paste."""
import base64
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

from PIL import Image
from audit import _messages
from sandbox import BINARIES, INPUTS, EVIDENCE, SERVICE, Sandbox, process_identity, write_json
from scenarios import Participant, Scenario, PEERS, require, until, wayland_trace

APP = '/install/bin/gxde-aios-desktop'
REJECTOR = '/probe/rejector'
DECLINING = ('F030 Declining Receiver', 'org.gxde.F030.DecliningReceiver')


class DesktopSandbox(Sandbox):
    binaries = {**{k: v for k, v in BINARIES.items() if k != 'consumer'},
                'desktop': APP, 'rejector': REJECTOR, 'capture': '/lab/usr/bin/grim'}
    inputs = (INPUTS - {'/probe/consumer'}) | {APP, REJECTOR, '/probe/desktop.py', '/lab/usr/bin/grim'}


class DecliningTarget(Participant):
    def state(self):
        row = self.request(b's')
        require(row['pid'] == self.process.pid and (row['title'], row['appId']) == DECLINING
                and row['qpa'] == 'wayland', 'not the owned declining window')
        return row


def desktop_names(api, pid):
    names = set()
    for name in map(str, api.ListNames(timeout=2)):
        if not name.startswith(':'):
            continue
        try:
            if int(api.GetConnectionUnixProcessID(name, timeout=2)) == pid:
                names.add(name)
        except Exception as error:
            if getattr(error, 'get_dbus_name', lambda: '')() != 'org.freedesktop.DBus.Error.NameHasNoOwner':
                raise
    return names


def wire():
    return _messages(EVIDENCE / 'bus.log')[0]


def portal_calls(rows):
    return [m for m in rows if m['kind'] == 'method call' and m.get('interface') == SERVICE
            and m.get('member') == 'BeginPortal']


def original_grant(owner, callers):
    rows = wire()
    calls = portal_calls(rows)
    require(len(calls) <= 1, 'multiple or unrelated BeginPortal calls')
    if not calls:
        return None
    call, = calls
    require(call['sender'] in callers and call['destination'] == owner
            and call['path'] == '/org/gxde/Portal' and call['argumentTypes'] == ['int32'] * 4,
            'BeginPortal did not come from the installed desktop or target the original owner')
    replies = [m for m in rows if m['kind'] in ('method return', 'error') and
               m['destination'] == call['sender'] and m.get('reply_serial') == call['serial']]
    if not replies or not replies[0]['arguments'] and replies[0]['kind'] == 'method return':
        return None
    require(len(replies) == 1, 'ambiguous BeginPortal reply')
    reply, = replies
    require(reply['kind'] == 'method return' and reply['sender'] == owner
            and reply['argumentTypes'] == ['boolean'] and reply['arguments'] == [True],
            f"BeginPortal not granted at owner {owner}: {reply.get('error_name') or reply['arguments']}")
    return {'sender': call['sender'], 'owner': owner, 'serial': call['serial'], 'replySerial': reply['reply_serial'],
            'callLine': call['line'], 'replyLine': reply['line'], 'arguments': call['arguments'], 'granted': True}


def inside(rect, point):
    x, y = point
    return rect['x'] <= x < rect['x'] + rect['width'] and rect['y'] <= y < rect['y'] + rect['height']


def clear_point(tile, obstacles):
    # Pick from visible cells of the actual compositor rectangles, not assumed window positions.
    axes = []
    for axis, extent in (('x', 'width'), ('y', 'height')):
        low, high = tile[axis], tile[axis] + tile[extent]
        cuts = sorted({low, high} | {v for r in obstacles for v in (r[axis], r[axis]+r[extent]) if low < v < high})
        axes.append([(a, b) for a, b in zip(cuts, cuts[1:]) if b-a >= 6])
    cells = []
    for x0, x1 in axes[0]:
        for y0, y1 in axes[1]:
            point = ((x0+x1)//2, (y0+y1)//2)
            if not any(inside(rect, point) for rect in obstacles):
                cells.append(((x1-x0)*(y1-y0), point))
    require(cells, 'no unobstructed point in the requested compositor rectangle')
    return max(cells)[1]


def compositor_frame(name):
    path = EVIDENCE / name
    subprocess.run(['/lab/usr/bin/grim', str(path)], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, timeout=5, check=True)
    with Image.open(path) as frame:
        require(frame.size == (1280, 720), 'unexpected output dimensions')
        return frame.convert('RGB')


def same_paint(rgb, reference):
    # A black dimming layer scales all three channels. Match the hue, not an
    # arbitrary near-black pixel, and compare it against the other real peer.
    value, peak = max(rgb), max(reference)
    return min(value, peak) >= 24 and all(abs(c * peak - ref * value) <= 3 * peak
                                         for c, ref in zip(rgb, reference))


def palette(frame, rect):
    x, y, w, h = (rect[k] for k in ('x', 'y', 'width', 'height'))
    require(w > 0 and h > 0 and 0 <= x <= frame.width-w and 0 <= y <= frame.height-h,
            'peer rectangle outside private output')
    return frame.crop((x, y, x+w, y+h)).getcolors(w*h)


def source_stroke(frame, rect, cover, distance):
    # Native window bounds need not include another client's decorations. Use
    # a visible blue stroke in the captured output, not the centre of such a box.
    pixels = frame.load()
    best = None
    for y in range(rect['y']+8, rect['y']+rect['height']-8, 8):
        for x in range(rect['x']+8, rect['x']+rect['width']-8, 8):
            for dx, dy in ((distance, 0), (0, distance)):
                end = x+dx, y+dy
                if not inside(rect, end) or inside(cover, (x,y)) or inside(cover, end):
                    continue
                samples = [(x+dx*i//4+ox, y+dy*i//4+oy) for i in range(5)
                           for ox,oy in ((0,0),(-5,0),(5,0),(0,-5),(0,5))]
                if not all(inside(rect, p) and same_paint(pixels[p], (35,64,92)) for p in samples):
                    continue
                # Prefer open client area with room on both sides of the stroke.
                margin = min(min(px-rect['x'], rect['x']+rect['width']-px,
                                 py-rect['y'], rect['y']+rect['height']-py,
                                 max(cover['x']-px,px-cover['x']-cover['width'],
                                     cover['y']-py,py-cover['y']-cover['height'])) for px,py in ((x,y),end))
                if best is None or margin > best[0]:
                    best = margin, (x,y), end
    require(best is not None, 'no visually identified exposed source drag path')
    return best[1:]


def pointer_on_source(peer):
    wire = peer.stderr_path.read_text(errors='replace')
    surfaces = re.findall(r'\.get_xdg_surface\(new id xdg_surface[@#]\d+, wl_surface[@#](\d+)\)', wire)
    events = re.findall(r'wl_pointer[@#]\d+\.(enter|leave)\(\d+, wl_surface[@#](\d+)', wire)
    return len(surfaces) == 1 and bool(events) and events[-1] == ('enter',surfaces[0])


def thumbnail_frame(tile, other, point, color, source_color):
    with compositor_frame('native-overview.png') as frame:
        colors = palette(frame, tile)
        others = palette(frame, other)
        actual = frame.getpixel(point)
    area = tile['width']*tile['height']
    count = sum(n for n,c in colors if same_paint(c,color))
    other_count = sum(n for n,c in others if same_paint(c,color))
    return {'captureExit': 0, 'file': 'native-overview.png',
            'sha256': hashlib.sha256((EVIDENCE/'native-overview.png').read_bytes()).hexdigest(),
            'pointRGB': actual, 'targetReferenceRGB': color, 'sourceReferenceRGB': source_color,
            'targetColorPixels': count, 'tilePixels': area, 'otherTileTargetColorPixels': other_count,
            'visuallyLocated': (2*count >= area and same_paint(actual,color) and not same_paint(actual,source_color)
                                and 20*other_count < other['width']*other['height'])}


def reopen_manual(scene, report, env, desktop):
    report['phase']='manual-forward'; proc=subprocess.run([APP,'--portal'],env=env,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8)
    report['manualEntry']={'argv':['--portal'],'exit':proc.returncode}
    require(proc.returncode==0,'manual --portal did not forward')
    def manual_window():
        windows=scene.native('ListWindows')
        return next((r for r in windows if 'GXDE AIOS' in r['title'] and ('传送门' in r['title'] or 'Portal' in r['title'])),None)
    report['manualEntry']['mapped']=until(manual_window,'no actual manual Portal after forwarding')
    report['manualEntry']['primary']=process_identity(desktop.pid,APP)
    require(report['manualEntry']['primary']['startTimeTicks']==report['desktop']['startTimeTicks'],'manual entry replaced the original desktop')

def live(sb, scene, report, accept, feedback=None):
    env = dict(sb.env, LD_LIBRARY_PATH='/sdk/lib:'+sb.env['LD_LIBRARY_PATH'],
               QML_IMPORT_PATH='/sdk/lib/qt6/qml', QT_QUICK_CONTROLS_STYLE='Gxde', WAYLAND_DEBUG='client')
    if feedback:
        from feedback_ui import access_bus, Panel
        env.update(access_bus(sb))
    desktop = sb.spawn('desktop', [APP, '--daemon'], env)
    report['desktop'] = process_identity(desktop.pid, APP)
    if feedback:
        panel = Panel(desktop)
    def subscribed():
        names = desktop_names(sb.api, desktop.pid)
        return names if any(m.get('member') == 'AddMatch' and m['sender'] in names and
                            any('DragStarted' in str(a) for a in m['arguments']) for m in wire()) else None
    callers = sb.until(subscribed, 'daemon did not subscribe to the real compositor', seconds=15)
    report['desktopBusNames'] = sorted(callers)
    def map_peer(peer, title):
        until(lambda: (s if (s:=peer.state())['visible'] and s['exposed'] else None), peer.name+': not exposed')
        def locate():
            matches=[v for v in scene.native('ListWindows') if (v['title'],v['appId']) == title]
            require(len(matches)<=1, 'ambiguous native window identity')
            return matches[0] if matches else None
        scene.frozen[peer.name] = dict(until(locate, peer.name+': no native window'), pid=peer.process.pid)
        return peer

    # Map sequentially: the compositor places a new toplevel relative to the preceding one.
    source = map_peer(Participant(scene, 'source', ['/probe/peer', 'source'], dict(scene.env, F030_TEXT=scene.text)), PEERS['source'])
    target_name = PEERS['target'] if accept else DECLINING
    target_args = ['/probe/peer', 'native-target'] if accept else [REJECTOR]
    target = map_peer((Participant if accept else DecliningTarget)(scene, 'target', target_args, scene.env), target_name)
    report['ownedWindows'] = dict(scene.frozen)
    initial_source = source.state()
    require(initial_source['originalMime'] == 'text/plain' and base64.b64decode(initial_source['originalBytes64'],validate=True) == scene.payload,
            'actual source MIME or bytes differ from isolated source-only input')
    require(not scene.native('GetLayout') and not portal_calls(wire()), 'grid already open before gesture')
    (EVIDENCE/'source.bin').write_bytes(scene.payload)
    Participant(scene, 'pointer', ['/probe/pointer'], scene.env)
    rect, cover = scene.frozen['source'], scene.frozen['target']
    with compositor_frame('ordinary.png') as frame:
        (x,y), drag = source_stroke(frame, rect, cover, 48)
        source_color = frame.getpixel((x,y))
        target_pixels, target_color = max(palette(frame,cover))
        require(2*target_pixels >= cover['width']*cover['height'] and
                same_paint(target_color,(35,84,66) if accept else (172,83,46)) and
                not same_paint(target_color,source_color), 'two distinguishable peer paints required')
    report['ordinaryFrame']={'file':'ordinary.png','sha256':hashlib.sha256((EVIDENCE/'ordinary.png').read_bytes()).hexdigest(),
                             'press':[x,y], 'drag':drag, 'sourceRGB':source_color,'targetRGB':target_color}
    require(not scene.pointer('S')['held'], 'pointer already held')
    def unread(t):
        if accept: scene.unread(t)
        else: require(t['dropNotifications']==0, 'declining window received a drop before release')
    before = target.state(); require(before['enters']==0,'target already entered');unread(before)
    report['phase']='source-press'; scene.pointer('M',x,y)
    until(lambda: pointer_on_source(source), 'pointer not on the mapped source surface before press')
    scene.pointer('D')
    until(lambda:source.state()['presses']==1, 'original source press did not arrive')
    scene.pointer('M',*drag)
    def check_held():
        s=source.state(); require(scene.pointer('S')['held'] and s['presses']==s['starts']==1 and s['dragging'] and not s['finishes'],
                                  'original drag lost or duplicated')
    until(lambda:source.state()['starts']==1, 'source did not start QDrag')
    report['phase']='desktop-begin'; grant=sb.until(lambda: original_grant(scene.owner,callers),'no attributable desktop BeginPortal grant',seconds=8)
    check_held(); require(int(sb.api.GetConnectionUnixProcessID(grant['sender'],timeout=2)) == desktop.pid,'caller PID changed')
    report['begin'] = dict(grant,pid=desktop.pid)
    reserved=dict(zip(('x','y','width','height'),grant['arguments']))
    require(reserved['width']>0 and reserved['height']>0,'invalid desktop overlay rectangle')
    wanted=scene.frozen['target']['uuid']; other=scene.frozen['source']['uuid']; last=None; since=0
    def stable():
        nonlocal last,since
        rows=scene.native('GetLayout'); sig=scene.layout_signature(rows)
        if sig!=last:last=sig;since=time.monotonic()
        return rows if {r['uuid'] for r in rows}=={wanted,other} and time.monotonic()-since>=.2 else None
    rows=until(stable,'source and target not simultaneously shown in native layout');tile,=[r for r in rows if r['uuid']==wanted]
    require(tile['title']==target_name[0], 'selected UUID does not name the owned target')
    pt=clear_point(tile,[reserved,scene.frozen['target'],*[r for r in rows if r['uuid']!=wanted]])
    report['phase']='select-native-target'; report['selection']={'layout':rows,'target':tile,'point':pt,'outsideOrdinaryTarget':not inside(scene.frozen['target'],pt)}
    source_tile, = [r for r in rows if r['uuid'] == other]
    report['heldFrame'] = thumbnail_frame(tile, source_tile, pt, target_color, source_color)
    require(report['heldFrame']['visuallyLocated'], 'selected point is not on the displayed target thumbnail')
    before=target.state();require(before['enters']==0,'target entered before explicit thumbnail choice');unread(before);check_held()
    moved_to_target = feedback not in ('cancel', 'unconfirmed')
    if moved_to_target:
        scene.pointer('M',*pt)
        def entered():
            t=target.state();unread(t)
            if not t['enters']:return None
            require('text/plain' in t['offeredFormats'],'owned target was not offered the source format')
            return t if not accept or t['willing'] else None
        report['heldTarget']=until(entered,'target not entered at selected native thumbnail');check_held()
        require(scene.layout_signature(scene.native('GetLayout'))==scene.layout_signature(rows),'layout changed before original release')
    else:
        if feedback == 'cancel':
            report['cancelControl'] = panel.cancel()
            until(lambda: not scene.native('GetLayout'), 'user cancel left the native grid open')
            sb.barrier('PanelCancel')
            messages = wire()
            cancels = [m for m in messages if m.get('member') == 'CancelPortal' and m['kind'] == 'method call'
                       and m['sender'] == grant['sender'] and m['destination'] == scene.owner]
            require(len(cancels) == 1, 'no single desktop CancelPortal for the user action')
            call, = cancels
            replies = [m for m in messages if m['kind'] == 'method return' and m['sender'] == scene.owner and
                       m['destination'] == call['sender'] and m.get('reply_serial') == call['serial'] and not m['arguments']]
            require(len(replies) == 1, 'missing native cancellation acknowledgment before release')
            report['acknowledgedCancel'] = {'serial':call['serial'], 'callLine':call['line'], 'replyLine':replies[0]['line']}
        # Release outside every real peer, grid tile and panel; never send a second gesture.
        output = dict(x=0, y=0, width=1280, height=720)
        neutral = clear_point(output, [reserved, *rows, *scene.frozen.values()])
        scene.pointer('M', *neutral)
        report['neutralRelease'] = neutral
        report['heldTarget'] = target.state()
        require(report['heldTarget']['enters'] == 0, 'neutral path unexpectedly entered the receiver')
    check_held();unread(target.state());report['preReleaseOffsets']={k:c.stderr_path.stat().st_size for k,c in scene.clients.items()}
    report['phase']='original-release';scene.pointer('U'); until(lambda:source.state()['finishes']==1,'source did not finish original gesture')
    if accept:
        final=until(lambda:(s if (s:=target.state())['reads']==1 and (s.get('backend') or {}).get('eof') else None),'target did not read the dropped offer to EOF')
        receipt=final['backend'];actual=base64.b64decode(receipt['bytes64'],validate=True)
        require(final['enters']>=1 and final['drops']==final['reads']==final['accepts']==1 and not final['error'] and
                receipt['method']=='wl_data_offer.receive' and not receipt['error'] and receipt['mime']==final['receivedMime']=='text/plain' and
                receipt['length']==len(actual) and receipt['sha256']==hashlib.sha256(actual).hexdigest() and actual==scene.payload,
                'receiver did not read exactly one complete original text/plain payload')
        (EVIDENCE/'receiver.bin').write_bytes(actual)
    else:
        final=target.state();require(final['enters'] == int(moved_to_target) and final['dropNotifications']==0, 'unexpected receiver entry or Qt drop')
    report['afterRelease']={'source':source.state(),'target':final,'pointer':scene.pointer('S')}
    until(lambda:not scene.native('GetLayout'),'native layout did not close after the original release')
    sb.barrier('GestureEnded')
    rows,problems,_,complete=_messages(EVIDENCE/'bus.log');require(complete and not problems and len(portal_calls(rows))==1,'incomplete or repeated admission')
    signals=[m for m in rows if m['kind']=='signal' and m['sender']==scene.owner and m.get('interface')==SERVICE]
    start,=[m for m in signals if m.get('member')=='DragStarted'];end,=[m for m in signals if m.get('member')=='DragEnded']
    require(start['line']<grant['callLine']<grant['replyLine']<end['line'],'native gesture/admission order mismatch')
    dropped=[{'line':m['line'],'args':m['arguments']} for m in signals if m.get('member')=='PortalDropped'];report['ownerDropSignals']=dropped
    expected_id = wanted if moved_to_target else ''
    require(len(dropped)==1 and dropped[0]['args']==[expected_id,accept],
            'compositor selection/outcome disagrees with the independent target')
    require(report['afterRelease']['source']['presses']==report['afterRelease']['source']['starts']==1 and
            not report['afterRelease']['pointer']['held'] and scene.result['input']['gestureCount']==1,'gesture count/release not attributable')
    # No activation, paste or second Begin is used to select the native target.
    require(not any(m.get('member') in ('ActivateWindow','SelectWindow','StartServiceByName') and m['sender'] in callers and
                    (m['destination']==scene.owner or SERVICE in m['arguments']) for m in rows),'alternate routing by desktop')
    if feedback:
        reopen_manual(scene, report, env, desktop)
        report['visibleOutcome'] = panel.read_and_operate(feedback, report['manualEntry']['mapped'])
        with compositor_frame('manual-outcome.png'):
            pass
        original = source.state()
        require(original['presses'] == original['starts'] == original['finishes'] == 1 and
                original['originalBytes64'] == initial_source['originalBytes64'] and
                original['originalSha256'] == initial_source['originalSha256'] and
                base64.b64decode(original['originalBytes64'], validate=True) == scene.payload,
                'source original changed or a second drag began while the reopened panel was used')
        sb.barrier('AfterManualUse')
        require(not scene.native('GetLayout') and len(portal_calls(wire())) == 1,
                'grid reopened or gesture was resubmitted after manual use')
        report['sourceAfterManual'] = {k:original[k] for k in ('originalSha256','originalLength','starts','finishes','presses')}
    for peer in (target,source,scene.clients['pointer']): peer.stop()
    traces={name:wayland_trace(c.stderr_path) for name,c in scene.clients.items() if name in ('target','source')}
    require(all(v['complete'] for v in traces.values()),'missing native client traces')
    require(not any(e['method'] in ('set_selection','set_primary_selection') for t in traces.values() for e in t['sideEffects']),'unexpected clipboard operation')
    srcwire=source.stderr_path.read_text(errors='replace'); starts=re.findall(r'wl_data_device[@#]\d+\.start_drag\([^\n]*?,\s*(\d+)\)',srcwire)
    presses=re.findall(r'wl_pointer[@#]\d+\.button\((\d+),\s*\d+,\s*272,\s*1\)',srcwire)
    require(len(starts)==len(presses)==1 and starts==presses,'source start_drag did not bind the original press serial')
    report['sourceGestureSerial']=int(starts[0]);report['nativeWire']=traces
    tar=traces['target'];send=traces['source']['sends'];offset=report['preReleaseOffsets']['target']
    if accept:
        dr,=tar['drops'];rd,=tar['receives'];se,=send
        require(dr['offset']>=offset and rd['line']>dr['line'] and dr['offerId']==rd['id']==receipt['offerId'] and
                dr['id']==receipt['deviceId'] and rd['strings']==se['strings']==[receipt['mime']], 'unbound native transfer')
    else: require(not tar['receives'] and not send and not tar['drops'],'negative target received/sent data despite decline')
    report['delivery']=accept
    if not feedback:
        reopen_manual(scene, report, env, desktop)
    else:
        panel.close()
    report['phase']='complete'


def main():
    cases = ('desktop-accept', 'desktop-reject', 'desktop-feedback-reject', 'desktop-feedback-cancel', 'desktop-feedback-unconfirmed')
    if len(sys.argv) != 2 or sys.argv[1] not in cases: return 64
    feedback = sys.argv[1].removeprefix('desktop-feedback-') if sys.argv[1].startswith('desktop-feedback-') else None
    os.umask(0o077)
    # This is the existing success session in both cases, not a reconfigured denied session.
    sb=DesktopSandbox('deliver');scene=None
    if feedback:
        sb.inputs = sb.inputs | {'/probe/feedback_ui.py', '/probe/scene.py', '/probe/contrast_scene.py',
                                 '/lab/usr/bin/wayland-info', '/lab/usr/bin/wlrctl', '/lab/usr/bin/wtype'}
    report={'case':sys.argv[1],'passed':False,'phase':'admission','desktopElfSha256':None}
    try:
        sb.attest();sb.start_bus();sb.start_monitor();sb.start_compositors()
        report['desktopElfSha256']=sb.identity['inputs'][APP];report['busPolicySha256']=hashlib.sha256((EVIDENCE/'bus.conf').read_bytes()).hexdigest()
        os.environ['DBUS_SESSION_BUS_ADDRESS']=sb.env['DBUS_SESSION_BUS_ADDRESS']
        scene=Scenario({'mode':'deliver','participants':{},'exits':{},'commands':[],'steps':[],'lastNative':{},'cleanupErrors':[]})
        scene.attest();report['portalOwner']=scene.owner;report['compositorPid']=sb.identity['portal']['pid']
        live(sb,scene,report,sys.argv[1]=='desktop-accept',feedback);report['passed']=True
    except Exception:
        report['error']=traceback.format_exc();print(report['error'],file=sys.stderr)
    finally:
        if scene:
            scene.cleanup();report['gesture']=scene.result['input'];report['peerExits']=scene.result['exits']
            report['sceneCleanupErrors']=scene.result['cleanupErrors']
        sb.stop('desktop')
        if feedback:
            sb.stop('idle-keyboard')
            sb.stop('access')
        sb.cleanup();report['sessionCleanupErrors']=sb.run['errors']
        report['passed']=report['passed'] and not report.get('sceneCleanupErrors') and not sb.run['errors']
        write_json('desktop-result.json',report)
        sb.run.update(caseResult='desktop-result.json',passed=report['passed'],exitCode=int(not report['passed']),
                      lastCompletedStage=report['phase']);write_json('run.json',sb.run)
    return int(not report['passed'])


if __name__=='__main__':sys.exit(main())
