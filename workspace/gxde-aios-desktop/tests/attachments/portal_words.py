"""F042: verify actual Portal word chips against the retained independent UTF-16 samples."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp

from PIL import ImageGrab
from desktop import _ACCESSIBLE, _CHECKED, _run
from native_portal import Portal, digest
from verify import require

PORTAL, DRAFT, READER = '传送门 · GXDE AIOS', '添加文本或链接', '分词'


class WordPortal(Portal):
    def window_id(self, title):
        hit = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.main.pid),
                      '--name', '^' + re.escape(title) + '( [—–-] 小埃同学)?$'], capture_output=True, timeout=3)
        ids = hit.stdout.split()
        require(hit.returncode in (0, 1) and len(ids) <= 1, 'Ambiguous owned window: ' + title)
        return int(ids[0]) if ids else None

    def active(self, title):
        return self.wait('active ' + title, lambda: window if (window := self.window_id(title))
                         and int(_run('xdotool', 'getactivewindow')) == window else None)

    def launch(self):
        self.dsh = self.work / 'dsh'
        self.dsh.mkdir(mode=0o700)
        self.env['DSH_HOME'] = str(self.dsh)
        with (self.artifacts / 'desktop.log').open('ab') as log:
            self.main = sp.Popen([self.app, '--portal'], cwd=self.work, env=self.env, stdout=log, stderr=log)
        self.xid = self.active(PORTAL)
        require(Path('/proc', str(self.main.pid), 'exe').samefile(self.app), 'Not the installed Portal')
        _run('xdotool', 'windowsize', '--sync', self.xid, 1120, 860, 'windowmove', self.xid, 50, 50,
             'mousemove', '--window', self.xid, 80, 15)
        self.find('添加文本', action=True)

    def index(self):
        files = list((self.dsh / 'gxde/portal/hosts').glob('*/index.json'))
        require(len(files) <= 1, 'More than one staging authority')
        return files[0].read_bytes() if files else b''

    def paste_original(self, path, text):
        previous = self.index()
        old = json.loads(previous)['buckets'][0] if previous else {'revision': 0, 'items': []}
        with self.offer('--offer-file' if text is None else '--offer-text', path):
            self.active(PORTAL)
            self.key('ctrl+v')
            def admitted():
                raw = self.index()
                if raw == previous:
                    return None
                bucket, = json.loads(raw)['buckets']
                require(bucket['revision'] == old['revision'] + 1, 'Unexpected staging revision')
                ids = {row['id'] for row in old['items']}
                row, = (row for row in bucket['items'] if row['id'] not in ids)
                require(row['name'] == path.name if text is None else row['text'] == text,
                        'Clipboard admission changed the original')
                return row
            row = self.wait('durably staged original', admitted)
        self.wait('new entry selected', lambda: any(n.name == '选择 ' + row['name'] and n.states & _CHECKED
                                                   for n in self.nodes()))
        self.click('本地分词')

    def chips(self):
        # Walk only this native dialog, in accessibility/visual order. Description
        # comes from the actual delegate, never inferred from the fixture or label.
        access = self.accessibility
        bus, root = access._root(self.main.pid)
        prop = 'org.freedesktop.DBus.Properties'
        def get(path, name):
            return str(access._call(bus, path, prop, 'Get', _ACCESSIBLE, name))
        def children(path):
            return [str(p) for b, p in access._call(bus, path, _ACCESSIBLE, 'GetChildren') if not b or str(b) == bus]
        owner, = (p for p in children(root) if get(p, 'Name') == READER)
        pending, words = [owner], []
        while pending:
            path = pending.pop()
            if access._call(bus, path, _ACCESSIBLE, 'GetRoleName') == 'check box':
                bounds = re.fullmatch(r'原文 UTF-16：\[(\d+), (\d+)\)', get(path, 'Description'))
                require(bounds, 'Word chip did not expose its source range')
                words.append({'text': get(path, 'Name'), 'start': int(bounds[1]), 'end': int(bounds[2])})
            else:
                pending.extend(reversed(children(path)))
        return words

    def raw_clipboard(self):
        return sp.check_output([self.source, '--read-clipboard'], env=self.env, timeout=4)

    def screenshot(self, window, key):
        geom = _run('xwininfo', '-id', window)
        x, y, w, h = (int(re.search(r'^\s*' + name + r':\s*(-?\d+)', geom, re.M)[1]) for name in
                      ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))
        require(int(_run('xdotool', 'getwindowpid', window)) == self.main.pid, 'Wrong capture owner')
        dest = self.artifacts / (key + '.png')
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY'], bbox=(x, y, x+w, y+h)) as image:
            image.save(dest)
        return {'file': dest.name, 'sha256': digest(dest), 'rect': [x, y, w, h]}


def exercise_words(args, root):
    fixture = json.loads(Path(__file__).with_name('word-cases.json').read_bytes())
    ui = WordPortal(args, root)
    result = {'feature': 'F042', 'status': 'incomplete', 'entry': '--portal', 'privateX11': True,
              'desktopSha256': digest(args.app), 'sourceReceiptSha256': fixture['sourceReceiptSha256'], 'cases': {}}
    try:
        ui.launch()
        result['window'] = {'pid': ui.main.pid, 'xid': ui.xid}
        sentinel = ui.work / 'clipboard-sentinel'
        sentinel.write_bytes(b'F042 clipboard sentinel')
        for key, case in fixture['cases'].items():
            source = ' ' * case.get('leadingSpaces', 0) + case['source']
            raw, units = source.encode(), source.encode('utf-16-le')
            require(hashlib.sha256(raw).hexdigest() == case['sha256'], 'Changed reference input: ' + key)
            path = ui.work / (key + '.txt'); path.write_bytes(raw)
            editor = not source and case['kind'] == 'text'
            if editor:
                ui.key('ctrl+n'); parent = ui.active(DRAFT)
                require(not ui.find('待暂存文本').text, 'Expected empty input')
                ui.click('分词预览')
            else:
                parent = ui.xid
                ui.paste_original(path, source if case['kind'] == 'text' else None)
            child = ui.active(READER)
            require(int(re.search(r'0x[\da-fA-F]+', _run('xprop', '-id', child, 'WM_TRANSIENT_FOR'))[0], 16) == parent,
                    'Word reader has the wrong transient parent')
            before = ui.index(); ui.find('已选 0 个'); words = ui.chips()
            require(words == case['words'], key + ': actual word labels, order or ranges differ: ' + repr(words))
            for word in words:
                a, b = word['start'], word['end']
                require(0 <= a < b <= len(units)//2 and units[a*2:b*2].decode('utf-16-le') == word['text'],
                        key + ': observed chip does not slice the original UTF-16 input')
            with ui.offer('--offer-text', sentinel):
                ui.click('复制选中'); ui.find('还没有选中词语')
                require(ui.raw_clipboard() == sentinel.read_bytes(), 'Empty selection changed the clipboard')
                ui.click('全选'); ui.find('已选 %d 个' % len(words))
                if words:
                    ui.click('复制选中'); ui.find('已复制 %d 个' % len(words))
                    require(ui.raw_clipboard() == ' '.join(w['text'] for w in words).encode(), 'Copy lost original order or duplicates')
                ui.click('清空'); ui.find('已选 0 个')
            result['cases'][key] = {'entry': 'empty local text preview' if editor else 'selected staged ' + case['kind'],
                                     'inputSha256': digest(path), 'sourceUtf16Length': len(units)//2,
                                     'words': words, 'screen': ui.screenshot(child, key)}
            ui.key('Escape'); ui.active(DRAFT if editor else PORTAL)
            if editor:
                require(not ui.find('待暂存文本').text, 'Preview changed the input'); ui.click('取消'); ui.active(PORTAL)
            require(ui.index() == before and digest(path) == case['sha256'], 'Local analysis changed staging or its input')
        for key, bad in (('invalid-utf8', bytes.fromhex('ff fe 20 41')), ('truncated-utf8', b'word\xe4\xb8')):
            path = ui.work / (key + '.txt'); path.write_bytes(bad)
            ui.paste_original(path, None)
            message = ui.wait('strict UTF-8 rejection', lambda: next((n.name for n in ui.nodes()
                              if '此文件不是有效 UTF-8 文本' in n.name), None))
            require(not ui.window_id(READER) and path.read_bytes() == bad, 'Invalid input produced a result or changed bytes')
            result['cases'][key] = {'inputHex': bad.hex(), 'error': message, 'screen': ui.screenshot(ui.xid, key)}
        result['status'] = 'passed'
    except Exception as error:
        result['error'] = {'type': type(error).__name__, 'message': str(error)[:800]}
        raise
    finally:
        ui.close()
        (args.artifacts/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
