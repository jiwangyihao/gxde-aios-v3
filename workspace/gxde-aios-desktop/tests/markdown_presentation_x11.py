#!/usr/bin/env python3
"""F011: shipping --chat, retained W1 source replay, real private-X11 copy/wrap/pixel evidence.

Run with /usr/bin/python3 and --app ELF --clipboard-reader portal_drag_source
--artifacts PARENT --fixture-dir build/f011-live-fhcz8hej. No build is performed.
Requires python3-dbus, python3-pil, unshare (user/net/pid/mount namespaces), ip,
dbus-run-session, dbus-daemon, Xvfb, openbox, xdotool, xwininfo, xdpyinfo, xprop,
and the sibling plugins checkout's pinned Node 24.12.0 / DSH 0.2.2-rc.1 packages.
"""
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
import argparse
import colorsys
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CHECKS = ROOT.parent / 'contracts' / 'checks' / 'session-scope'
sys.path[:0] = [str(CHECKS), str(HERE)]
from lifecycle import Observer, _private_environment, _run, boot_display, require
from attachments.desktop import _Node, _ACCESSIBLE, _CHECKED
QuestionWindow = importlib.import_module('request-cards').QuestionWindow

CODE_SHA = 'ec221174f4ebbaec16ab81f456774293b8b94fbdadd5689cf01f38085477dfb5'
TITLE = 'GXDE AIOS · 桌面工作台'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


@dataclass(frozen=True)
class NativeNode(_Node):
    bus: str
    path: str
    parent: tuple | None
    role: str
    description: str

    @property
    def identity(self):
        return self.bus, self.path

    def record(self):
        return {'name': self.name, 'text': self.text, 'description': self.description,
                'role': self.role, 'rect': list(self.rect), 'states': self.states,
                'interfaces': sorted(self.interfaces), 'visible': self.visible,
                'enabled': self.enabled, 'path': self.path,
                'parent': self.parent[1] if self.parent else None}


class Window(QuestionWindow):
    """The existing physical-input driver, plus read-only AT-SPI identities/geometry."""
    def tree(self):
        access = self.accessibility

        def complete():
            root = access._root(self.main.pid)
            if root is None:
                return None
            pending, seen, result = [(root, None)], set(), []
            try:
                while pending:
                    (bus, path), parent = pending.pop()
                    if (bus, path) in seen or path.endswith('/null'):
                        continue
                    seen.add((bus, path))
                    require(len(seen) < 2500, 'Unbounded private accessibility tree')
                    call = lambda interface, method, *args: access._call(bus, path, interface, method, *args)
                    prop = lambda interface, name: call('org.freedesktop.DBus.Properties', 'Get', interface, name)
                    interfaces = frozenset(str(v).rsplit('.', 1)[-1] for v in call(_ACCESSIBLE, 'GetInterfaces'))
                    state = sum(int(v) << (32 * i) for i, v in enumerate(call(_ACCESSIBLE, 'GetState')))
                    rect = tuple(int(v) for v in call('org.a11y.atspi.Component', 'GetExtents', access.dbus.UInt32(0))) if 'Component' in interfaces else (0, 0, 0, 0)
                    text = ''
                    if 'Text' in interfaces:
                        count = int(prop('org.a11y.atspi.Text', 'CharacterCount'))
                        text = str(call('org.a11y.atspi.Text', 'GetText', access.dbus.Int32(0), access.dbus.Int32(count)))
                    result.append(NativeNode(str(prop(_ACCESSIBLE, 'Name')), text, rect, state, interfaces,
                                             bus, path, parent, str(call(_ACCESSIBLE, 'GetRoleName')),
                                             str(prop(_ACCESSIBLE, 'Description'))))
                    pending.extend(((str(child[0]) or bus, str(child[1])), (bus, path))
                                   for child in reversed(call(_ACCESSIBLE, 'GetChildren')))
            except access.dbus.DBusException as error:
                # A retired native delegate invalidates the WHOLE observation, not just a row.
                if error.get_dbus_name() not in ('org.freedesktop.DBus.Error.UnknownObject',
                        'org.freedesktop.DBus.Error.UnknownInterface', 'org.freedesktop.DBus.Error.ServiceUnknown'):
                    raise
                return None
            return (result,)
        return self.wait('complete native accessibility evidence', complete, 5)[0]



def union(rects):
    require(rects and all(w > 0 and h > 0 for _, _, w, h in rects), 'Native glyph has no measurable bounds')
    left, top = min(r[0] for r in rects), min(r[1] for r in rects)
    right, bottom = max(r[0] + r[2] for r in rects), max(r[1] + r[3] for r in rects)
    return left, top, right - left, bottom - top


def inside(inner, outer):
    x, y, w, h = inner
    a, b, c, d = outer
    return w > 0 and h > 0 and a <= x and b <= y and x + w <= a + c and y + h <= b + d


def spans(values, gap=0):
    groups = []
    for i, v in enumerate(values):
        if v:
            if not groups or i > groups[-1][1] + 1 + gap:
                groups.append([i, i])
            else:
                groups[-1][1] = i
    return groups


def mask_in(ui, xid, rect):
    from PIL import Image, ImageChops, ImageGrab
    require(inside(rect, window_rect(ui, xid)), 'Pixel sample outside the mapped shipping window')
    x, y, w, h = rect
    with ImageGrab.grab(bbox=(x, y, x+w, y+h), xdisplay=os.environ['DISPLAY']) as shot:
        image = shot.convert('RGB')
        background = max(image.getcolors(w*h))[1]
        return ImageChops.difference(image, Image.new('RGB', image.size, background)).convert('L').point(lambda v: 255 if v > 46 else 0)


def ink_bands(mask, left, top, vertical=False, join_blank_rows=1):
    dim = 0 if vertical else 1
    rows = []
    for a, b in spans(mask.getprojection()[dim], gap=0 if vertical else join_blank_rows):
        box = (a, 0, b+1, mask.height) if vertical else (0, a, mask.width, b+1)
        with mask.crop(box) as sub:
            x0, y0, x1, y1 = sub.getbbox()
        rows.append((left+box[0]+x0, top+box[1]+y0, x1-x0, y1-y0))
    return rows


def text_ink(ui, xid, code, group):
    # AT-SPI exposes the TextArea but Qt Quick need not implement characterRect().
    # Measure the rendered glyph rows within the visible viewport, not the implicit text width.
    x, y, w, h = code.rect
    gx, gy, gw, gh = group.rect
    a, b = max(x, gx), max(y, gy)
    visible = (a, b, min(x+w, gx+gw)-a, min(y+h, gy+gh)-b)
    with mask_in(ui, xid, visible) as mask:
        rows = ink_bands(mask, a, b, join_blank_rows=0)
    require(len(rows) >= 2, 'Both original source lines must have painted glyphs')
    return rows


def window_rect(ui, xid):
    info = _run('xwininfo', '-id', xid)
    def number(key):
        found = re.search(r'^\s*' + key + r':\s*(-?\d+)', info, re.M)
        require(found is not None, 'Missing actual X11 window geometry: ' + key)
        return int(found.group(1))
    rect = tuple(number(k) for k in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))
    require(int(_run('xdotool', 'getwindowpid', xid)) == ui.main.pid, 'Not the shipping client window')
    require(inside(rect, (0, 0, *ui.screen)), 'Shipping window is not fully on the private screen')
    return rect


def photograph(ui, xid, key, crops):
    from PIL import ImageGrab
    bounds = window_rect(ui, xid)
    x, y, w, h = bounds
    # This reads the owned screen. Nothing is painted or injected by the observer.
    image = ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=os.environ['DISPLAY']).convert('RGB')
    result = {}
    try:
        path = ui.artifacts / (key + '.png')
        image.save(path)
        result['window'] = {'file': path.name, 'sha256': file_sha(path), 'rootRect': list(bounds)}
        for name, rect in crops.items():
            require(inside(rect, bounds), 'Requested actual crop is outside the mapped window: ' + name)
            a, b, c, d = rect
            crop = image.crop((a - x, b - y, a + c - x, b + d - y))
            try:
                path = ui.artifacts / (key + '-' + name + '.png')
                crop.save(path)
                result[name] = {'file': path.name, 'sha256': file_sha(path), 'rootRect': list(rect)}
            finally:
                crop.close()
    finally:
        image.close()
    return result


def text_node(nodes, marker):
    matches = [n for n in nodes if n.visible and 'Text' in n.interfaces and marker in n.text]
    require(len(matches) <= 1, 'Duplicated rendered content: ' + marker)
    return matches[0] if matches else None


def code_context(ui, marker='末行标记'):
    nodes = ui.tree()
    code = text_node(nodes, marker)
    if code is None:
        return None
    if marker == '末行标记':
        require('const hue' in code.text and 'amber' in code.text, 'Not the W1 code element')
    by_id = {n.identity: n for n in nodes}
    def below(node, ancestor):
        current = node
        while current:
            if current.identity == ancestor.identity:
                return True
            current = by_id.get(current.parent)
        return False
    # The nearest real native ancestor containing this code and its controls, not
    # a whole-message text length, a toolbar Y offset, or a QML implementation name.
    parent = by_id.get(code.parent)
    while parent:
        copies = [n for n in nodes if n.visible and n.enabled and n.name == '复制代码'
                  and 'Action' in n.interfaces and 'Text' not in n.interfaces and below(n, parent)]
        wraps = [n for n in nodes if n.visible and n.enabled and n.name == '代码换行'
                 and 'Action' in n.interfaces and 'Text' not in n.interfaces and below(n, parent)]
        if copies and wraps:
            require(len(copies) == len(wraps) == 1, 'Ambiguous native code-block controls')
            return {'nodes': nodes, 'code': code, 'group': parent, 'copy': copies[0], 'wrap': wraps[0]}
        parent = by_id.get(parent.parent)
    raise AssertionError('No code-specific native control group')


def click(ui, node, actions, purpose):
    require(node.visible and node.enabled and 'Action' in node.interfaces, 'Not a visible enabled native action')
    ui.click_point(node)
    actions.append({'action': purpose, 'control': node.name, 'rect': list(node.rect), 'input': 'physical X11 button-1'})


def wrapping(ui, enabled, actions, marker='末行标记'):
    current = ui.wait('native code controls for ' + marker, lambda: code_context(ui, marker))
    if bool(current['wrap'].states & _CHECKED) != enabled:
        click(ui, current['wrap'], actions, 'set visual wrap ' + ('on' if enabled else 'off'))
    previous = None
    def settled():
        nonlocal previous
        context = code_context(ui, marker)
        if context is None or bool(context['wrap'].states & _CHECKED) != enabled:
            return None
        code = context['code']
        geometry = (code.rect, context['group'].rect)
        stable, previous = geometry == previous, geometry
        return context if stable else None
    return ui.wait('stable native code layout after physical wrap action', settled, 6)


def copy_code(ui, context, expected, key, actions, w1=True):
    # Clear/read are independent processes on this private display, not a fake
    # acceptance flag, a QML call, text selection, or a whole-message fallback.
    sp.run([str(ui.source), '--clear-clipboard'], env=ui.env, check=True, capture_output=True, timeout=4)
    read_clipboard = lambda: sp.check_output([str(ui.source), '--read-clipboard'], env=ui.env, timeout=4)
    require(read_clipboard() == b'', 'Private clipboard was not independently cleared')
    click(ui, context['copy'], actions, 'copy this code block')
    raw = ui.wait('independent UTF-8 clipboard bytes from 复制代码', read_clipboard, 5)
    path = ui.artifacts / (key + '-clipboard.txt')
    path.write_bytes(raw)
    require(raw == expected and sha(raw) == sha(expected), 'Code-specific copy changed source bytes or copied the whole message')
    if w1:
        require(sha(raw) == CODE_SHA and len(raw) == 178 and raw.startswith(b'\t') and raw.endswith(b'\n') and b';  \n' in raw,
                'Clipboard lost W1 bytes, including tab, trailing spaces, or final LF')
    return {'file': path.name, 'bytes': len(raw), 'sha256': sha(raw), 'control': context['copy'].name,
            'buttonRect': list(context['copy'].rect), 'exactCodeOnly': True, 'independentProcess': True}


def ink_geometry(path):
    from PIL import Image
    with Image.open(path) as opened:
        image = opened.convert('RGB')
        width, height = image.size
        pixels = list(image.getdata())
        background = Counter(pixels).most_common(1)[0][0]
        points = {(i % width, i // width) for i, rgb in enumerate(pixels)
                  if sum((rgb[c] - background[c]) ** 2 for c in range(3)) > 75 ** 2}
        image.close()
    require(points, 'The actual crop contains no visible ink')
    rows = [sum((x, y) in points for x in range(width)) for y in range(height)]
    longest = []
    for y in range(height):
        best = run = 0
        for x in range(width):
            run = run + 1 if (x, y) in points else 0
            best = max(best, run)
        longest.append(best)
    remaining, components = set(points), []
    while remaining:
        seed = remaining.pop()
        pending, component = [seed], [seed]
        while pending:
            x, y = pending.pop()
            for dx, dy in ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)):
                point = x + dx, y + dy
                if point in remaining:
                    remaining.remove(point); pending.append(point); component.append(point)
        if len(component) >= 3:
            box = union([(x, y, 1, 1) for x, y in component])
            components.append({'rect': list(box), 'pixels': len(component)})
    return {'size': [width, height], 'background': list(background), 'inkPixels': len(points),
            'inkBounds': list(union([(x, y, 1, 1) for x, y in points])),
            'rowInk': rows, 'longestRowRun': longest, 'components': components}


def math_shape(path, kind):
    facts = ink_geometry(path)
    x, y, w, h = facts['inkBounds']
    require(w >= 5 and h >= 8, 'Mathematical ink is too small to inspect')
    if kind == 'fraction':
        bars = [row for row, run in enumerate(facts['longestRowRun'])
                if y + h * .2 < row < y + h * .8 and run >= max(4, w * .35)
                and sum(facts['rowInk'][:row - 1]) >= 4 and sum(facts['rowInk'][row + 2:]) >= 4]
        require(bars, 'Inline fraction has no measured bar with numerator and denominator ink')
        facts['fractionBarRows'] = bars
    elif kind in ('superscript', 'super-subscript'):
        parts = sorted((p['rect'] for p in facts['components']), key=lambda r: r[0])
        require(len(parts) >= 2, 'No separate base and script ink')
        base = parts[0]
        right = [r for r in parts[1:] if r[0] >= base[0] + base[2] - 1]
        above = [r for r in right if r[1] < base[1] and r[1] + r[3] < base[1] + base[3]]
        below = [r for r in right if r[1] + r[3] > base[1] + base[3] + 1]
        require(above, 'Superscript is not physically above the base')
        if kind == 'super-subscript':
            require(below, 'Secondary subscript is not physically below the base')
        facts.update(baseInk=base, upperScriptInk=above, lowerScriptInk=below)
    elif kind == 'radical':
        tops = [row for row, run in enumerate(facts['longestRowRun'])
                if row < y + h * .5 and run >= max(6, w * .25)]
        radicals = [p for p in facts['components'] if p['rect'][0] <= x + 2
                    and p['rect'][2] >= w * .25 and p['rect'][3] >= h * .6]
        require(tops and radicals, 'Block radical lacks a visible overbar and descending radical stroke')
        facts.update(overbarRows=tops, radicalInk=radicals)
    return facts


def syntax_colors(path):
    from PIL import Image
    counts = Counter()
    with Image.open(path) as image:
        for r, g, b in image.convert('RGB').getdata():
            hue, saturation, value = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if saturation >= .3 and value >= .12:
                counts[int(hue * 12) % 12] += 1
    substantial = [hue for hue, count in counts.items() if count >= 5]
    separated = any(min(abs(a - b), 12 - abs(a - b)) >= 2 for a in substantial for b in substantial)
    require(separated, 'Actual code glyph pixels do not show distinct syntax hues')
    return {'hueBins': dict(sorted(counts.items())), 'nonuniformHighlightingMeasured': True}


def code_state(ui, xid, key, expected, enabled, actions):
    context = wrapping(ui, enabled, actions)
    code, group = context['code'], context['group']
    copied = copy_code(ui, context, expected, key, actions)
    context = ui.wait('code remains visible after copy', lambda: code_context(ui))
    code, group = context['code'], context['group']
    rows = text_ink(ui, xid, code, group)
    bounds = window_rect(ui, xid)
    require(inside(context['copy'].rect, bounds) and inside(context['wrap'].rect, bounds), 'Code controls are clipped')
    # The code group is the viewport evidence; off-mode line end may legitimately be clipped.
    pictures = photograph(ui, xid, key, {'code': group.rect, 'syntax': rows[0]})
    save_json(ui.artifacts / (key + '-accessible.json'), [n.record() for n in context['nodes']])
    return {'wrapChecked': bool(context['wrap'].states & _CHECKED), 'windowRect': list(bounds),
            'groupRect': list(group.rect), 'codeRect': list(code.rect), 'paintedRows': rows, 'copy': copied,
            'accessible': key + '-accessible.json', 'pictures': pictures,
            'syntax': syntax_colors(ui.artifacts / pictures['syntax']['file'])}


def compare_wrap(off, on, narrow=False):
    require(not off['wrapChecked'] and on['wrapChecked'], 'Wrap state did not follow actual checkbox action')
    require(off['windowRect'][2:] == on['windowRect'][2:], 'Window resize cannot prove a wrap toggle')
    require(abs(off['groupRect'][2] - on['groupRect'][2]) <= 1, 'Code viewport width changed during the toggle')
    before, after = off['paintedRows'], on['paintedRows']
    require(len(before) == 2 and len(after) >= len(before), 'Unexpected visible source-line count')
    if narrow:
        require(len(after) > len(before) and on['codeRect'][3] > off['codeRect'][3] + 5,
                'Fixed-width toggle did not add a painted line and grow the code editor')
    return {'sameWindowSize':True, 'sameCodeViewportWidth':True, 'offVisualLines':len(before),
            'onVisualLines':len(after), 'codeHeightDelta':on['codeRect'][3] - off['codeRect'][3],
            'geometryProvesWrap':len(after)>len(before)}


def presentation(ui, xid, key):
    nodes = ui.tree()
    marker = '公式页：' if key == 'normal' else '补充上下标'
    body = text_node(nodes, marker)
    require(body is not None, 'No visible native prose section for math')
    offsets = [i for i, char in enumerate(body.text) if char == '\ufffc']
    kinds = ['fraction', 'superscript', 'radical'] if key == 'normal' else ['super-subscript']
    require(len(offsets) == len(kinds), 'Expected actual inline image objects, not raw TeX or an accessible-name substitute')
    require(not any(token in body.text for token in ('\\frac', '\\sqrt', '$x^2$', '$x_i^2$')),
            'Raw TeX is still the displayed Text content')
    # Crop only the real prose TextArea. This fixture has a known paragraph order;
    # locate ink runs from the screenshot, not from a guessed pixel coordinate.
    with mask_in(ui, xid, body.rect) as whole:
        bx, by = body.rect[:2]
        lines = ink_bands(whole, bx, by)
        if key == 'normal':
            require(len(lines) == 6, 'Expected prose, table, two task lines, inline math and display math: ' + str(lines))
            _, table, checked, unchecked, inline, radical = lines
        else:
            require(lines, 'The supplementary equation has no visible ink')
            inline = lines[0]
        def part(rect):
            x, y, w, h = rect
            return whole.crop((x-bx, y-by, x-bx+w, y-by+h))
        with part(inline) as ink:
            parts = ink_bands(ink, *inline[:2], vertical=True)
        require(len(parts) >= 3, 'Missing equation and sentence terminator in real prose')
        # Both known samples end in <base><script> followed by a full stop.
        crops = {kinds[-1] if key != 'normal' else 'superscript': union(parts[-3:-1])}
        details = {'accessibleName': body.name, 'accessibleText': body.text, 'bodyRect': list(body.rect),
                   'paintedRows': lines, 'mathTextOffsets': offsets}
        if key == 'normal':
            require(len(parts) >= 5, 'Inline fraction and exponent are not distinct')
            crops['fraction'] = max(parts[:-3], key=lambda r:r[3])
            crops['radical'] = radical
            crops['table'] = table
            with part(table) as grid:
                # Three rows, two columns: full-length horizontal and vertical rules.
                hlines = spans([sum(bool(v) for v in grid.crop((0,y,grid.width,y+1)).getdata()) >= .86*grid.width for y in range(grid.height)])
                vlines = spans([sum(bool(v) for v in grid.crop((x,0,x+1,grid.height)).getdata()) >= .86*grid.height for x in range(grid.width)])
            require(len(hlines) >= 4 and len(vlines) >= 3, 'Missing actual table grid boundaries')
            details['tableRules'] = {'horizontal':hlines, 'vertical':vlines}
            for name, rect in [('task-checked', checked), ('task-unchecked', unchecked)]:
                with part(rect) as task:
                    columns = ink_bands(task, *rect[:2], vertical=True)
                require(len(columns) > 1, 'Task marker not distinct from task text')
                crops[name] = columns[0]
            require(crops['task-checked'][0] == crops['task-unchecked'][0], 'Task marker columns do not align')
            crops['tasks'] = union([checked, unchecked])
        details['mathObjects'] = [{'kind':k, 'offset':offset, 'rect':crops[k]} for k,offset in zip(kinds,offsets)]
    pictures = photograph(ui, xid, key + '-presentation', crops)
    details['pictures'] = pictures
    details['mathPixels'] = {kind: math_shape(ui.artifacts / pictures[kind]['file'], kind) for kind in kinds}
    if key == 'normal':
        checked = ink_geometry(ui.artifacts / pictures['task-checked']['file'])
        unchecked = ink_geometry(ui.artifacts / pictures['task-unchecked']['file'])
        require(checked['inkPixels'] > unchecked['inkPixels'] >= 4,
                'Actual checked and unchecked task marker ink was not distinguishable')
        details['taskPixels'] = {'checked': checked, 'unchecked': unchecked}
    save_json(ui.artifacts / (key + '-presentation-accessible.json'), [n.record() for n in nodes])
    details['accessible'] = key + '-presentation-accessible.json'
    return details


def secondary_code(ui, xid, blocks, actions):
    require(len(blocks) == 2 and blocks[0]['code'] != blocks[1]['code'], 'Need two distinct explicitly supplementary blocks')
    ui.window(ui.main.pid, TITLE, 8, 25, 920, 930)
    actions.append({'action': 'resize supplementary fixture', 'width': 920, 'height': 930,
                    'input': 'X11 window-manager resize', 'wrapProof': False})
    for block in blocks:
        wrapping(ui, False, actions, block['marker'])

    def geometry(block):
        context = ui.wait('supplementary native code group', lambda: code_context(ui, block['marker']))
        code = context['code']
        rows = text_ink(ui, xid, code, context['group'])
        return context, {'wrapChecked': bool(context['wrap'].states & _CHECKED),
            'groupRect': list(context['group'].rect), 'codeRect': list(code.rect),
            'copyPath': context['copy'].path, 'wrapPath': context['wrap'].path,
            'paintedLineCount':len(rows), 'paintedRows':rows}

    def capture(key):
        states = [geometry(block)[1] for block in blocks]
        pictures = photograph(ui, xid, key, {str(i): tuple(state['groupRect']) for i, state in enumerate(states)})
        save_json(ui.artifacts / (key + '-accessible.json'), [n.record() for n in ui.tree()])
        return {'states': states, 'pictures': pictures, 'accessible': key + '-accessible.json',
                'windowRect': list(window_rect(ui, xid))}

    result = {'origin': 'separate synthetic source fixture, not W1 and not inference', 'copies': []}
    for i, block in enumerate(blocks):
        context, _ = geometry(block)
        result['copies'].append(copy_code(ui, context, block['code'].encode('utf-8'),
                                         'secondary-' + str(i) + '-off', actions, w1=False))
    before = result['bothOff'] = capture('secondary-both-off')
    require(len({s['copyPath'] for s in before['states']}) == 2 and len({s['wrapPath'] for s in before['states']}) == 2,
            'Supplementary code blocks share a native control')
    wrapping(ui, True, actions, blocks[0]['marker'])
    first = result['firstOn'] = capture('secondary-first-on')
    require(first['windowRect'][2:] == before['windowRect'][2:], 'Supplementary wrap proof resized the window')
    a, b = first['states']
    require(a['wrapChecked'] and not b['wrapChecked'] and a['paintedLineCount'] > before['states'][0]['paintedLineCount']
            and a['codeRect'][3] > before['states'][0]['codeRect'][3] + 5,
            'First code block did not physically wrap independently')
    require(b['codeRect'][2:] == before['states'][1]['codeRect'][2:] and b['paintedLineCount'] == before['states'][1]['paintedLineCount'],
            'Toggling the first block changed the second block layout')
    context, _ = geometry(blocks[0])
    result['copies'].append(copy_code(ui, context, blocks[0]['code'].encode('utf-8'), 'secondary-0-on', actions, w1=False))
    wrapping(ui, True, actions, blocks[1]['marker'])
    both = result['bothOn'] = capture('secondary-both-on')
    a, b = both['states']
    require(both['windowRect'][2:] == before['windowRect'][2:] and a['wrapChecked'] and b['wrapChecked']
            and b['paintedLineCount'] > before['states'][1]['paintedLineCount'] and b['codeRect'][3] > before['states'][1]['codeRect'][3] + 5,
            'Second code block did not physically wrap independently')
    require(a['codeRect'][2:] == first['states'][0]['codeRect'][2:] and a['paintedLineCount'] == first['states'][0]['paintedLineCount'],
            'Toggling the second block changed the first block layout')
    context, _ = geometry(blocks[1])
    result['copies'].append(copy_code(ui, context, blocks[1]['code'].encode('utf-8'), 'secondary-1-on', actions, w1=False))
    result['independentBlockWrapMeasured'] = True
    return result


def terminal(ui, host, xid, key, actions):
    spec = host.ready['sessions'][key]
    ui.choose(spec['id'], spec['title'])
    actions.append({'action': 'select retained source replay', 'case': key, 'sessionId': spec['id'], 'input': 'physical native session-row click'})
    def shown():
        nodes = ui.tree()
        body = text_node(nodes, spec['source'])
        return (nodes, body) if body else None
    nodes, body = ui.wait('once-only retained Chinese terminal text: ' + key, shown, 8)
    occurrences = sum(n.text.count(spec['source']) for n in nodes if n.visible and 'Text' in n.interfaces)
    require(occurrences == 1 and body.text == spec['source'], 'Retained stopped/error prefix is missing, altered, or duplicated')
    visible = [n for n in nodes if n.visible]
    values = {value for n in visible for value in (n.name, n.text) if value}
    require(not any(n.name == '停止' and n.enabled and 'Action' in n.interfaces for n in visible), 'Terminal replay looks stoppable')
    require('助手' in values and 'interrupted' in values, 'Missing actual assistant/interrupted production labels')
    if key == 'error':
        require('发生错误' in values and 'error' in values, 'Missing actual error kind/status production labels')
        end = spec['expectedTerminal']
        require(any(end['errorCode'] in v and end['errorMessage'] in v for v in values), 'Visible error differs from W1 native failure')
    actual = host.observe()
    native = actual['sessions'][key]
    require(native['terminal']['data']['reason']['kind'] == spec['expectedTerminal']['reason'], 'Native terminal reason changed')
    save_json(ui.artifacts / (key + '-native.json'), actual)
    save_json(ui.artifacts / (key + '-accessible.json'), [n.record() for n in nodes])
    pictures = photograph(ui, xid, key + '-terminal', {'prefix': body.rect})
    return {'sourceOccurrences': occurrences, 'visibleSourceText': body.text,
            'visibleKindLabels': sorted(values & {'助手', '发生错误'}),
            'visibleStatusLabels': sorted(values & {'complete', 'interrupted', 'error', 'streaming'}),
            'nativeTerminal': native['terminal'], 'nativeSettlementType': native['settlement']['type'],
            'native': key + '-native.json', 'accessible': key + '-accessible.json', 'pictures': pictures}


def exercise(ui, host, result):
    actions = result['newUiActions']
    ui.start()
    xid = ui.window(ui.main.pid, TITLE, 8, 25, 1500, 930)
    normal = host.ready['sessions']['normal']
    ui.choose(normal['id'], normal['title'])
    actions.append({'action': 'select retained source replay', 'case': 'normal', 'sessionId': normal['id'], 'input': 'physical native session-row click'})
    ui.wait('distinct native W1 code/prose sections', lambda: code_context(ui))
    nodes = ui.tree()
    first, last = text_node(nodes, '流光初照，青山在望。'), text_node(nodes, '落款：星灯。')
    require(first is not None and last is not None and first.identity != last.identity,
            'Expected distinct actual prose elements on both sides of the code block')
    expected = host.ready['code'].encode('utf-8')
    require(sha(expected) == CODE_SHA and host.ready['codeSha256'] == CODE_SHA, 'Not the frozen W1 code')
    result['code'] = {}
    for width, label in ((1500, 'wide'), (920, 'narrow')):
        ui.window(ui.main.pid, TITLE, 8, 25, width, 930)
        actions.append({'action': 'resize shipping window', 'width': width, 'height': 930,
                        'input': 'X11 window-manager resize', 'wrapProof': False})
        off = code_state(ui, xid, label + '-off', expected, False, actions)
        result['code'][label + '-off'] = off
        on = code_state(ui, xid, label + '-on', expected, True, actions)
        result['code'][label + '-on'] = on
        result['code'][label + '-comparison'] = compare_wrap(off, on, narrow=label == 'narrow')
    ui.window(ui.main.pid, TITLE, 8, 25, 1500, 930)
    wrapping(ui, False, actions)
    result['normalPresentation'] = presentation(ui, xid, 'normal')
    for key in ('stopped', 'error'):
        result[key] = terminal(ui, host, xid, key, actions)
    secondary = host.ready['sessions']['secondary']
    ui.choose(secondary['id'], secondary['title'])
    actions.append({'action': 'select non-W1 supplementary fixture', 'case': 'secondary', 'sessionId': secondary['id'],
                    'input': 'physical native session-row click'})
    ui.wait('native secondary super/subscript section', lambda: text_node(ui.tree(), '补充上下标'))
    result['secondaryPresentation'] = presentation(ui, xid, 'secondary')
    (ui.artifacts / 'secondary-source.txt').write_bytes(secondary['source'].encode('utf-8'))
    result['secondaryCode'] = secondary_code(ui, xid, host.ready['secondaryBlocks'], actions)
    result['finalNative'] = host.observe()
    require(result['finalNative']['inferenceRequests'] == result['finalNative']['mutationRequests'] == 0,
            'Replay issued a new inference or session mutation')
    result['status'] = 'passed'


def worker(args, root):
    require(Path.cwd() == root and Path(os.environ['HOME']).parent == root and root.stat().st_mode & 0o077 == 0,
            'Need an owned private working directory and HOME')
    require(args.artifacts.stat().st_mode & 0o077 == 0 and 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ,
            'Need private artifacts and no inherited display')
    for ns in ('net', 'pid'):
        require(os.readlink('/proc/self/ns/' + ns) != os.environ['GXDE_MARKDOWN_OUTER_' + ns.upper()], 'Private namespace missing: ' + ns)
    require({v['ifname'] for v in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))} == {'lo'}, 'Only loopback is permitted')
    result = {'schema': 1, 'status': 'running', 'mode': 'retained-source-replay', 'freshInference': False,
              'newUiActions': [], 'app': {'file': str(args.app), 'sha256': file_sha(args.app)},
              'clipboardReader': {'file': str(args.clipboard_reader), 'sha256': file_sha(args.clipboard_reader)},
              'fixtures': {}, 'privateX11': True, 'privateDbus': True, 'privateHome': True, 'loopbackOnly': True,
              'softwareQt': True, 'streamingReissued': False,
              'scope': 'Post-fix presentation/copy/wrap; original streaming receipts are inputs, not new acceptance or inference'}
    for key in ('normal', 'stopped', 'error'):
        path = args.fixture_dir / key / 'run.json'
        retained = json.loads(path.read_bytes())
        require(result['app']['sha256'] != retained['desktopSha256'], 'Refusing to exercise the old W1 executable')
        source = retained['source'].encode('utf-8')
        (args.artifacts / (key + '-retained-source.txt')).write_bytes(source)
        result['fixtures'][key] = {'file': str(path), 'sha256': file_sha(path), 'sourceSha256': sha(source),
                                   'sourceFile': key + '-retained-source.txt', 'oldDesktopExecuted': False}
    ui = host = None
    with ExitStack() as stack:
        try:
            host = Observer(root / 'host', stack, HERE / 'markdown_presentation_host.mjs')
            result['provenance'] = host.ready['provenance']
            initial = host.observe()
            save_json(args.artifacts / 'initial-native.json', initial)
            boot_display(stack, root)
            work = root / 'gui'; work.mkdir(mode=0o700)
            _private_environment(work)
            ui = Window(args.app, args.clipboard_reader, work, {}, host.ready, args.artifacts)
            stack.callback(ui.close)
            exercise(ui, host, result)
        except Exception as error:
            result['status'] = 'failed'
            result['failure'] = {'type': type(error).__name__, 'message': str(error)}
            if host is not None and host.latest:
                save_json(args.artifacts / 'last-native.json', host.latest)
            if ui is not None and ui.main is not None and ui.main.poll() is None:
                try:
                    save_json(args.artifacts / 'failure-accessible.json', [n.record() for n in ui.tree()])
                    xid = _run('xdotool', 'search', '--all', '--onlyvisible', '--pid', ui.main.pid, '--name', '^' + re.escape(TITLE) + '$')
                    result['failurePicture'] = photograph(ui, xid, 'failure', {})
                except (AssertionError, sp.SubprocessError, ui.accessibility.dbus.DBusException) as capture_error:
                    result['failureCaptureError'] = type(capture_error).__name__
            raise
        finally:
            save_json(args.artifacts / 'result.json', result)
    print('F011 source replay evidence: ' + str(args.artifacts / 'result.json'), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'clipboard-reader', 'artifacts', 'fixture-dir'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    for name in ('app', 'clipboard_reader', 'fixture_dir'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    args.artifacts = args.artifacts.resolve()
    if args.worker:
        worker(args, args.worker.resolve(strict=True))
        return
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix='f011-presentation-', dir=args.artifacts))
    print('Private F011 evidence directory: ' + str(args.artifacts), flush=True)
    with tempfile.TemporaryDirectory(prefix='f011-runtime-') as tmp:
        root = Path(tmp)
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
               'PYTHONDONTWRITEBYTECODE': '1', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
               'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=' + str(root / 'no-system-bus'),
               'GXDE_MARKDOWN_FIXTURE_DIR': str(args.fixture_dir),
               'GXDE_MARKDOWN_OUTER_NET': os.readlink('/proc/self/ns/net'),
               'GXDE_MARKDOWN_OUTER_PID': os.readlink('/proc/self/ns/pid')}
        for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
            path = root / name; path.mkdir(mode=0o700); env[name] = str(path)
        command = ['unshare', '--user', '--map-root-user', '--net', '--mount', '--propagation', 'private',
                   '--pid', '--fork', '--mount-proc', '--kill-child=SIGKILL', 'sh', '-ec',
                   'ip link set lo up; exec dbus-run-session -- "$@"', 'f011-private',
                   sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(root)]
        for name in ('app', 'clipboard_reader', 'artifacts', 'fixture_dir'):
            command += ['--' + name.replace('_', '-'), str(getattr(args, name))]
        started = time.monotonic()
        try:
            completed = sp.run(command, env=env, cwd=root, check=False, timeout=240)
            save_json(args.artifacts / 'launcher.json', {'returncode': completed.returncode,
                      'elapsedSeconds': round(time.monotonic() - started, 3), 'isolatedWorker': True})
            require(completed.returncode == 0, 'F011 private worker failed; inspect ' + str(args.artifacts))
        except sp.TimeoutExpired:
            save_json(args.artifacts / 'launcher.json', {'status': 'timeout', 'timeoutSeconds': 240})
            raise


if __name__ == '__main__':
    main()
