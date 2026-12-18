"""Exercise the real settings window with private X11 input only."""
import re
import subprocess as sp
import time
from PIL import ImageGrab, ImageChops


def check(pid, main_window, directory, env, expected_draft):
    def command(*args):
        return sp.check_output(list(map(str,args)),env=env,text=True,timeout=5).strip()
    def visible():
        p=sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(pid),'--name','工作台设置'],env=env,text=True,capture_output=True,timeout=3)
        return p.stdout.split()[0] if p.returncode==0 and p.stdout.split() else None
    def capture(wid):
        info=command('xwininfo','-id',wid)
        x,y,w,h=[int(re.search(r'^\s*'+k+r':\s*(-?\d+)',info,re.M)[1]) for k in ['Absolute upper-left X','Absolute upper-left Y','Width','Height']]
        return ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=env['DISPLAY']).convert('RGB'), (x,y,x+w,y+h)
    def opened(background):
        end=time.monotonic()+12
        while time.monotonic()<end:
            wid=visible()
            if wid:
                im,rect=capture(wid)
                changed=ImageChops.difference(im,background.crop(rect)).convert('L').histogram()
                roi=im.crop((20,60,im.width-20,im.height-20)).convert('L')
                h=roi.histogram(); area=roi.width*roi.height
                if sum(changed[20:])>10000 and 1000 < sum(h[:145]) < area*.4 and sum(h[220:])>area*.45:
                    return wid,im
            time.sleep(.025)
        raise RuntimeError('Settings did not paint after the actual open action')
    def closed():
        end=time.monotonic()+4
        while time.monotonic()<end:
            if not visible():
                return
            time.sleep(.025)
        raise RuntimeError('Settings did not close through Escape')
    background=ImageGrab.grab(xdisplay=env['DISPLAY']).convert('RGB')
    before=time.monotonic_ns()
    command('xdotool','key','--clearmodifiers','ctrl+comma')
    first,image=opened(background)
    first_ms=(time.monotonic_ns()-before)/1e6
    image.save(directory/'settings-first.png')
    unchecked=image.crop((222,321,233,332))
    command('xdotool','mousemove','--window',first,'227','326','click','1')
    time.sleep(.1)
    selected,_=capture(first)
    selected.save(directory/'settings-selected.png')
    checked=selected.crop((222,321,233,332))
    # Hover changes the stroke from black to blue, not the selected state.
    unchecked_ink=sum(unchecked.convert('L').histogram()[:220])
    checked_ink=sum(checked.convert('L').histogram()[:220])
    if checked_ink-unchecked_ink < 10:
        raise RuntimeError('Local browser option did not visibly toggle; no engine was started')
    command('xdotool','key','Escape')
    closed()
    command('xdotool','windowfocus','--sync',main_window)
    background=ImageGrab.grab(xdisplay=env['DISPLAY']).convert('RGB')
    command('xdotool','mousemove','--window',main_window,'860','20','click','1')
    time.sleep(.08)
    before=time.monotonic_ns()
    command('xdotool','key','Down','Return')
    second,image=opened(background)
    reopen_ms=(time.monotonic_ns()-before)/1e6
    image.save(directory/'settings-menu-reopen.png')
    restored=image.crop((222,321,233,332))
    restored_ink=sum(restored.convert('L').histogram()[:220])
    if restored_ink-unchecked_ink < 10:
        raise RuntimeError('Local browser option changed across settings close/reopen')
    command('xdotool','key','Escape')
    closed()
    command('xdotool','windowfocus','--sync',main_window)
    command('xdotool','mousemove','--window',main_window,'500','375','click','1')
    command('xdotool','key','--clearmodifiers','ctrl+a','ctrl+c')
    time.sleep(.1)
    actual=command('xclip','-selection','clipboard','-out')
    if actual != expected_draft:
        raise RuntimeError('Chat draft changed across shortcut/menu settings open and close')
    return {'first_open_ms':first_ms,'menu_reopen_ms':reopen_ms,'composer_draft_retained':True,'browser_option_retained':True,
            'shortcut':'Ctrl+,','menu':'titlebar -> Settings','close':'Escape',
            'first_window':first,'reopened_window':second}
