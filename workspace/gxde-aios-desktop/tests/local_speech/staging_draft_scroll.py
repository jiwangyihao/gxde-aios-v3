"""A stationary pointer must not be needed to keep a long staging draft's handle visible."""
import json
from pathlib import Path
import time

from PIL import Image
from preview_content import clipboard, focused, need, wait_for


FIRST, LAST = 'Draft for the local staging area', 'ENDOFLOCALDRAFT'
DRAFT = '\n'.join([FIRST, *(f'Line {n:02d}: note for the local draft.' for n in range(1, 65)), LAST])


def enter(ui, text):
    name = ui.find('input', action=False).name
    path = Path(ui.config['seat']) / 'synthetic-draft.txt'
    path.write_text(text, encoding='utf-8')
    owner = ui.recorder.start([ui.config['clipboard'], '--offer-text', path], protocol=True)
    try:
        wait_for(lambda: clipboard(ui) == text, 'Private clipboard owner did not offer the sample')
        ui.key('ctrl+a'); ui.key('ctrl+v')
        # At the tail the editor origin may be above the viewport. Its text is still exposed.
        wait_for(lambda: any(n.name == name and n.text.replace('\u2029', '\n') == text
                             for n in ui.accessibility.nodes(ui.app.pid)),
                 'The real staging editor did not receive the whole draft')
    finally:
        ui.recorder.stop(owner)
        path.unlink()


def frame(ui, tag):
    ui.command('mousemove', 1, 1)
    time.sleep(.8)  # GX.ScrollBar's inactive fade is 500 ms; sample the resting state.
    ui.capture(tag)
    with Image.open(ui.recorder.root / (tag + '.png')) as im:
        return im.convert('RGB')


def runs(values):
    spans = []
    for n in values:
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return spans


def editor_underlay(ui, covered, bare, editor_rect, origin):
    # The one-line draft leaves these two Portal captions' positions empty. Use
    # the actual exposed letters as a mask, not a count of all pixels in a box.
    ex, ey, ew, eh = editor_rect
    ox, oy = origin
    nodes = ui.nodes()
    counts = {}
    for names in (('把内容放在这里', 'Drop items here'), ('内容工厂', 'Content tools')):
        label, = (node for node in nodes if node.name in names)
        x, y, w, h = label.rect
        box = (max(x, ex + 3) - ox, max(y, ey + 3) - oy,
               min(x + w, ex + ew - 3) - ox, min(y + h, ey + eh - 3) - oy)
        need(box[0] < box[2] and box[1] < box[3], 'No editor overlap with ' + label.name)
        under, over = (im.crop(box).convert('L') for im in (bare, covered))
        paper, surface = (max(range(256), key=im.histogram().__getitem__) for im in (under, over))
        ink = leaked = 0
        for a, b in zip(under.getdata(), over.getdata()):
            if abs(a - paper) >= 48:
                ink += 1
                leaked += abs(b - surface) > 3
        need(ink >= 24, 'No measurable exposed lettering for ' + label.name)
        need(leaked == 0, f'{label.name}: {leaked}/{ink} underlying glyph pixels visible in the editor')
        counts[label.name] = {'box': box, 'underlyingInk': ink, 'residualInk': leaked}
    return counts


def handle_positions(short, head, tail, bounds):
    # Require the same vertical column to gain ink at opposite ends. Neither the
    # editor frame nor a rail painted for fitting text qualifies as a scroll thumb.
    left, top, right, bottom = bounds
    mid = (top + bottom) // 2
    def delta(a, b): return max(abs(x - y) for x, y in zip(a, b))
    columns = {}
    for x in range(left, right):
        hi, lo = [], []
        for y in range(top, bottom):
            s, a, b = (im.getpixel((x, y)) for im in (short, head, tail))
            if y < mid and delta(s, a) >= 24 and delta(s, b) < 10: hi.append(y)
            if y >= mid and delta(s, b) >= 24 and delta(s, a) < 10: lo.append(y)
        upper = [ab for ab in runs(hi) if ab[1]-ab[0]+1 >= 15]
        lower = [ab for ab in runs(lo) if ab[1]-ab[0]+1 >= 15]
        if upper and lower: columns[x] = (upper[0], lower[-1])
    groups = [ab for ab in runs(columns) if ab[1] > ab[0]]
    need(groups, 'No stationary overflow handle was painted at both ends of the draft')
    a, b = max(groups, key=lambda ab: ab[1]-ab[0]); x = (a+b)//2
    return x, columns[x][0], columns[x][1]


def select_last_painted_line(ui, image, bounds, origin):
    left, top, _, bottom = bounds
    strip = image.crop((left + 8, top, left + 110, bottom)).convert('L')
    bg = max(strip.getcolors(strip.width*strip.height), key=lambda entry: entry[0])[1]
    rows = [y for y in range(strip.height) if 3 <= sum(abs(v-bg) >= 48 for v in
            strip.crop((0,y,strip.width,y+1)).getdata()) < strip.width*.9]
    for a,b in reversed(runs(rows)):
        if b-a < 4: continue
        point = (origin[0]+left+24, origin[1]+top+(a+b)//2)
        ui.command('mousemove', *point, 'click', 1)
        ui.key('Home'); ui.key('shift+End'); ui.key('ctrl+c')
        if clipboard(ui) == LAST: return point
    raise AssertionError('Dragging the resting handle did not expose the selectable last line')


def exercise(ui, host, report):
    before = host.snapshot('before-draft')
    ui.click('add')
    ui.find('input', action=False)
    ui.command('windowsize', '--sync', ui.xid, 520, 300)
    wait_for(lambda: 'HEIGHT=300' in ui.command('getwindowgeometry','--shell',ui.xid), 'Client did not resize')
    wait_for(lambda: focused(ui, 'input'), 'The add dialog did not focus its editor')
    enter(ui, FIRST); ui.key('ctrl+Home')
    short = frame(ui,'fitting-draft')
    meta = json.loads((ui.recorder.root/'fitting-draft-ui.json').read_bytes()); ox,oy,cw,ch = meta['rect']
    need((cw,ch)==(520,300),'Unexpected native Portal client size')
    dialog, = [n for n in ui.accessibility.nodes(ui.app.pid,role='dialog') if n.visible]
    dx,dy,dw,dh = dialog.rect; field=ui.find('input',action=False); save=ui.find('save')
    fx,fy = field.rect[:2]; top=fy-oy+2; bottom=save.rect[1]-oy-2
    bounds=(fx-ox,top,dx+dw-ox-2,bottom)
    obs=report['stagingDraftScroll']={'theme':ui.config['draft_scroll_scheme'],'client':meta['rect'],
          'dialog':dialog.rect,'viewportBand':bounds,'shortText':FIRST,'lines':len(DRAFT.splitlines())}
    enter(ui,DRAFT); ui.key('ctrl+Home'); head=frame(ui,'overflow-head')
    ui.key('ctrl+End'); tail=frame(ui,'overflow-tail')
    right=bounds[2]; x,up,down=handle_positions(short,head,tail,(right-55,top,right,bottom))
    obs['idleHandle']={'x':x,'headY':up,'tailY':down}; ui.key('ctrl+Home'); time.sleep(.8)
    ui.command('mousemove',ox+x,oy+sum(up)//2,'mousedown',1,'sleep','.08',
               'mousemove',ox+x,oy+down[1],'sleep','.12','mouseup',1)
    after=frame(ui,'pointer-dragged-tail'); obs['selectedAt']=select_last_painted_line(ui,after,bounds,(ox,oy))
    ui.capture('selected-final-line'); ui.key('ctrl+a'); ui.key('ctrl+c')
    need(clipboard(ui)==DRAFT,'Selecting or scrolling changed the draft bytes')
    def dismissed():
        return not any(n.visible and n.name == dialog.name for n in ui.accessibility.nodes(ui.app.pid, role='dialog'))
    ui.key('Escape'); wait_for(dismissed, 'Escape did not close the editor')
    need(before==host.snapshot('after-cancel'),'Draft input, scrolling or cancellation wrote to staging')
    bare = frame(ui, 'dismissed-draft')
    obs['coveredLabels'] = editor_underlay(ui, short, bare, field.rect, (ox, oy))
    ui.click('add'); ui.key('ctrl+Home')
    need(ui.find('input', action=False).text.replace('\u2029', '\n') == DRAFT, 'Reopening lost the cancelled draft')
    ui.click('save'); wait_for(dismissed, 'Explicit Save did not close after acknowledgment')
    saved=host.snapshot('after-explicit-save'); need(len(saved['items'])==1 and saved['items'][0]['text']==DRAFT,
         'Explicit Save did not stage exactly the original draft')
    obs.update(cancelUnchanged=True, explicitSaveBytes=len(DRAFT.encode()), selectedTail=LAST)
