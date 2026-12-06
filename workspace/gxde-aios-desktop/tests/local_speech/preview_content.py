"""Native input and painted text in the installed short read-aloud dialog."""
import hashlib
import os
from pathlib import Path
import time

from PIL import ImageChops, ImageGrab


FOCUSED = 1 << 12
FIRST, LAST = "FIRSTMEADOW", "FINALORCHARD"
lines = "".join(f"Verse {n:02d}. The local reader keeps this numbered sentence.\n" for n in range(100))
PREVIEW = (FIRST + "\n" + lines)[:4000 - len(LAST) - 1] + "\n" + LAST
ORIGINAL = PREVIEW + "\nThis staged suffix is not part of the bounded reading preview."


def need(condition, message):
    if not condition:
        raise AssertionError(message)


def wait_for(check, reason, timeout=5):
    deadline = time.monotonic() + timeout
    while True:
        result = check()
        if result:
            return result
        need(time.monotonic() < deadline, reason)
        time.sleep(.04)


def focused(ui, key):
    return any(n.states & FOCUSED for n in ui.matching(key, action=False))


def tab_to(ui, key):
    for count in range(16):
        if focused(ui, key):
            return count
        ui.key("Tab")
    raise AssertionError("Keyboard cannot reach " + key)


def inside(rect, parent):
    x, y, w, h = rect
    a, b, c, d = parent
    return w > 0 and h > 0 and a <= x and b <= y and x + w <= a + c and y + h <= b + d


def screen(box):
    return ImageGrab.grab(bbox=box, xdisplay=os.environ['DISPLAY']).convert('RGB')


def changed(a, b):
    hist = ImageChops.difference(a, b).convert('L').histogram()
    return sum(hist[24:])


def clipboard(ui):
    return ui.recorder.run([ui.config['clipboard'], '--read-clipboard'], binary=True).decode('utf-8')


def exercise(ui, host, report):
    theme = ui.config['content_scheme']
    item = ui.stage(host, ORIGINAL, 'long-source', paste_directly=True)
    saved = host.snapshot('before-preview')
    need(saved['items'][0]['id'] == item['id'] and saved['items'][0]['text'] == ORIGINAL,
         'Staged source text does not match the synthetic original')
    labels = ('Select ' + item['name'], '选择 ' + item['name'])
    checkbox, = [node for node in ui.nodes() if node.name in labels and 'Action' in node.interfaces]
    if not checkbox.states & (1 << 4):
        ui.click_node(checkbox)
    wait_for(lambda: any(n.name in labels and n.states & (1 << 4) for n in ui.nodes()), 'Staged item was not selected')
    ui.click('read')
    preview = ui.find('preview', action=False)
    need(preview.text.replace('\u2029', '\n') == PREVIEW, 'Read aloud changed the bounded preview')
    ui.capture('regular-preview')
    ui.command('windowsize', '--sync', ui.xid, 620, 232)
    wait_for(lambda: 'HEIGHT=232' in ui.command('getwindowgeometry', '--shell', ui.xid), 'Short client did not resize')
    ui.command('mousemove', 4, 4)
    dialog = wait_for(lambda: next((n for n in ui.accessibility.nodes(ui.app.pid, role='dialog')
                                   if n.visible and 0 < n.rect[3] <= 232), None), 'Missing visible short speech dialog')
    start, stop, close = (ui.find(k) for k in ('start', 'stop', 'close'))
    need(all(inside(n.rect, dialog.rect) for n in (start, stop, close)), 'An action escaped the short dialog')
    need(start.enabled and not stop.enabled and close.enabled and not ui.app.speech_execs(),
         'Preview did not stay idle until explicit Start')
    field = ui.find('preview', action=False)
    notice, = [n for n in ui.nodes() if n.name.startswith(("Only the preview (", "仅朗读前 "))]
    x, y, w, _ = field.rect
    box = (x + 7, y + 4, x + w - 18, notice.rect[1] - 8)
    need(box[2] - box[0] > 80 and box[3] - box[1] > 15, 'No usable speech text viewport: ' + repr(box))
    obs = report['content'] = {'scheme': theme, 'dialog': dialog.rect, 'viewportPx': box,
            'actions': {k: n.rect for k, n in zip(('start','stop','close'), (start,stop,close))},
            'sourceBytes': len(ORIGINAL.encode()), 'previewUnits': len(PREVIEW), 'sourceId': item['id']}
    # No reads at off-screen editor coordinates: use a measured visible point in the clipped viewport.
    ui.command('mousemove', x + 16, y + 11, 'click', 1)
    ui.key('ctrl+Home')
    wait_for(lambda: focused(ui,'preview'), 'Keyboard focus did not enter the read-only text')
    ui.command('mousemove', 4, 4)
    ui.capture('short-head')
    head = screen(box)
    background = head.getpixel((head.width - 2, 1))
    obs['bodyBackground'] = background
    need((sum(background) > 3 * 128) == (theme == 'light'), 'Painted body does not use the requested theme')
    ui.key('Page_Down')
    time.sleep(.18)
    page = screen(box)
    obs['pageChangedPixels'] = changed(head, page)
    ui.capture('short-page')
    need(obs['pageChangedPixels'] > 80, 'PageDown on the focused text did not turn the painted page')
    ui.key('Page_Up')
    wait_for(lambda: changed(head, screen(box)) < 80, 'PageUp did not restore the first painted page')
    ui.key('ctrl+End')
    ui.key('shift+Home')
    ui.key('ctrl+c')
    wait_for(lambda: clipboard(ui) == LAST, 'Keyboard selection did not copy the unique final line')
    ui.key('Right')
    ui.capture('short-tail')
    tail = screen(box)
    need(changed(head, tail) > 80, 'End left the first page on screen')
    # Read a word by clicking painted glyphs, not via an accessible text offset or a hidden value.
    col = tail.crop((0, 0, min(58, tail.width), tail.height)).convert('L')
    bg = max(col.getcolors(col.width * col.height), key=lambda pair: pair[0])[1]
    spans = []
    for yy in range(col.height):
        if sum(abs(val - bg) >= 48 for val in col.crop((0, yy, col.width, yy + 1)).getdata()) < 2:
            continue
        if spans and yy - spans[-1][1] <= 3:
            spans[-1][1] = yy
        else:
            spans.append([yy, yy])
    ui.recorder.run([ui.config['clipboard'], '--clear-clipboard'])
    for top, bottom in reversed(spans):
        if bottom - top < 5:
            continue
        point = (box[0] + 5, box[1] + (top + bottom) // 2)
        ui.command('mousemove', *point, 'click', '--repeat', 2, '--delay', 70, 1)
        ui.key('ctrl+c')
        if clipboard(ui) == LAST:
            obs['lastVisibleWord'] = {'nativePoint':point, 'word':LAST}
            break
    need('lastVisibleWord' in obs, 'The final word could not be selected by pointer in the painted viewport')
    ui.capture('short-selected-tail')
    ui.key('ctrl+a'); ui.key('ctrl+c')
    need(clipboard(ui) == PREVIEW, 'Copy changed or clipped the 4000-character preview')
    obs['previewSha256'] = hashlib.sha256(PREVIEW.encode()).hexdigest()
    obs['tabsToStart'] = tab_to(ui,'start')
    ui.key('space')
    wait_for(lambda: ui.find('stop').enabled and not ui.find('start').enabled and ui.app.speech_processes()
             and ui.app.pcm.is_file() and ui.app.pcm.stat().st_size > 8192, 'Explicit Start did not produce private speech output', 10)
    obs['readingPcmBytes'] = ui.app.pcm.stat().st_size
    ui.capture('short-reading')
    obs['tabsToStop'] = tab_to(ui,'stop'); ui.key('space')
    wait_for(lambda: ui.inactive() and not ui.app.speech_processes(), 'Stop did not end this reading')
    obs['tabsToClose'] = tab_to(ui,'close'); ui.key('space')
    wait_for(lambda: not ui.matching('preview') and focused(ui,'read'), 'Close did not return focus to Read aloud')
    ui.key('space')
    wait_for(lambda: ui.matching('preview', action=False), 'Returned action did not reopen the preview')
    ui.key('Escape')
    wait_for(lambda: not ui.matching('preview') and focused(ui,'read'), 'Escape did not return to Read aloud')
    ui.capture('short-dismissed')
    need(host.snapshot('after-preview') == saved, 'Read-only speech interactions rewrote the staged original')
    need(len(ui.app.speech_execs()) == 1, 'Reading started without an explicit request or restarted on reopen')
    obs.update(originalUnchanged=True, focusReturned=True, explicitStarts=1, physicalAudio=False)
