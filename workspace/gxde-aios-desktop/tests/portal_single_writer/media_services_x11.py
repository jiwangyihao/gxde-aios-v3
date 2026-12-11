#!/usr/bin/env python3
"""Observe the installed --portal factory. Change bus names, never call media operations."""
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path
import base64
import os
import re
import socket
import subprocess as sp
import sys
import tempfile
import time

import dbus
from PIL import Image, ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _CHECKED, _private_environment, _run
from attachments.verify import boot_display, line, require, stop
from portal_popup_x11 import WindowAccessibility
from portal_single_writer import desktop as w
from portal_single_writer.remove_ack_x11 import Peer

BUS = 'org.freedesktop.DBus'
NAMES = ('com.gxde.Ocr', 'com.gxde.daemon.ai.speaker', 'com.gxde.daemon.ai.translate')
WORDS = ('F126 text', 'F126 sample.png')


def until(label, fn, seconds=8):
    end = time.monotonic() + seconds
    while True:
        value = fn()
        if value:
            return value
        require(time.monotonic() < end, 'Not observed: ' + label)
        time.sleep(.06)


class PrivateBus:
    def __init__(self, stack):
        root = w.PROFILE / 'media-bus'
        root.mkdir(mode=0o700)
        self.services = root / 'services'; self.services.mkdir(mode=0o700)
        self.sentinel = root / 'unexpected-activation'
        self.address = 'unix:path=' + str(root / 'socket')
        config = root / 'bus.conf'
        # No standard service directories, system bus, or media implementation.
        config.write_text(f'''<busconfig><type>session</type><listen>{self.address}</listen><auth>EXTERNAL</auth>
<servicedir>{self.services}</servicedir><policy context="default"><allow user="*"/><allow own="*"/>
<allow send_destination="*" eavesdrop="true"/><allow receive_sender="*" eavesdrop="true"/></policy></busconfig>''')
        daemon = sp.Popen(['dbus-daemon', '--nofork', '--nopidfile', '--config-file='+str(config), '--print-address=1'],
                          stdout=sp.PIPE)
        stack.callback(stop, daemon)
        address = line(daemon.stdout.fileno(), 5)
        require(address.split(',')[0] == self.address, 'Unexpected private bus address')
        os.environ['DBUS_SESSION_BUS_ADDRESS'] = address
        self.owner = stack.enter_context(closing(dbus.bus.BusConnection(address)))
        self.registry = dbus.Interface(self.owner.get_object(BUS, '/org/freedesktop/DBus', introspect=False), BUS)
        self.trace = stack.enter_context(tempfile.TemporaryFile())
        monitor = sp.Popen(['stdbuf', '-oL', 'dbus-monitor', '--address', address, '--monitor', "type='method_call'"],
                           stdout=self.trace, stderr=sp.DEVNULL)
        stack.callback(stop, monitor)
        until('private bus monitor attached', lambda: 'member=NameLost' in self.transcript())

    def transcript(self):
        n = os.fstat(self.trace.fileno()).st_size
        require(n < 2*1024*1024, 'Private traffic observation exceeded its bound')
        return os.pread(self.trace.fileno(), n, 0).decode(errors='replace')

    def advertise_translation(self, active):
        service = self.services / (NAMES[2]+'.service')
        if active:
            service.write_text(f'[D-BUS Service]\nName={NAMES[2]}\nExec=/usr/bin/touch {self.sentinel}\n')
        else:
            service.unlink()
        self.registry.ReloadConfig()
        require((NAMES[2] in self.registry.ListActivatableNames()) == active, 'Wrong activation directory state')

    def audit(self, app_pid):
        clients = set()
        for name in self.registry.ListNames():
            if name.startswith(':'):
                if int(self.registry.GetConnectionUnixProcessID(name)) == app_pid:
                    clients.add(str(name))
        require(clients, 'No session-bus connection for the installed desktop PID')
        self.registry.GetId()  # End-of-observation barrier on the same private broker.
        barrier = f'sender={self.owner.get_unique_name()} -> destination={BUS}'
        until('monitor end barrier', lambda: any(barrier in row and 'member=GetId' in row for row in self.transcript().splitlines()))
        parts = re.split(r'(?m)^(?=method call |method return |signal |error )', self.transcript())
        calls = [p for p in parts if p.startswith('method call ')]
        members = set()
        for call in calls:
            header = call.splitlines()[0]
            target = re.search(r'\bdestination=(\S+)', header)[1]
            member = re.search(r'\bmember=(\w+)', header)[1]
            sender = re.search(r'\bsender=(\S+)', header)[1]
            require(target not in (*NAMES, self.owner.get_unique_name()), 'Media service was called while browsing')
            require(member not in ('openImage','TextToSpeech','Translate') and not
                    (member == 'StartServiceByName' and any(name in call for name in NAMES)), 'Unexpected media call or activation')
            if sender in clients and target == BUS:
                members.add(member)
        require({'ListNames', 'ListActivatableNames'} <= members, 'Desktop did not read the real bus directories')
        require(not self.sentinel.exists(), 'Browsing launched the advertised translation service')
        return {'desktopRegistryMethods': sorted(members), 'mediaCalls': 0, 'activationAttempts': 0,
                'activationSentinelAbsent': True}


def run(report):
    require(os.environ.get('W7_PORTAL_SCENE') == 'media-services' and
            Path(os.environ['HOME']) == w.PROFILE/'home' and 'DISPLAY' not in os.environ and
            'WAYLAND_DISPLAY' not in os.environ and 'DBUS_SESSION_BUS_ADDRESS' not in os.environ,
            'Only the isolated launcher may run this test')
    require(all(os.readlink('/proc/self/ns/'+ns) != os.environ['W3_OUTER_'+ns.upper()] for ns in ('user','net','mnt','pid'))
            and {n for _, n in socket.if_nameindex()} == {'lo'}, 'Refusing the host seat or network')
    locale = os.environ['W7_MEDIA_LOCALE']; zh = locale == 'zh_CN'
    title = w.TITLE if zh else 'Portal · GXDE AIOS'
    select = '选择 ' if zh else 'Select '
    expand, collapse = ('更多操作','收起操作') if zh else ('More actions','Collapse actions')
    speech, translate, ocr = ('本机朗读','模型翻译草稿','模型提字草稿') if zh else (
        'Read aloud locally','Model translation draft','Model OCR draft')
    states = ('不可用','已运行','可按需启动') if zh else ('unavailable','running','available on demand')
    fmt = '本机服务：OCR {} · 语音 {} · 翻译 {}' if zh else 'Local services: OCR {} · Speech {} · Translation {}'
    app = Path(os.environ['W3_APP']).resolve(strict=True)
    require((app.parent.parent/'libexec/gxde-aios/host/gxde-host-runtime.json').is_file(), 'An installed Desktop with its host is required')
    report.update(elfSha256=w.digest(app.read_bytes()), locale=locale, states=[])
    (w.OUTPUT/'snapshots').mkdir(mode=0o700)
    with ExitStack() as stack:
        bus = PrivateBus(stack)
        boot_display(stack, w.PROFILE/'x11', isolated_socket_dir=True)
        _private_environment(w.PROFILE)
        require(set(NAMES).isdisjoint(bus.registry.ListNames()) and set(NAMES).isdisjoint(bus.registry.ListActivatableNames()),
                'Expected three absent optional names')
        children = w.Children(report); stack.callback(children.cleanup)
        host = w.Host(children, 'present', 1); stack.callback(host.close)
        peer = stack.enter_context(closing(Peer(host)))
        png = BytesIO(); Image.new('RGB',(20,12),'teal').save(png,format='PNG')
        staged = peer.request({'op':'stage','expectedRevision':0,'items':[
            {'kind':'text','name':WORDS[0],'text':'F126 local service observation.'},
            {'kind':'image','name':WORDS[1],'mediaType':'image/png','data':base64.b64encode(png.getvalue()).decode()}]})
        require(staged['revision'] == 1 and len(staged['items']) == 2, 'Real staging failed')
        original_storage = w.business_storage()
        env = dict(os.environ, LANG=locale+'.UTF-8', LC_ALL=locale+'.UTF-8', LANGUAGE=locale)
        desktop = children.start([app,'--portal'], env=dict(env,GXDE_DSH_LAUNCH_URL=host.launch_url))
        def owned_window():
            ids = sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(desktop.pid),'--name','^'+re.escape(title)],
                         capture_output=True,timeout=3).stdout.split()
            require(len(ids) <= 1 and desktop.poll() is None, 'Unexpected Portal owner')
            return int(ids[0]) if ids else None
        xid = until('installed Portal', owned_window)
        require(Path('/proc',str(desktop.pid),'exe').samefile(app), 'Wrong executable')
        _run('xdotool','windowactivate','--sync',xid,'mousemove','--window',xid,12,12)
        access = stack.enter_context(closing(WindowAccessibility()))
        def nodes(role=None):
            return [n for n in access.in_window(desktop.pid,title,role=role) if n.visible]
        def find(name, role):
            return until(name, lambda: next((n for n in nodes(role) if n.name == name),None))
        def click(node):
            require(node.enabled and int(_run('xdotool','getactivewindow')) == xid, 'Not an enabled owned control')
            x,y,width,height = node.rect
            _run('xdotool','mousemove',x+width//2,y+height//2,'click',1)
        def choose(index):
            for i, name in enumerate(WORDS):
                check = find(select+name,'check box'); wanted = i == index
                if bool(check.states & _CHECKED) != wanted:
                    click(check)
                    until('selected '+name, lambda: bool(find(select+name,'check box').states & _CHECKED) == wanted)
        def toggle(name):
            click(find(name, 'check box'))
        def observe(phase, kind, values):
            expected = fmt.format(*(states[i] for i in values))
            label = find(expected,'label')
            wanted = {translate, speech if kind == 'text' else ocr}
            buttons = {n.name:n for n in nodes('push button')}
            require(wanted <= buttons.keys() and all(buttons[name].enabled for name in wanted), 'Applicable alternative disabled')
            require((ocr if kind == 'text' else speech) not in buttons, 'Alternative belongs to the wrong source')
            require(find(collapse,'check box').states & _CHECKED, 'Drawer unexpectedly collapsed')
            pos = dict(s.split('=',1) for s in _run('xdotool','getwindowgeometry','--shell',xid).splitlines())
            x,y,ww,hh = (int(pos[k]) for k in ('X','Y','WIDTH','HEIGHT'))
            bounds = [label.rect, *(buttons[n].rect for n in sorted(wanted))]
            require(all(x <= a < a+w0 <= x+ww and y <= b < b+h0 <= y+hh for a,b,w0,h0 in bounds),
                    'Status or action is clipped outside the mapped Portal')
            if phase.endswith('absent') or phase == 'mixed':
                with ImageGrab.grab(xdisplay=os.environ['DISPLAY'],bbox=(x,y,x+ww,y+hh)) as img:
                    img.save(w.OUTPUT/(phase+'.png'))
            report['states'].append({'phase':phase,'selection':kind,'statusText':label.name,
                                     'enabledAlternatives':sorted(wanted),'window':[x,y,ww,hh],'rects':bounds})
        # The peer staged the inputs before launch. Qt then fetches the PNG bytes for
        # its thumbnail via POST; neither is a click on a factory action.
        preview_name = ('预览 ' if zh else 'Preview ') + WORDS[1]
        def thumbnail_rendered():
            x, y, width, height = find(preview_name, 'push button').rect
            with ImageGrab.grab(xdisplay=os.environ['DISPLAY'], bbox=(x,y,x+width,y+height)) as sample:
                return (0,128,128) in sample.convert('RGB').getdata()
        until('verified PNG painted in its own row', thumbnail_rendered)
        setup = host.observe('before-browsing')
        choose(0)
        require(not any(n.name.startswith(fmt.split('{')[0]) for n in nodes('label')), 'Collapsed drawer leaked status')
        toggle(expand); observe('text-absent','text',(0,0,0))
        choose(1); observe('image-absent','image',(0,0,0))
        bus.advertise_translation(True)
        require(bus.owner.request_name(NAMES[0], dbus.bus.NAME_FLAG_DO_NOT_QUEUE) == dbus.bus.REQUEST_NAME_REPLY_PRIMARY_OWNER,
                'Fixture failed to own OCR')
        observe('mixed','image',(1,0,2))
        bus.owner.request_name(NAMES[1],dbus.bus.NAME_FLAG_DO_NOT_QUEUE)
        observe('speech-owned','image',(1,1,2))
        bus.owner.request_name(NAMES[2],dbus.bus.NAME_FLAG_DO_NOT_QUEUE)
        choose(0); observe('all-owned','text',(1,1,1))
        bus.owner.release_name(NAMES[2]); observe('owner-released','text',(1,1,2))
        toggle(collapse); find(expand,'check box')
        require(not any(n.name.startswith(fmt.split('{')[0]) for n in nodes('label')), 'Status remained after closing drawer')
        bus.advertise_translation(False)
        bus.owner.release_name(NAMES[0]); bus.owner.release_name(NAMES[1])
        toggle(expand); observe('reopened-absent','text',(0,0,0))
        require(set(NAMES).isdisjoint(bus.registry.ListNames()) and set(NAMES).isdisjoint(bus.registry.ListActivatableNames()),
                'Names not restored to absent')
        toggle(collapse); find(expand,'check box')
        require(not any(n.name.startswith(fmt.split('{')[0]) for n in nodes('label')), 'Status remained after closing drawer')
        view = host.observe('browsing-complete')
        browsing = view['requests'][len(setup['requests']):]
        require(not any(row['path']==w.ROUTE and row['method']=='POST' for row in browsing),
                'An action was submitted to the staging route while browsing')
        require(view['snapshot'] == setup['snapshot'] == staged and w.business_storage() == original_storage,
                'Viewing service status modified the original staging data')
        require(view['modelRequests'] == 0 and not any(row['path']=='/api/session/prompt' for row in view['requests']),
                'Viewing service status prompted the host')
        report.update(bus=bus.audit(desktop.pid), modelRequests=view['modelRequests'], promptPosts=0,
                      stagingPostsWhileBrowsing=0, stagingRevision=staged['revision'])
        _run('xdotool','key','--clearmodifiers','alt+F4')
        report['desktopExit'] = children.finish(desktop,'native-portal-wm-close')
        require(report['desktopExit'] == 0,'Installed Portal did not exit normally')
        host.close(); report['hostExit'] = host.child.returncode


if __name__=='__main__':
    os.umask(0o077)
    result = {'test':'portal_media_services_x11','status':'failed','children':[]}
    try:
        run(result); result.update(status='passed',driverExit=0)
    except Exception as exc:
        result.update(driverExit=1, error=str(exc))
        raise
    finally:
        w.save(w.OUTPUT/'result.json', result)
