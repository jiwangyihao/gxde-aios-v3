#!/usr/bin/env python3
"""Installed Portal: text must be painted in the selected staging row, not in another panel."""
import os
from pathlib import Path
import sys
import time

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import manual_frame_x11 as m


class RowJourney(m.Journey):
    def observe_row(self, phase):
        name = self.original.name
        item = self.saved['items'][0]
        m.require(self.selected(), 'Expected the original row to be selected')
        check = self.find('选择 ' + name)
        matches = [n for n in self.nodes() if (n.name == name or n.name.startswith(name + "，"))
                   and n.visible and m.inside(check.rect, n.rect)]
        m.require(len(matches) == 1, 'Missing or ambiguous staging row enclosing the selected checkbox')
        row = matches[0]
        window, client = self.window(), self.input.frame()
        rect = self.native_rect(row.rect, window, client)
        controls = {}
        for key, label in [('select', '选择 '), ('type', '暂存内容类型 '), ('pin', '固定 '),
                           ('more', '内容操作 '), ('drag', '拖出原始内容 ')]:
            node, = [n for n in self.nodes() if n.name == label + name and m.inside(n.rect, row.rect)]
            bounds = self.native_rect(node.rect, window, client)
            m.require(m.inside(bounds, rect) and all(not all(m.intersect([bounds, old])[2:])
                      for old in controls.values()), 'Row hit targets overlap or escape the delegate')
            controls[key] = bounds
        snap = self.input.snapshot(phase)
        x, y, width, height = rect
        scale = self.report['display']['qtScaleFactor']
        pad = round(3 * scale)
        if self.report['scene'].endswith('-narrow'):
            text_box = [x + pad, y + pad, x + width - pad, min(c[1] for c in controls.values())]
        else:
            icon = controls['type']
            text_box = [icon[0] + icon[2], y + pad, controls['pin'][0], y + height - pad]
        with Image.open(m.w.OUTPUT / snap['image']['file']) as screen:
            m.require(m.inside(rect, [0, 0, *screen.size]), 'Row is clipped at the screen edge')
            screen.crop((x, y, x + width, y + height)).save(m.w.OUTPUT / (phase + '-row.png'))
            m.require(text_box[2] > text_box[0] and text_box[3] > text_box[1], 'No room for row text')
            band = screen.crop(text_box).convert('L')
            band.save(m.w.OUTPUT / (phase + '-labels.png'))
            # Two distinct ink bands in the labels-only portion; no icon, tooltip or accessible text counts.
            mask = band.point(lambda p: 255 if p < 142 else 0)
            ranges = []
            for ly in range(mask.height):
                ink = mask.crop((0, ly, mask.width, ly + 1)).getbbox()
                if not ink or ink[2] - ink[0] < 4 * scale:
                    continue
                if ranges and ranges[-1][1] == ly:
                    ranges[-1][1] += 1
                else:
                    ranges.append([ly, ly + 1])
            bands = [v for v in ranges if v[1] - v[0] >= 4 * scale]
            m.require(len(bands) >= 2, 'Name and type are not both painted inside the row: ' + repr(bands))
        self.audit(phase)
        self.report['rows'].append({'phase': phase, 'id': item['id'], 'name': name, 'kind': item['kind'],
                                   'row': rect, 'controls': controls, 'textBox': text_box, 'inkBands': bands,
                                   'screenshot': snap['image']['file'], 'rowCrop': phase + '-row.png',
                                   'labelsCrop': phase + '-labels.png', 'selected': self.selected(),
                                   'focused': [n.name for n in self.nodes() if n.states & m.FOCUSED]})

    def select_with_keyboard(self):
        name = self.original.name
        select = '选择 ' + name
        self.input.click(self.reveal(select), self.window())
        self.wait('unchecked original', lambda: not self.selected())
        self.tab_to(select)
        self.input.key('space')
        self.wait('keyboard selected original', self.selected)
        # Keep checkbox focus without triggering row tooltips or the panel's leave timer.
        title = self.visible(self.find('暂存区', 'Text'), body=True)
        self.commands.run('xdotool', 'mousemove', *title['point'])

    def surrounding_controls(self):
        name = self.original.name
        for pinned, label in ((True, '固定 '), (False, '取消固定 ')):
            self.input.click(self.reveal(label + name), self.window())
            def observed_pin():
                snap = self.host.observe('pin-state')['snapshot']
                it, = snap['items']
                m.require(it['id'] == self.saved['items'][0]['id'] and it['name'] == name,
                          'Pin changed item identity or original name')
                return snap if it['pinned'] == pinned else None
            after_pin = self.wait('pin toggle', observed_pin)
        self.input.click(self.reveal('内容操作 ' + name), self.window())
        self.find('移除暂存记录')
        self.input.key('Escape')
        self.wait('row menu dismissed', lambda: not any(n.visible and n.name == '移除暂存记录' for n in self.nodes()))
        handle, = [n for n in self.nodes() if n.name == '拖出原始内容 ' + name]
        px, py = self.input.point(handle, self.window())
        self.commands.run('xdotool', 'mousemove', px, py, 'mousedown', 1)
        try:
            for dx in (4, 12, 24, 40, 56):
                self.commands.run('xdotool', 'mousemove', px - dx, py)
                time.sleep(.04)
            owner = self.wait('native drag from handle', self.input.native.selection, 4)
            self.commands.run('xdotool', 'key', 'Escape')
        finally:
            self.commands.run('xdotool', 'mouseup', 1)
        final = self.host.observe('after-cancel')['snapshot']
        m.require(final == after_pin and self.selected(), 'Menu or cancelled drag changed the unpinned original or selection')
        self.report['hits'] = {'checkbox': 'click then Space', 'pin': 'pin/unpin acknowledged', 'more': 'menu/Escape',
                               'drag': 'Xdnd selection then cancel', 'xdndOwner': owner, 'finalSnapshot': final}

    def exercise(self):
        self.launch()
        self.stage()
        self.select_with_keyboard()
        self.observe_row('selected')
        action = self.reveal(m.INFO)
        self.action_object, _ = self.reference(m.INFO, 'Action')
        self.input.click(action, self.window())
        for gesture in ('Close', 'Escape'):
            self.result('result-before-' + gesture.lower())
            editor = self.find(m.EDITOR, 'Text')
            m.require(self.original.name in editor.text, 'Wrong file information opened')
            self.dismiss(gesture, gesture.lower())
            self.observe_row('after-' + gesture.lower())
            if gesture == 'Close':
                self.input.key('space')
        self.surrounding_controls()


def main():
    os.umask(0o077)
    report = dict(status='failed', scene=os.environ['W7_PORTAL_SCENE'], children=[], commands=[], infrastructure=[],
                  steps=[], checkpoints=[], cleanupErrors=[], evidenceErrors=[], rows=[], results=[])
    proof = m.w.Proof(report)
    j = RowJourney(proof, report)
    try:
        m.ack.Proof.prepare_display(proof, scenes=('staging-row-roomy', 'staging-row-narrow'))
        (m.w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        j.exercise()
        m.require(m.w.file_record(j.original, m.w.PROFILE) == j.before, 'Original file changed')
        report['status'] = 'passed'
    except Exception as e:
        report['error'] = m.safe_error(e)
        j.failure_evidence()
    finally:
        proof.cleanup()
        if j.accessibility is not None:
            j.accessibility.close()
        if j.input is not None:
            j.input.close()
        m.w.save(m.w.OUTPUT / 'row-result.json', report)
    if report['status'] != 'passed' or report['cleanupErrors']:
        print(report.get('error', report['cleanupErrors']), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
