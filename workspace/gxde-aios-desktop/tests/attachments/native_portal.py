"""Physical actions on the shipping --portal window in verify.py's isolated display."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import subprocess as sp

from PIL import ImageGrab
import os

from desktop import _CHECKED, _Desktop, _private_environment, _run
from verify import line, require, stop


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class Portal(_Desktop):
    def __init__(self, args, root):
        work = root/'portal'; work.mkdir(mode=0o700)
        _private_environment(work)
        super().__init__(args.app, args.source, work, {}, {}, args.artifacts)
        # Portal scenarios address the shipping Chinese UI; leave helper processes in the launcher locale.
        self.env.update(LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')

    def launch(self):
        with (self.artifacts/'desktop.log').open('ab') as log:
            self.main = sp.Popen([self.app, '--portal'], cwd=self.work, env=self.env,
                                 stdout=log, stderr=log)
        self.wait('shipping portal process', lambda: (Path('/proc')/str(self.main.pid)/'exe').resolve() == self.app)
        self.xid = self.window(self.main.pid, '传送门 · GXDE AIOS', 12, 32, 1400, 910)
        self.find('添加文本', action=True)

    def controls(self, name):
        return [n for n in self.nodes() if n.name == name and 'Action' in n.interfaces and n.enabled]

    @staticmethod
    def dialog_label(node):
        # Qt translates standard controls independently of the application. AT-SPI may keep its mnemonic.
        return re.sub(r'\([A-Za-z]\)$', '', node.name.replace('&', '').rstrip(':：'))

    def filename_editor(self):
        return self.wait('native QFileDialog filename editor', lambda: next((n for n in self.nodes()
            if n.enabled and 'EditableText' in n.interfaces
            and self.dialog_label(n) in ('File name', '文件名称', '文件名')), None), 6)

    def dialog_button(self, label):
        texts = {'Save': '保存', 'Cancel': '取消', 'Yes': '是', 'No': '否'}
        def lookup():
            matches = [n for n in self.nodes() if n.enabled and 'Action' in n.interfaces
                       and self.dialog_label(n) in (label, texts[label])]
            require(len(matches) <= 1, 'Ambiguous native dialog button: ' + label)
            return matches[0] if matches else None
        return self.wait('native dialog button ' + label, lookup, 5)

    def click_dialog_button(self, label):
        node = self.dialog_button(label)
        x, y, width, height = node.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        return node.name

    def checked(self):
        return {n.name[3:] for n in self.nodes() if n.name.startswith('选择 ') and n.states & _CHECKED}

    def menu_item(self, label):
        items = [n for n in self.accessibility.nodes(self.main.pid, menu_item=label) if n.visible and n.enabled]
        require(len(items) <= 1, 'Ambiguous visible menu item: '+label)
        return items[0] if items else None

    def action(self, item, label, *, selected=False):
        if selected:
            # Same-title entries have distinct checked rows. Find the menu in that row, not by global name.
            nodes = self.nodes()
            check, = [n for n in nodes if n.name == '选择 '+item and n.states & _CHECKED]
            def contains(parent, child):
                x,y,w,h = parent.rect; a,b,c,d = child.rect
                return x <= a+c//2 < x+w and y <= b+d//2 < y+h
            row, = [n for n in nodes if n.name == item and contains(n,check)]
            button, = [n for n in nodes if n.name == '内容操作 '+item and n.enabled and contains(row,n)]
            x,y,w,h = button.rect
            _run('xdotool','mousemove',x+w//2,y+h//2,'click',1)
        else:
            self.click('内容操作 '+item)
        x,y,w,h = self.wait('row menu action '+label, lambda:self.menu_item(label), 5).rect
        _run('xdotool','mousemove',x+w//2,y+h//2,'click',1)

    @contextmanager
    def offer(self, mode, path):
        owner = sp.Popen([self.source,mode,path],env=self.env,stdout=sp.PIPE,stderr=sp.DEVNULL)
        try:
            require(line(owner.stdout.fileno(),5)=='ready','Private clipboard producer did not acquire the selection')
            yield
        finally:
            stop(owner)

    def stage_text(self, text, name):
        file=self.work/'manual-input.txt'; file.write_bytes(text.encode('utf-8'))
        with self.offer('--offer-text',file):
            self.click('添加文本'); self.click('待暂存文本',action=False); self.key('ctrl+v')
            self.click('保存'); self.find('内容操作 '+name,action=True)

    def stage_file(self, path):
        with self.offer('--offer-file', path):
            self.click('暂存区批量操作')
            item = self.wait('paste in staging actions', lambda: self.menu_item('粘贴原始图片、文件或文本'))
            x, y, width, height = item.rect
            _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
            self.find('内容操作 '+path.name, action=True)

    def clipboard(self):
        return json.loads(sp.check_output([self.source,'--read-copy'],env=self.env,timeout=4))

    def capture(self, key):
        info = _run('xwininfo','-id',self.xid)
        x,y,w,h = (int(re.search(r'^\s*'+s+r':\s*(-?\d+)',info,re.M)[1]) for s in
                   ('Absolute upper-left X','Absolute upper-left Y','Width','Height'))
        require(int(_run('xdotool','getwindowpid',self.xid))==self.main.pid and min(x,y)>=0 and min(w,h)>0,
                'Screenshot must be restricted to the mapped private Portal')
        path = self.artifacts/(key+'.png')
        with ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
        return {'file':path.name,'sha256':digest(path),'rect':[x,y,w,h]}
