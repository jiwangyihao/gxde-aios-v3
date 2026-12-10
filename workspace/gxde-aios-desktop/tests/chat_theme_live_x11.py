"""Observe the installed chat shell on a private X11 display; never set a product palette."""
import argparse
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import statistics
import subprocess as sp
import sys
import tempfile
import time

from PIL import Image, ImageGrab

from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _run
from attachments.verify import boot_display, line, require, stop
from mascot_theme.verify_x11 import active_window, client_box, digest
from genuine_shell_x11 import BAR_HEIGHT, BUTTON_WIDTH, MARGINS
from chat_appearance_layers import assert_opaque_fields, frame_alpha, outside_pair, picture_mix, window_fields
from todo_compact_surface import _X11, _format_info


def until(check, label, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        time.sleep(.06)
    raise AssertionError(label)


def luminance(rgb):
    c = [v / 255 for v in rgb]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in c]
    return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))


def colors(crop):
    # The title bar can be a gradient. Estimate the field on the same scanline as its ink.
    field = []
    ink = Counter()
    for y in range(crop.height):
        row = crop.crop((0, y, crop.width, y + 1)).getcolors(crop.width)
        bg = max(row, key=lambda entry: entry[0])[1]
        field.append(bg)
        ink.update({rgb: count for count, rgb in row if max(abs(a-b) for a, b in zip(rgb, bg)) >= 60})
    bg = tuple(round(statistics.median(ch)) for ch in zip(*field))
    if not ink:
        return {'background': bg, 'inkPixels': 0, 'mode': None}
    # A single outlier or cursor is not a text sample. Pick the 80th percentile of visible ink contrast.
    contrast = lambda rgb: (max(luminance(bg), luminance(rgb)) + .05) / (min(luminance(bg), luminance(rgb)) + .05)
    count, n = 0, sum(ink.values())
    for fg in sorted(ink, key=contrast):
        count += ink[fg]
        if count >= .8*n:
            break
    ratio = contrast(fg)
    mode = ('dark' if luminance(fg) > luminance(bg) else 'light') if n >= 40 and ratio >= 4.5 else None
    return {'foreground': fg, 'background': bg, 'contrast': round(ratio, 2), 'inkPixels': n, 'mode': mode}


def exercise(args, profile, stack, report):
    require(os.readlink('/proc/self/ns/net') != os.environ['MASCOT_PARENT_NET'] and
            {n for _, n in socket.if_nameindex()} == {'lo'}, 'Private network namespace required')
    require(not any(os.environ.get(k) for k in ('DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS','AT_SPI_BUS_ADDRESS')), 'Refusing an inherited desktop')
    for key, leaf in {'HOME':'home','DSH_HOME':'dsh','XDG_CONFIG_HOME':'config','XDG_DATA_HOME':'data','XDG_STATE_HOME':'state','XDG_CACHE_HOME':'cache','XDG_RUNTIME_DIR':'run'}.items():
        path = profile/leaf; path.mkdir(mode=0o700); os.environ[key] = str(path)
    os.environ.update(M9_TEST_HOME=os.environ['HOME'], QT_QPA_PLATFORM='xcb', QT_SCALE_FACTOR='1',
                      LIBGL_ALWAYS_SOFTWARE='1', QSG_INFO='1', GSETTINGS_BACKEND='keyfile',
                      MASCOT_PRIVATE_BUS='unix:path='+str(profile/'bus'))
    if args.software_scenegraph:
        os.environ['QT_QUICK_BACKEND'] = 'software'
    report['quickBackend'] = os.environ.get('QT_QUICK_BACKEND','default')
    locale = profile/'locale'; locale.mkdir()
    sp.run(['localedef','--no-archive','-i','zh_CN','-f','UTF-8',str(locale/'zh_CN.UTF-8')],check=True)
    os.environ.update(LOCPATH=str(locale), LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
    bus = sp.Popen(['dbus-daemon','--session','--nofork','--nopidfile','--address='+os.environ['MASCOT_PRIVATE_BUS'],'--print-address=1'],stdout=sp.PIPE)
    stack.callback(stop,bus); os.environ['DBUS_SESSION_BUS_ADDRESS'] = line(bus.stdout.fileno(),5)
    require(os.environ['DBUS_SESSION_BUS_ADDRESS'].split(',')[0] == os.environ['MASCOT_PRIVATE_BUS'], 'Wrong session bus')
    # A readable background in our own GSettings store lets the real backend decide on blur.
    paper = profile/'background.ppm'
    paper.write_bytes(b'P6\n2 1\n255\n' + bytes.fromhex('4060808090a0'))
    for key in ('picture-uri', 'picture-uri-dark'):
        _run('gsettings', 'set', 'org.gnome.desktop.background', key, paper.as_uri())
    boot_display(stack,profile,isolated_socket_dir=True)
    _private_environment(profile)
    native = stack.enter_context(_X11())
    if args.kwin:
        (profile/'config/kwinrc').write_text('[Compositing]\nEnabled=true\nBackend=OpenGL\nOpenGLIsUnsafe=false\n[Plugins]\nblurEnabled=true\ncontrastEnabled=false\n')
        lib = args.kwin/'usr/lib/x86_64-linux-gnu'
        env = dict(os.environ, LD_LIBRARY_PATH=str(lib), QT_PLUGIN_PATH=str(lib/'qt6/plugins'), XDG_DATA_DIRS=str(args.kwin/'usr/share')+':/usr/share', LIBGL_ALWAYS_SOFTWARE='1', KWIN_COMPOSE='O2', KWIN_X11_NO_SYNC_TO_VBLANK='1')
        log = stack.enter_context((args.artifacts/'kwin.log').open('xb'))
        comp = sp.Popen([args.kwin/'usr/bin/kwin_x11','--replace'],env=env,stdout=log,stderr=sp.STDOUT); stack.callback(stop,comp)
        until(lambda: native.owner()[1], 'KWin did not acquire the compositing selection', 10)
        blur = '_KDE_NET_WM_BLUR_BEHIND_REGION'
        def advertises_blur():
            require(comp.poll() is None, 'KWin exited before advertising blur')
            props = _run('xprop', '-root', '_NET_SUPPORTED', blur).splitlines()
            return any(line.startswith(blur+'(') or
                       (line.startswith('_NET_SUPPORTED(') and blur in line.partition('=')[2].strip().split(', '))
                       for line in props)
        until(advertises_blur, 'KWin did not advertise its blur protocol', 10)
        report['kwinAdvertisedBlur'] = True
    report['compositorOwner'] = native.owner()[1]
    require(bool(report['compositorOwner']) == bool(args.kwin), 'Wrong compositing state')
    provider = sp.Popen([sys.executable,'-B',str(Path(__file__).parent/'mascot_theme/appearance_source.py')],stdin=sp.PIPE,stdout=sp.PIPE); stack.callback(stop, provider)
    require(line(provider.stdout.fileno(),5) == 'ready', 'Private appearance source not ready')
    a11y = _Accessibility(); stack.callback(a11y.close)
    log = stack.enter_context((args.artifacts/'desktop.log').open('xb'))
    app = args.app.resolve(strict=True)
    margins = MARGINS if args.kwin else (0,0,0,0)
    left, top, right, bottom = margins
    report['generations'] = []
    def start_chat():
        p = sp.Popen([app,'--chat'],stdin=sp.DEVNULL,stdout=log,stderr=sp.STDOUT); stack.callback(stop,p)
        win = until(lambda: active_window(p.pid), 'No mapped chat owned by the installed process')
        require(Path(f'/proc/{p.pid}/exe').samefile(app), 'Wrong executable')
        mapped = {Path(line.split(maxsplit=5)[5]) for line in Path(f'/proc/{p.pid}/maps').read_text().splitlines()
                  if len(line.split(maxsplit=5)) == 6 and line.split(maxsplit=5)[5].startswith('/')}
        qml_root = Path(os.environ['QML_IMPORT_PATH'].split(os.pathsep)[0])
        module = qml_root/'QtQuick/Controls/Gxde'
        required = [(module/name).resolve(strict=True) for name in ('libgxde_style_plugin.so','libgxde_style_pluginplugin.so')]
        bernese = next((Path(folder)/'libgxde-bernese-qt6.so.0' for folder in os.environ['LD_LIBRARY_PATH'].split(os.pathsep)
                        if (Path(folder)/'libgxde-bernese-qt6.so.0').is_file()), None)
        require(bernese is not None, 'Pinned Bernese library not present in the test runtime')
        required.append(bernese.resolve(strict=True))
        qt = [lib for lib in mapped if lib.name.startswith('libQt6Core.so.')]
        require(set(required) <= mapped and len(qt)==1, 'Pinned GXTK7/Bernese/Qt not mapped: '+str(set(required)-mapped))
        report['generations'].append({'pid':p.pid, 'xid':win, 'libraries':{str(lib):digest(lib) for lib in required+qt}})
        number = int(win,16)
        fmt = _format_info(native.render.XRenderFindVisualFormat(native.display,native.attributes(number).visual))
        return p,win,number,fmt
    proc,xid,window_id,visual = start_chat()
    report.update(pid=proc.pid, xid=xid, appSha256=digest(app))
    sample = 'Native theme sample HHH 888'
    def control(names, role=None):
        def find():
            hits = [n for n in a11y.nodes(proc.pid, role=role) if n.visible and n.name in names]
            return hits[0] if len(hits)==1 else None
        return until(find,'No unique visible '+repr(names))
    def click(n):
        require(n.enabled and active_window(proc.pid), 'Control not active')
        x,y,w,h = n.rect; _run('xdotool','mousemove',x+w//2,y+h//2,'click','1')
    def key(*keys): _run('xdotool','key','--clearmodifiers',*keys)
    def main_menu():
        require(active_window(proc.pid)==xid,'Not the active main chat window')
        x0,y0,x1,_=client_box(xid)
        _run('xdotool','mousemove',x1-right-BUTTON_WIDTH*7//2,y0+top+BAR_HEIGHT//2,'click','1')
        return control({'设置窗口背景'})
    def appearance_menu():
        main_menu(); key('Down','Down','Right'); control({'更多外观设置…'})
    schemes={'system':'跟随系统','light':'浅色','dark':'深色'}
    def appearance(mode, material=True, *, select=False, switch_material=False):
        report['phase']='appearance-'+mode
        appearance_menu()
        if select:
            click(control({schemes[mode]})); until(lambda:active_window(proc.pid)==xid,'Scheme menu stayed open')
            appearance_menu()
        choices = {name:bool(control({label}).states & _CHECKED) for name,label in schemes.items()}
        require([name for name,checked in choices.items() if checked]==[mode], 'Menu selection differs from '+mode)
        click(control({'更多外观设置…'}))
        require(control({schemes[mode]},'radio button').states & _CHECKED,'Appearance dialog and menu disagree')
        material_names={'使用系统背景材质'}
        if switch_material: click(control(material_names))
        require(bool(control(material_names).states & _CHECKED)==material,'Unexpected backdrop preference')
        def material_status():
            texts={n.text or n.name for n in a11y.nodes(proc.pid) if n.visible}
            matches=[t for t in texts if t.startswith(('不透明回退','系统已接受背景材质请求'))]
            return matches[0] if len(matches)==1 else None
        status=until(material_status,'No unique material result in the dialog')
        report['choices'].append({'scheme':mode,'checked':choices,'materialWanted':material,'materialStatus':status})
        require(('回退' not in status)==bool(material and args.kwin),'Unexpected material status: '+status)
        if not material: require('已关闭' in status,'Manual material toggle was not applied')
        elif not args.kwin: require('Unsupported' in status,'Expected the actual backend to refuse blur: '+status)
        click(control({'完成'},'push button')); until(lambda:active_window(proc.pid)==xid,'Appearance did not return to chat')
    def choose(mode): appearance(mode,select=True)
    def announce(command):
        provider.stdin.write((command+'\n').encode()); provider.stdin.flush()
        require(line(provider.stdout.fileno(),3)==command,'System theme source did not dispatch '+command)
        report['notifications'].append(command)
    draft_names={'消息草稿','Message draft'}
    def enter_draft():
        draft=control(draft_names); click(draft); key('ctrl+a'); _run('xdotool','type','--clearmodifiers',sample)
        until(lambda: control(draft_names).text==sample,'Draft was not entered')
    enter_draft()
    def observe(stage, expected):
        report['phase']=stage
        require(active_window(proc.pid)==xid and proc.poll() is None, 'Chat process or active window changed')
        nodes=[n for n in a11y.nodes(proc.pid) if n.visible]
        side=next(n for n in nodes if n.name=='Code' and 'Action' in n.interfaces)
        draft=next(n for n in nodes if n.name in draft_names and n.text==sample)
        x0,y0,x1,y1=client_box(xid); width=x1-x0
        title=_run('xdotool','getwindowname',str(int(xid,16)))
        require(title=='小埃同学','Wrong installed main window: '+title)
        # Some GXTK7 Text items are not AT-SPI objects; use the central caption strip, never WM controls or the icon.
        tx=next((n.rect for n in nodes if n.name==title and 8<=n.rect[3]<=34 and y0<=n.rect[1]<y0+55),None)
        if tx: x,y,w,h=tx; csd=(x,y,x+w,y+h)
        else: csd=(x0+width//3,y0+top+6,x0+width*2//3,y0+top+BAR_HEIGHT-5)
        x,y,w,h=side.rect; sidebar=(x+32,y+2,x+min(w-3,144),y+h-2)
        x,y,w,h=draft.rect; composer=(x+2,y+2,x+min(w-2,245),y+min(h-2,32))
        rois={'csd':csd,'sidebar':sidebar,'composer':composer}
        require(all(x0<=a<c<=x1 and y0<=b<d<=y1 for a,b,c,d in rois.values()),'Sample is outside chat client')
        _run('xdotool','mousemove',x1-3,y1-3)
        # Also let notifications reach the product when the expected output deliberately stays unchanged.
        time.sleep(.25)
        good=0; deadline=time.monotonic()+2.5
        while time.monotonic()<deadline:
            frame=ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB')
            crops={key:frame.crop(box) for key,box in rois.items()}
            data={key:colors(im) for key,im in crops.items()}
            good=good+1 if all(v['mode']==expected for v in data.values()) else 0
            if good>=2: break
            time.sleep(.08)
        raw_paint = {}
        for name,crop in crops.items():
            crop.save(args.artifacts/(stage+'-'+name+'.png'))
            if args.kwin:
                a,b,c,d = rois[name]
                raw = native.image(window_id, (a-x0,b-y0,c-a,d-b), visual)
                image = Image.frombytes('RGBA', (c-a,d-b), raw.data, 'raw', 'BGRA', raw.stride*4, 1)
                raw_paint[name] = dict(premultiplied=colors(image.convert('RGB')), alpha=image.getchannel('A').getextrema())
        report['stages'][stage]={'expected':expected,'match':good>=2,'regions':rois,'paint':data,'client':raw_paint}
        raw = native.image(window_id, (0, 0, width, y1-y0), visual)
        require(visual['depth'] == 32 and visual['channels']['alpha'] == [24, 255],
                'The full-frame alpha gate requires the original ARGB32 client; RGB is not alpha evidence')
        alpha = Image.frombytes('RGBA', (raw.width, raw.height), raw.data, 'raw', 'BGRA', raw.stride*4, 1).getchannel('A')
        report['stages'][stage]['frameAlpha'] = frame_alpha(alpha, (left, top, width-left-right, y1-y0-top-bottom),
                                                            12 if args.kwin and not args.software_scenegraph else 0, 1)
    choose('system'); observe('selected-system','light')
    announce('portal dark'); observe('portal-dark','dark')
    announce('portal light'); observe('portal-light','light')
    announce('gxde dark'); observe('portal-light-over-native-dark','light')
    announce('portal unset'); observe('portal-releases-to-native-dark','dark')
    announce('gxde light'); observe('native-light','light')
    announce('gxde dark'); observe('native-dark','dark')
    choose('light'); announce('portal dark'); observe('manual-light-over-dark','light')
    choose('dark'); announce('portal light'); observe('manual-dark-over-light','dark')
    choose('system'); observe('follow-again','light')
    def close_chat():
        require(active_window(proc.pid)==xid and native.property(window_id,'_NET_WM_PID')==[proc.pid],'Wrong chat at close')
        if args.kwin:
            _,y0,x1,_=client_box(xid)
            _run('xdotool','mousemove',x1-right-BUTTON_WIDTH//2,y0+top+BAR_HEIGHT//2,'click','1')
        else: key('alt+F4')
        rc=proc.wait(timeout=8); report['generations'][-1]['exit']=rc
        require(rc==0,'Abnormal window close')
    def fields(): return window_fields(native,window_id,client_box(xid),margins,visual)
    def checked_background():
        wanted=bool(main_menu().states & _CHECKED); key('Escape'); return wanted
    def set_picture(path, first=False):
        if first: click(main_menu())
        else:
            appearance_menu(); click(control({'更换窗口背景…'}))
        def owned_picker():
            win=active_window(proc.pid)
            return win if win and win!=xid and '选择窗口背景图片' in _run('xdotool','getwindowname',str(int(win,16))) else None
        until(owned_picker,'The real background file picker did not open')
        key('ctrl+l','ctrl+a'); _run('xdotool','type','--clearmodifiers',str(path)); key('Return')
        until(lambda:active_window(proc.pid)==xid,'Image picker did not return to chat')
        require(checked_background(),'Selected background not enabled')
        time.sleep(.25)
    def toggle_picture(wanted):
        item=main_menu(); require(bool(item.states & _CHECKED)!=wanted,'Not a background transition')
        click(item); require(checked_background()==wanted,'Background switch not reflected'); time.sleep(.25)
    def same_fields(got,wanted):
        return all(max(abs(a-b) for a,b in zip(got[n]['rgb'],wanted[n]['rgb']))<=2 for n in ('sidebar','content'))
    report['layers']={}; report['outsidePairs']={}
    pictures=((230,120,45),(65,145,225)); images=[profile/'owned-a.png',profile/'owned-b.png']
    for name,rgb in zip(images,pictures): Image.new('RGB',(96,72),rgb).save(name)
    require(not checked_background(),'Fresh profile already has a window background')
    for mode in ('light','dark'):
        choose(mode)
        if mode=='dark': toggle_picture(False)
        clear=fields(); assert_opaque_fields(clear)
        if not args.kwin: report['outsidePairs'][mode]=outside_pair(profile,client_box(xid),fields,until)
        set_picture(images[0],first=mode=='light'); first=fields(); observe('picture-a-'+mode,mode)
        set_picture(images[1]); second=fields(); observe('picture-b-'+mode,mode)
        report['layers'][mode]={'clear':clear,'a':first,'b':second,'visiblePictureFraction':picture_mix(first,second,pictures)}
    for path in images: path.unlink()  # Restore must use the stored copy, not the original input path.
    toggle_picture(False); appearance('dark',False,switch_material=True)
    clear_dark=fields(); assert_opaque_fields(clear_dark)
    close_chat(); proc,xid,window_id,visual=start_chat()
    require(not checked_background(),'Hidden picture re-enabled on cold start')
    appearance('dark',False); require(same_fields(fields(),clear_dark),'Cold dark fallback changed')
    enter_draft(); observe('cold-manual-dark','dark')
    toggle_picture(True); restored=fields(); require(same_fields(restored,second),'Wrong picture restored after cold start')
    if not args.kwin: report['outsidePairs']['picture-restored']=outside_pair(profile,client_box(xid),fields,until)
    appearance('dark',True,switch_material=True); choose('system'); close_chat(); proc,xid,window_id,visual=start_chat()
    require(checked_background(),'Enabled picture missing after cold start'); appearance('system')
    cold=fields(); require(same_fields(cold,report['layers']['light']['b']),'Cold followed scheme or picture differed')
    enter_draft(); observe('cold-follow-light','light'); announce('portal dark'); observe('cold-follow-dark','dark')
    report['cold']={'hiddenDark':clear_dark,'restoredDark':restored,'enabledFollowLight':cold}
    click(control({'Code'})); click(control({'聊天'})); control({'Code'})
    require(control(draft_names).text==sample,'Changing the sidebar mode lost the draft')
    close_chat(); report['exit']=proc.returncode
    misses=[k for k,v in report['stages'].items() if not v['match']]
    require(not misses,'Unexpected rendered colors: '+', '.join(misses))
    # Polarity alone could pass if only the ink changed on a middle-grey field.
    for stage in report['stages'].values():
        light = stage['expected'] == 'light'
        other = report['stages']['portal-dark' if light else 'selected-system']
        for area, paint in stage['paint'].items():
            lp, dp = (paint, other['paint'][area]) if light else (other['paint'][area], paint)
            require(luminance(lp['background']) - luminance(dp['background']) > .1 and
                    luminance(dp['foreground']) - luminance(lp['foreground']) > .1,
                    'Foreground and background did not both change: '+area)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',required=True,type=Path); parser.add_argument('--artifacts',required=True,type=Path)
    parser.add_argument('--kwin',type=Path,help='Private, real KWin runtime to replace Openbox; omit to exercise the opaque fallback')
    parser.add_argument('--software-scenegraph', action='store_true', help='Use Qt Quick’s raster adaptation instead of its default graphics API')
    parser.add_argument('--worker',type=Path,help=argparse.SUPPRESS)
    args=parser.parse_args(); os.umask(0o077)
    if not args.worker:
        args.artifacts.mkdir(parents=True, exist_ok=True)
        output = Path(tempfile.mkdtemp(prefix='live-', dir=args.artifacts.resolve()))
        app = args.app.resolve(strict=True)
        tests = Path(__file__).resolve().parent
        env = {k:os.environ[k] for k in ('LD_LIBRARY_PATH','QML_IMPORT_PATH','QT_PLUGIN_PATH') if k in os.environ}
        cmd = ['bwrap','--unshare-all','--die-with-parent','--cap-drop','ALL','--new-session','--clearenv',
               '--ro-bind','/usr','/usr','--proc','/proc','--dev','/dev','--tmpfs','/run',
               '--tmpfs','/dev/shm','--tmpfs','/tmp','--dir','/tmp/profile']
        for alias in map(Path, ('/bin','/lib','/lib64','/sbin')):
            if alias.is_symlink(): cmd += ['--symlink',os.readlink(alias),str(alias)]
            elif alias.is_dir(): cmd += ['--ro-bind',str(alias),str(alias)]
        for leaf in ('fonts','alternatives','ld.so.cache','passwd','group','localtime','xdg','machine-id'):
            cfg = '/etc/'+leaf
            cmd += ['--ro-bind-try',cfg,cfg]
        for path in sorted({p for value in env.values() for p in value.split(os.pathsep) if p}):
            if not Path(path).is_relative_to('/usr') and Path(path).is_dir(): cmd += ['--ro-bind',path,path]
        if app.parent.name == 'bin': cmd += ['--ro-bind',str(app.parent.parent),'/app']
        else: cmd += ['--ro-bind',str(app),'/app/bin/'+app.name]
        cmd += ['--ro-bind',str(tests),'/tests','--bind',str(output),'/out','--chdir','/tmp/profile']
        if args.kwin: cmd += ['--ro-bind',str(args.kwin.resolve(strict=True)),'/kwin']
        env.update(PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='C.UTF-8', TMPDIR='/tmp', HOME='/tmp/profile',
                   DBUS_SYSTEM_BUS_ADDRESS='unix:path=/tmp/no-system-bus', XDG_CURRENT_DESKTOP='GXDE',
                   MASCOT_PARENT_NET=os.readlink('/proc/self/ns/net'), PYTHONDONTWRITEBYTECODE='1')
        for key,value in env.items(): cmd += ['--setenv',key,value]
        cmd += ['--',sys.executable,'-B','/tests/'+Path(__file__).name,'--worker','/tmp/profile',
                '--app','/app/bin/'+app.name,'--artifacts','/out']
        if args.kwin: cmd += ['--kwin','/kwin']
        if args.software_scenegraph: cmd.append('--software-scenegraph')
        print('Private appearance evidence:', output, flush=True)
        return sp.run(cmd, stdin=sp.DEVNULL, timeout=100).returncode
    report={'choices':[],'notifications':[],'stages':{},'passed':False}
    try:
        with ExitStack() as stack:
            exercise(args,args.worker,stack,report)
        report['passed']=True
    finally:
        (args.artifacts/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return 0


if __name__=='__main__':
    sys.exit(main())
