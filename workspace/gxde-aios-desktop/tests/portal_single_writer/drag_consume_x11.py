#!/usr/bin/env python3
"""A shipping Portal drag, an independent XDND receiver and the authenticated single writer."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import remove_ack_x11 as ack
from attachments.verify import require

w = ack.w


class Target:
    def __init__(self, proof, case, mode, mime):
        self.proof = proof
        self.child = proof.children.start(['/mnt/drag-target', mode, case, mime], protocol=True,
            env=dict(proof.ui.env, F035_PRIVATE_DISPLAY=os.environ['DISPLAY'], F035_CASE_ROOT=str(case.parent)))
        self.events = []
        self.buffer = b''
        self.ready = self.expect('ready')
        require(self.ready['pid'] == self.child.pid and self.child.pid != proof.ui.main.pid,
                'Receiver must be a separate native process')

    def expect(self, kind):
        deadline = time.monotonic() + 7
        while True:
            while b'\n' not in self.buffer:
                left = deadline-time.monotonic()
                fd = self.child.stdout.fileno()
                require(left > 0 and select.select([fd], [], [], left)[0], 'Receiver did not report ' + kind)
                chunk = os.read(fd, 4096)
                require(chunk and len(self.buffer)+len(chunk) <= 16384, 'Receiver closed or emitted an invalid frame')
                self.buffer += chunk
            record, self.buffer = self.buffer.split(b'\n', 1)
            event = json.loads(record)
            require(event['pid'] == self.child.pid and event['event'] != 'error', 'Wrong or failed target')
            self.events.append(event)
            if event['event'] == kind:
                return event

    def finish(self):
        self.child.stdin.write(b's'); self.child.stdin.flush()
        summary = self.expect('summary')
        self.child.stdin.write(b'q'); self.child.stdin.flush()
        require(self.proof.children.finish(self.child, 'target-requested-exit') == 0, 'Receiver did not exit cleanly')
        return summary


class Proof(ack.Proof):
    def host(self):
        # Normal, delivered response only. The recorder observes the stock handler;
        # arming it neither initiates a delete nor supplies a receipt to the drag source.
        host = ack.Host(self.children, 'present', len(self.hosts)+1,
                        env=dict(os.environ, W7_PORTAL_SCENE='remove-ack-normal'))
        self.hosts.append(host)
        return host

    def snapshot(self, phase, items):
        view = self.service.observe(phase)
        expected = {'scope': self.scope, 'revision': self.revision, 'items': items}
        require(view['carrier']['status'] == 200 and view['carrier']['body'] == {'ok': True, 'snapshot': expected}
                and view['snapshot'] == self.disk() == expected, 'Unexpected service, carrier or durable snapshot: '+phase)
        writes = ack.mutations(view)
        require([(r['op'], r['expectedRevision'], r['status']) for r in writes] == self.operations
                and not ack.mutations(view, 'observer') and not ack.mutations(view, 'peer'), 'Unexpected mutation: '+phase)
        require(view['modelRequests'] == 0, 'Portal-only gesture initiated a model request')
        self.ui.expect_rows([row['name'] for row in items])
        require(all(w.file_record(p, self.original_dir) == self.before[p.name] for p in self.files.values()),
                'The original on disk was altered')
        self.ui.legacy_unchanged(phase)
        self.report['checkpoints'].append({'phase':phase, 'revision':self.revision,
                                         'ids':[row['id'] for row in items], 'qtWrites':writes})
        return view

    def return_to_header(self):
        # Only the expanded panel presents pin actions and delivery notices.
        x, y, width, height = self.ui.find('暂存区').rect
        self.ui.commands.run('xdotool', 'mousemove', x + width // 2, y + height // 2)

    def pin(self, enabled):
        key = ('固定 ' if enabled else '取消固定 ') + self.item['name']
        self.return_to_header()
        self.ui.click(key)
        self.ui.find(('取消固定 ' if enabled else '固定 ') + self.item['name'], action=True)
        phase = 'pinned' if enabled else 'unpinned'
        view = self.service.observe('ui-'+phase)
        changed = view['snapshot']['items'][0]
        require(changed['pinned'] is enabled and {k:v for k,v in changed.items() if k not in ('pinned','updatedAt')} ==
                {k:v for k,v in self.item.items() if k not in ('pinned','updatedAt')}, 'Pin changed a different identity')
        self.item=changed
        self.operations.append(('update',self.revision,200));self.revision+=1
        self.snapshot(phase,[self.item,self.guard])

    def gesture(self, phase, mode, *, consume=False, mime='text/uri-list'):
        ui=self.ui
        before_storage=w.business_storage()
        if consume:
            self.service.control('arm-remove',itemIds=[self.item['id']],expectedRevision=self.revision)
        target=Target(self,self.case,mode,mime)
        target_x,target_y=target.ready['x'],target.ready['y']
        name='拖出原始内容 '+self.item['name']
        compact_file = consume and mime == 'text/uri-list'
        if compact_file:
            ui.wait('idle staging list', lambda: not any(n.name == '暂存区批量操作' for n in ui.nodes()))
            ui.capture('idle-before-file-drag')
        nodes=[n for n in ui.nodes() if n.name==name and n.enabled]
        require(len(nodes)==1,'No unique visible production drag handle')
        x,y,width,height=nodes[0].rect; x+=width//2; y+=height//2
        require(int(ui.commands.text('xdotool','getwindowpid',target.ready['window']))==target.child.pid,
                'Landing surface does not belong to independent receiver')
        w.event('production-gesture', case=phase, itemId=self.item['id'], sourcePid=ui.main.pid,
                targetPid=target.child.pid, targetXid=target.ready['window'], start=[x,y], end=[target_x,target_y])
        ui.commands.run('xdotool','mousemove',x,y)
        if compact_file:
            time.sleep(.45)  # Allow ordinary hover expansion to finish if the grip lost its target.
            require(ui.find(name).rect == nodes[0].rect, 'Compact grip moved before the press')
            ui.capture('compact-grip-hover')
        ui.commands.run('xdotool','mousedown',1)
        try:
            ui.commands.run('xdotool','mousemove',x-24,y,'sleep','.20','mousemove',target_x-9,target_y,
                            'sleep','.12','mousemove',target_x,target_y)
            hover=target.expect('hover')
            require(hover['willing'] and hover['target']==target.ready['window'],'Receiver did not negotiate Copy')
            if mode == 'cancel':
                # --clearmodifiers releases button 1 before sending Escape, causing a drop.
                ui.commands.run('xdotool', 'key', 'Escape')
        finally:
            ui.commands.run('xdotool','mouseup',1)
        if mode != 'cancel':
            outcome = target.expect('terminal')
            require(outcome['source'] == hover['source'] and outcome['target'] == hover['target'],
                    'Completion belongs to a different drag')
        if compact_file:
            self.return_to_header()
        if consume:
            ui.notice('已确认移除');items=[self.guard];self.operations.append(('remove',self.revision,200));self.revision+=1
        else:
            if mode=='accept':ui.notice('目标已确认收件','已保留')
            else:ui.notice('拖动已取消或目标未接收')
            items=[self.item,self.guard]
        summary = target.finish()
        w.event('receiver-outcome', case=phase, itemId=self.item['id'], **summary)
        require(summary['hovered'] and summary['source'] == hover['source'] and summary['target'] == hover['target'],
                'Receiver summary belongs to a different offer')
        require(summary['terminal'] == (mode != 'cancel'), 'Unexpected terminal delivery after cancellation')
        want_read=mode in ('accept','read-reject')
        file_read = want_read and mime == 'text/uri-list'
        require((summary['drops'],summary['fileReads'],summary['eofReads'],summary['accepts']) ==
                (int(mode!='cancel'),int(file_read),int(file_read),int(mode=='accept')), 'Receiver action differs: '+phase)
        require(summary['selectionRequests']==int(want_read) and summary['selectionReceived']==want_read
                and summary['finishedSent']==(mode!='cancel'), 'Missing or unexpected native completion: '+phase)
        received=self.case/'received.bin'
        if want_read:
            expected=self.before[self.files['selected'].name]
            require(summary['format']==mime and summary['sha256']==expected['sha256'] and
                    summary['byteLength']==expected['byteLength'] and received.read_bytes()==self.files['selected'].read_bytes(),
                    'Native receiver bytes do not match the offered original')
            if file_read:
                received.unlink()  # The file-URI scene reuses this receiver path for separate gestures.
        else:require(not received.exists(), 'A cancelled target read or saved the original')
        view=self.snapshot(phase,items)
        if consume:
            row=ack.mutations(view)[-1];receipt=view['removeAck']['receipt']
            require(row['itemIds']==[self.item['id']] and receipt['itemIds']==row['itemIds'] and
                    receipt['delivery']=='delivered' and receipt['order']==row['order'] and receipt['sentBytes']>0,
                    'No matching acknowledged service removal for the dragged ID')
            self.report['removeReceipt']={k:receipt[k] for k in ('delivery','order','itemIds','expectedRevision','revision','status')}
        else:require(w.business_storage()==before_storage,'Non-consuming drag rewrote durable staging')
        self.report['gestures'].append({'phase':phase, 'target':summary,'sourceId':self.item['id'],
                                       'sourcePinned':self.item['pinned'],'remainingIds':[i['id'] for i in items]})

    def raw_mime(self, kind):
        ui = self.ui
        guard = 'F035 guard ' + secrets.token_hex(6)
        ui.add_text(guard, [guard])
        self.guard, = self.service.observe('stage-guard')['snapshot']['items']
        self.operations.append(('stage', self.revision, 200)); self.revision += 1
        self.files, self.before = {}, {}
        self.snapshot('saved-guard', [self.guard])
        # No expected bytes, digest, or source filename goes to the receiver.
        self.original_dir = ui.work / 'raw-mime-inputs'
        self.original_dir.mkdir(mode=0o700)
        if kind == 'text':
            mime, filename = 'text/plain', 'source.txt'
            path = self.original_dir / filename
            text = 'F035 暂存 é ' + secrets.token_hex(8)
            path.write_text(text, encoding='utf-8')
            ui.add_text(text, [text, guard])
        else:
            from PIL import Image, PngImagePlugin
            mime, filename = 'image/png', 'source.png'
            path = self.original_dir / filename
            metadata = PngImagePlugin.PngInfo()
            metadata.add_text('F035', secrets.token_hex(8))
            with Image.new('RGB', (7, 5)) as image:
                image.putdata([(i * 7 % 256, i * 13 % 256, i * 31 % 256) for i in range(35)])
                image.save(path, pnginfo=metadata)
            with ui.offer('--offer-png', path):
                ui.click('粘贴原始图片、文件或文本')
                ui.wait('image acknowledged in the actual Portal', lambda: len(ui.rows()) == 2)
        self.files['selected'] = path
        original = self.before[filename] = w.file_record(path, self.original_dir)
        self.item, retained = self.service.observe('stage-'+kind)['snapshot']['items']
        require(retained == self.guard and self.item['id'] != retained['id'] and
                self.item['kind'] == kind and not self.item['pinned'], 'Wrong new item or guard')
        if kind == 'text':
            require(self.item['text'] == text, 'Saved text differs from source')
        else:
            require(self.item['mediaType'] == mime and self.item['blob'] ==
                    {k: original[k] for k in ('sha256', 'byteLength')}, 'Stored PNG differs from source')
        self.operations.append(('stage', self.revision, 200)); self.revision += 1
        self.snapshot('saved-'+kind, [self.item, self.guard])
        self.gesture('accept-'+kind, 'accept', consume=True, mime=mime)
        # Publish the source sample for comparison only after the receiver has exited.
        shutil.copyfile(path, w.OUTPUT / filename)
        self.report['rawPayloads'] = {mime: {'id': self.item['id'], 'guard': self.guard['id'],
            'sha256': original['sha256'], 'bytes': original['byteLength'], 'sourceSample': filename,
            'receivedSample': str((self.case/'received.bin').relative_to(w.OUTPUT)),
            'removeReceipt': self.report['removeReceipt']}}

    def run(self):
        self.service=self.host()
        self.ui=ui=ack.UI(self.children,self.report)
        ui.launch(self.service)
        initial=self.service.initial['snapshot'];self.scope=initial['scope'];self.revision=0;self.operations=[]
        require(initial['revision']==0 and not initial['items'] and not w.business_storage(),'Not a fresh service bucket')
        self.case=w.OUTPUT/'F035'/'owned-cases'/'one';self.original_dir=self.case/'desk/originals'
        self.original_dir.mkdir(mode=0o700,parents=True)
        scene = os.environ['W7_PORTAL_SCENE']
        if scene != 'drag-consume':
            self.raw_mime(scene.removeprefix('drag-consume-'))
            ui.close_qt(); self.service.close()
            return
        self.files={key:self.original_dir/(key+'.txt') for key in ('guard','selected')}
        self.before={};entries=[]
        for key,path in self.files.items():
            path.write_bytes(('Private '+key+' '+secrets.token_hex(6)+'\n').encode())
            self.before[path.name]=w.file_record(path,self.original_dir)
        for key,path in self.files.items():
            ui.stage_file(path)
            staged=self.service.observe('stage-'+key)['snapshot'];entry=staged['items'][0]
            require(entry['kind']=='file' and entry['name']==path.name and not entry['pinned'] and
                    entry['mediaType']=='application/vnd.gxde.portal-local-reference+json','Expected an authenticated local file reference')
            entries.insert(0,entry);self.operations.append(('stage',self.revision,200));self.revision+=1
            self.snapshot('saved-'+key,entries)
        self.item,self.guard=entries
        require(self.item['id']!=self.guard['id'],'Original and guard have the same ID')
        self.report['source']={'id':self.item['id'],'guardId':self.guard['id'],'sha256':self.before[self.files['selected'].name]['sha256']}
        # Only this owned file is offered. Never take data from another application.
        ui.click('拖出原始内容 '+self.item['name'],action=False)
        self.gesture('cancel','cancel')
        self.pin(True);self.gesture('accept-pinned','accept')
        self.pin(False);self.gesture('read-then-reject','read-reject');self.gesture('accept-unpinned','accept',consume=True)
        hot=[ui.main.pid,self.service.child.pid];ui.close_qt();self.service.close();durable=w.business_storage()
        self.service=self.host();ui.launch(self.service);self.operations=[]
        self.snapshot('cold-qt-and-host',[self.guard]);cold=[ui.main.pid,self.service.child.pid]
        require(all(before!=after for before,after in zip(hot,cold)) and w.business_storage()==durable,
                'Cold read changed data or reused an old process')
        self.report['cold']={'before':hot,'after':cold,'ids':[self.guard['id']],'revision':self.revision,'newWrites':0}
        ui.close_qt();self.service.close()


def main():
    os.umask(0o077)
    report={'test':'portal_drag_consume_x11','status':'failed','children':[],'gestures':[],'checkpoints':[],'cleanupErrors':[]}
    proof=Proof(report)
    try:
        (w.OUTPUT/'snapshots').mkdir(mode=0o700)
        try:
            proof.prepare_display(scenes=('drag-consume','drag-consume-text','drag-consume-image'));proof.run()
        except Exception:
            proof.failure_evidence();raise
        finally:proof.cleanup()
        require(not report['cleanupErrors'] and not any(c.get('forcedKill') for c in report['children']), 'Child cleanup failed')
        report['status']='passed'
    except Exception as error:
        report['error']={'type':type(error).__name__,'message':str(error) if isinstance(error,AssertionError) else 'Inspect private phase and actor exits'}
    w.save(w.OUTPUT/'result.json',report)
    print(report['status'],report.get('error',{}),flush=True)
    return int(report['status']!='passed')


if __name__=='__main__':
    sys.exit(main())
