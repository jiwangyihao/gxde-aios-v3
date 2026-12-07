"""Read a long extraction through the installed Portal, using native input only."""
import hashlib
import time

from preview_content import changed, clipboard, focused, inside, need, screen, tab_to, wait_for


ACTION = '提取链接与邮箱'
FIELD = '本地处理结果'
COPY, SELECTION, SAVE, CLOSE = '复制结果', '复制选文', '保存到暂存区', '关闭'
VALUES = [f'reader{n:02d}@sample.invalid' if n % 3 else
          f'https://example.invalid/case/{n}/' + ('section/' * (n % 8)) + 'Mixed%2FCase'
          for n in range(53)] + ['LastRow@tail.invalid']
RESULT = '\n'.join(VALUES)
SOURCE = 'Portal extraction sample\n' + '\n'.join(f'Entry {n}: {v}' for n, v in enumerate(VALUES))


def copy_visible_tail(ui, box):
    # Click painted lines, not accessible text offsets. Home/Shift+End copies that visual line.
    image = screen(box).convert('L')
    strip = image.crop((0, 0, min(100, image.width), image.height))
    bg = max(strip.getcolors(strip.width * strip.height), key=lambda pair: pair[0])[1]
    bands = []
    for y in range(strip.height):
        if sum(abs(v - bg) >= 48 for v in strip.crop((0, y, strip.width, y + 1)).getdata()) < 3:
            continue
        if bands and y - bands[-1][1] <= 3:
            bands[-1][1] = y
        else:
            bands.append([y, y])
    for top, bottom in reversed(bands):
        if bottom - top < 5:
            continue
        point = (box[0] + 20, box[1] + (top + bottom) // 2)
        ui.command('mousemove', *point, 'click', 1)
        ui.key('Home'); ui.key('shift+End'); ui.key('ctrl+c')
        if clipboard(ui) == VALUES[-1]:
            return point
    raise AssertionError('Paging did not expose the selectable final line inside the text viewport')


def exercise(ui, host, report, scene):
    item = ui.stage(host, SOURCE, 'extraction-source', paste_directly=True)
    original = host.snapshot('before-result')
    check = '选择 ' + item['name']
    if not ui.find(check).states & (1 << 4):
        ui.click(check)
    ui.click(ACTION)
    ui.find(FIELD, action=False)
    width, height = (440, 250) if scene == 'short' else (1024, 720)
    ui.command('windowsize', '--sync', ui.xid, width, height)
    wait_for(lambda: f'HEIGHT={height}' in ui.command('getwindowgeometry', '--shell', ui.xid), 'Client did not resize')
    ui.command('mousemove', 4, 4)
    def surface():
        dialogs = [n for n in ui.accessibility.nodes(ui.app.pid, role='dialog') if n.visible]
        if len(dialogs) == 1 and dialogs[0].rect[2] < width and dialogs[0].rect[3] < height:
            return dialogs[0]
    dialog = wait_for(surface, 'Missing visible extraction dialog inside the resized Portal')
    field = ui.find(FIELD, action=False)
    need(field.text.replace('\u2029', '\n') == RESULT, 'Extraction changed the expected result bytes')
    buttons = {k: ui.find(k) for k in (COPY, SAVE, CLOSE)}
    obs = report['resultContent'] = {'scene': scene, 'clientSize': [width, height], 'dialog': dialog.rect,
            'footer': {k: n.rect for k, n in buttons.items()}, 'sourceId': item['id'], 'lineCount': len(VALUES)}
    ui.capture('opened')
    need(all(n.enabled and inside(n.rect, dialog.rect) for n in buttons.values()), 'A footer action is clipped or disabled')
    x, y, w, h = field.rect
    bottom = min(y + h, *(n.rect[1] for n in buttons.values()))
    box = (x + 5, y + 4, x + w - 20, bottom - 5)
    obs['textViewport'] = box
    need(box[2] - box[0] > 75 and box[3] - box[1] > 20, 'No selectable viewport above the fixed footer')
    ui.command('mousemove', x + 24, y + 12, 'click', 1, 'mousemove', 4, 4)
    ui.key('ctrl+Home')
    wait_for(lambda: focused(ui, FIELD), 'Read-only result did not take keyboard focus')
    head = screen(box)
    ui.capture('head')
    ui.key('Page_Down')
    time.sleep(.16)
    obs['pageChangedPixels'] = changed(head, screen(box))
    ui.capture('page')
    need(obs['pageChangedPixels'] > 100, 'PageDown did not move the painted result')
    ui.key('Page_Up')
    wait_for(lambda: changed(head, screen(box)) < 85, 'PageUp did not restore the first page')
    for count in range(1, len(VALUES) + 2):
        before = screen(box)
        ui.key('Page_Down')
        time.sleep(.10)
        if changed(before, screen(box)) < 80:
            break
    else:
        raise AssertionError('PageDown never settled on a last page')
    obs['pageDownsToLimit'] = count
    ui.capture('last-page')
    obs['visibleTailPoint'] = copy_visible_tail(ui, box)
    ui.capture('selected-tail')
    ui.recorder.run([ui.config['clipboard'], '--clear-clipboard'])
    ui.click(SELECTION)
    need(clipboard(ui) == VALUES[-1], 'Copy selection did not publish the painted final line')
    # The editor is read-only even after keyboard select-all and an attempted edit.
    ui.command('mousemove', *obs['visibleTailPoint'], 'click', 1)
    ui.key('ctrl+a'); ui.key('x'); ui.key('ctrl+a'); ui.key('ctrl+c')
    need(clipboard(ui) == RESULT, 'Full copy or read-only keyboard handling changed the result')
    obs['copiedUtf8Bytes'] = len(RESULT.encode())
    obs['copiedSha256'] = hashlib.sha256(clipboard(ui).encode()).hexdigest()
    obs['tabsToClose'] = tab_to(ui, CLOSE)
    ui.key('space')
    for gesture in ('Close', 'Escape'):
        if gesture == 'Escape':
            ui.key('Escape')
        wait_for(lambda: not ui.matching(FIELD) and focused(ui, ACTION), gesture + ' did not return focus to the extraction tile')
        ui.capture('returned-' + gesture.lower())
        ui.key('space')
        wait_for(lambda: ui.matching(FIELD), 'The returned trigger did not reopen the result')
    need(host.snapshot('after-copy-and-dismiss') == original, 'Read-only operations wrote to staging')
    # Explicit Save is the only write; the original survives with its identity and text.
    ui.click(COPY)
    need(clipboard(ui) == RESULT, 'Copy result button did not copy the complete unselected output')
    obs['tabsToSave'] = tab_to(ui, SAVE)
    ui.key('space')
    wait_for(lambda: not ui.matching(FIELD), 'Confirmed Save did not close the dialog')
    saved = host.snapshot('after-explicit-save')
    need(len(saved['items']) == 2 and any(row['id'] == item['id'] and row['text'] == SOURCE for row in saved['items'])
         and any(row['id'] != item['id'] and row['text'] == RESULT for row in saved['items']),
         'Save did not keep the source and stage exactly one complete extracted result')
    obs.update(copyAndDismissUnchanged=True, originalPreserved=True, explicitSave=True, returned=['Close', 'Escape'])
