"""F037: unknown-file factory actions in the shipping Portal on the private X11 display."""
import hashlib
import json
from pathlib import Path
import subprocess as sp

from desktop import _run
from native_portal import Portal, digest
from portal_links import loopback
from verify import records, require


_FACTORY = {'查看文件信息', '另存为'}
_STAGING = {'固定，拖出后保留', '上移', '下移', '移除暂存记录'}
_MODEL = ('送入聊天草稿', '请模型总结', '请模型翻译')
_SAVE_DIALOG = '原件另存为新文件'
_URI_MIME = 'application/octet-stream'


def specimens():
    # Byte-for-byte recipes from the fixed W3 source, not a runtime work-queue lookup.
    opaque = bytearray(b'q' * 131107)
    prefix = b'Unrecognized format. Original byte stream.\n'
    opaque[:len(prefix)] = prefix
    opaque[95] = 0
    opaque[-1] = 0xe7
    return {'opaque': opaque, 'readableOpaque': b'https://paper.invalid/only-printable-bytes',
            'legacyOpaque': bytes.fromhex('000102'), 'unregisteredMime': bytes.fromhex('040006'), 'empty': b''}


def facts(raw):
    return {'byteLength': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(), 'headHex': raw[:32].hex()}


def identity(path):
    info = path.stat()
    return {'inode': info.st_ino, 'byteLength': info.st_size, 'mtimeNs': info.st_mtime_ns, 'mode': info.st_mode}


def inventory(saved):
    return [{key: row.get(key) for key in ('id', 'name', 'url', 'blob', 'mime')} for row in saved[1]]


class FactoryPortal(Portal):
    def launch(self):
        super().launch()
        # Leave the existing external source window entirely outside the Portal client.
        self.xid = self.window(self.main.pid, '传送门 · GXDE AIOS', 12, 32, 1180, 910)

    def start_file_source(self, path, key):
        self.stop(self.drag_source)
        self.drag_source = None
        self.source_log = self.artifacts / ('source-' + key + '.jsonl')
        with self.source_log.open('xb') as out, (self.artifacts / ('source-' + key + '.log')).open('xb') as err:
            self.drag_source = sp.Popen([self.source, '--drag-file', path], env=self.env, stdout=out, stderr=err)
        self.source_window()
        require(self.drag_source.pid != self.main.pid
                and (Path('/proc') / str(self.drag_source.pid) / 'exe').resolve() == self.source,
                'The URI source must be the independently launched real Qt helper')
        self.find('拖入原始文件', pid=self.drag_source.pid, action=True)
        ready = self.wait('external URI source receipt', lambda: records(self.source_log), 5)
        require(len(ready) == 1 and ready[0]['event'] == 'source-ready'
                and ready[0]['fileUrl'] == path.as_uri() and ready[0]['sourcePid'] == self.drag_source.pid,
                'The external QDrag source did not identify the actual test-owned file')
        return {'receiptFile': self.source_log.name, **ready[0]}

    def drag_file(self, path, destination):
        offset = len(records(self.source_log))
        self.drag('拖入原始文件', destination)

        def finished():
            transaction = records(self.source_log)[offset:]
            return transaction if transaction and transaction[-1]['event'] == 'drag-finished' else None

        transaction = self.wait('returned external QDrag result', finished, 6)
        require([entry['event'] for entry in transaction] == ['drag-started', 'drag-finished'],
                'Expected exactly one physical QDrag transaction')
        offered, returned = transaction
        require(offered['formats'] == ['text/uri-list'] and offered['urls'] == [path.as_uri()]
                and all(entry['sourcePid'] == self.drag_source.pid for entry in transaction),
                'The drag must offer only the file URI, not clipboard text, bytes, or a declared source MIME')
        self.find(returned['status'], pid=self.drag_source.pid)
        return {'destination': destination, 'offered': offered, 'returned': returned}

    def row_menu(self, name):
        before = {(node.name, node.rect) for node in self.nodes()}
        self.click('内容操作 ' + name)
        self.wait('unknown-file row menu', lambda: self.menu_item('查看文件信息'), 5)
        # New visible Action nodes are the popup commands, not the duplicate factory tiles behind it.
        return [{'label': node.name, 'enabled': node.enabled,
                 'group': 'factory' if node.name in _FACTORY else 'staging' if node.name in _STAGING else 'unexpected'}
                for node in self.nodes() if node.name and 'Action' in node.interfaces
                and (node.name, node.rect) not in before]

    def no_model(self, traffic):
        nodes = self.nodes()
        require(not any(node.name == '消息草稿' for node in nodes), 'A factory action opened the chat composer')
        require(any(node.name == 'DSH 未连接：仅在本机暂存，未发送。' for node in nodes),
                'This offline Portal must not attach a model host')
        observed = loopback()
        require(observed == traffic, 'Local unknown-file actions generated IP traffic in the private namespace')
        return {'composerVisible': False, 'hostConnected': False, 'loopback': observed}

    def picker(self, source, destination, key, *, cancel=False):
        self.action(source.name, '另存为')
        self.find(_SAVE_DIALOG)
        field = self.wait('native QFileDialog filename editor', lambda: next((node for node in self.nodes()
            if node.name == 'File name:' and 'EditableText' in node.interfaces and node.enabled), None), 6)
        x, y, w, h = field.rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', 1)
        self.key('ctrl+a')
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', destination)
        self.key('Tab')  # Leave the filename completer before pressing a real dialog button.
        self.wait('typed save destination', lambda: any('EditableText' in node.interfaces
            and node.text == str(destination) for node in self.nodes()), 5)
        xid = _run('xdotool', 'getwindowfocus')
        title = _run('xdotool', 'getwindowname', xid)
        require(xid != self.xid and int(_run('xdotool', 'getwindowpid', xid)) == self.main.pid
                and title.startswith(_SAVE_DIALOG), 'Saving must use the shipping native file picker')
        observation = {'window': {'pid': self.main.pid, 'xid': xid, 'title': title},
                       'destination': str(destination.relative_to(self.artifacts)),
                       'confirmation': 'Cancel' if cancel else 'Save', 'screen': self.capture(key)}
        self.click(observation['confirmation'])
        self.absent(_SAVE_DIALOG)
        return observation


def exercise_factory(args, root):
    fixture_path = Path(__file__).with_name('factory-cases.json')
    fixture = json.loads(fixture_path.read_bytes())
    out = args.artifacts
    result = {'feature': 'F037', 'status': 'incomplete', 'entry': '--portal', 'privateX11': True,
              'desktopSha256': digest(args.app), 'dragSourceSha256': digest(args.source),
              'fixtureSha256': digest(fixture_path), 'sourceReceiptSha256': fixture['sourceReceiptSha256'],
              'reference': fixture['reference'], 'cases': {},
              'mimeBoundary': 'URI-only QDrag has no Host-declared mediaType; Qt OS MIME guesses are recorded separately. '
                              'The explicit W3 unregistered MIME is reference metadata, not a transported MIME.',
              'modelObservation': 'No model host is configured. Observe disabled controls, unchanged staging, '
                                  'no visible composer, and unchanged private-network counters; no model receiver is simulated.'}
    ui = None
    try:
        require(set(fixture['factoryActions'].values()) == _FACTORY, 'Unexpected frozen factory action labels')
        raw_cases = specimens()
        require(raw_cases.keys() == fixture['cases'].keys(), 'The five W3 specimens must all be exercised')
        inputs = out / 'inputs'; inputs.mkdir(mode=0o700)
        outputs = out / 'saved'; outputs.mkdir(mode=0o700)
        ui = FactoryPortal(args, root)
        traffic = loopback()
        ui.launch()
        result['window'] = {'pid': ui.main.pid, 'xid': ui.xid}
        result['before'] = ui.no_model(traffic)
        for index, (key, case) in enumerate(fixture['cases'].items()):
            evidence = result['cases'][key] = {'reference': case, 'phase': 'generate'}
            raw = raw_cases[key]
            expected = {field: case[field] for field in ('byteLength', 'sha256', 'headHex')}
            require(facts(raw) == expected, 'Generated specimen differs from the fixed W3 receipt: ' + key)
            source = inputs / case['name']
            with source.open('xb') as stream:
                stream.write(raw)
            original_identity = identity(source)
            evidence['source'] = {'file': str(source.relative_to(out)), **facts(source.read_bytes()),
                                  'identity': original_identity}
            evidence['phase'] = 'stage-external-uri'
            evidence['externalSource'] = ui.start_file_source(source, key)
            evidence['stagingDrag'] = ui.drag_file(source, '暂存区放置区')
            require(evidence['stagingDrag']['returned']['dropAction'] == 'copy', 'Staging did not return Qt CopyAction')
            ui.find('内容操作 ' + source.name, action=True)
            require(ui.checked() == {source.name}, 'Staging did not select only the dropped unknown file')

            def staged():
                saved = ui.saved()
                return saved if saved and any(row['name'] == source.name for row in saved[1]) else None

            saved = ui.wait('owned staged original persisted', staged, 6)
            require(len(saved[1]) == index + 1, 'URI drag created extra text, link, or duplicate entries')
            row, = [row for row in saved[1] if row['name'] == source.name]
            require(row.get('url') == source.as_uri() and row.get('mime') == _URI_MIME,
                    'Unknown URI input claimed a recognized type or the unavailable W3 source MIME')
            blob = row.get('blob', '')
            require(blob and Path(blob).name == blob, 'Staging must retain an owned original, including the empty file')
            owned = saved[0].parent / 'originals' / blob
            baseline = inventory(saved)
            evidence['nativeEntry'] = {field: row.get(field) for field in ('id', 'kind', 'name', 'mime', 'url', 'blob')}
            evidence['osMime'] = evidence['externalSource']['osMime']
            evidence['suppliedAs'] = 'text/uri-list only; no declared mediaType'

            def preserved():
                require(source.read_bytes() == raw and identity(source) == original_identity,
                        'A factory action changed or removed the external source')
                require(owned.read_bytes() == raw, 'A factory action changed or removed the staged original')
                require(inventory(ui.saved()) == baseline and ui.checked() == {source.name},
                        'A local action or disabled drop changed the staging contents or selection')
                return {'source': facts(source.read_bytes()), 'ownedOriginal': facts(owned.read_bytes()),
                        'sourceIdentityUnchanged': True, 'stagingUnchanged': True}

            evidence['originalsAfterDrop'] = preserved()
            evidence['phase'] = 'menu'
            evidence['menu'] = ui.row_menu(source.name)
            evidence['menuScreen'] = ui.capture(key + '-menu')
            labels = [entry['label'] for entry in evidence['menu']]
            require(len(labels) == len(set(labels)) and set(labels) == _FACTORY | _STAGING,
                    'Unknown-file menu offers something other than inspect/save and staging pin/move/remove: ' + repr(labels))
            require(all(entry['enabled'] for entry in evidence['menu'] if entry['group'] == 'factory'),
                    'Unknown-file inspection and save must be available')
            ui.key('Escape')
            ui.wait('row menu dismissed', lambda: not ui.menu_item('查看文件信息'), 5)

            evidence['phase'] = 'disabled-model-actions'
            controls = [node for node in ui.nodes() if node.name in (*_MODEL, '送入聊天') and 'Action' in node.interfaces]
            evidence['modelControls'] = [{'label': node.name, 'enabled': node.enabled} for node in controls]
            require(len(controls) == 4 and {node.name for node in controls} == {*_MODEL, '送入聊天'}
                    and not any(node.enabled for node in controls), 'Unknown selection left a model or composer action enabled')
            evidence['disabledClicks'] = []
            for label in (*_MODEL, '送入聊天'):
                ui.click(label, action=False)
                evidence['disabledClicks'].append({'label': label, 'observation': ui.no_model(traffic)})
                preserved()
            target = _MODEL[index % len(_MODEL)]
            evidence['disabledDrop'] = ui.drag_file(source, target)
            require(evidence['disabledDrop']['returned']['dropAction'] == 'ignore',
                    'A disabled model drop target accepted the URI drag')
            evidence['afterDisabledDrop'] = {**preserved(), 'observation': ui.no_model(traffic),
                                             'screen': ui.capture(key + '-disabled-drop')}

            evidence['phase'] = 'inspect'
            ui.action(source.name, '查看文件信息')
            displayed = ui.find('本地处理结果').text.replace('\u2029', '\n')
            wanted = (f"文件名：{case['name']}\nMIME：{_URI_MIME}\n字节数：{case['byteLength']}\n"
                      f"SHA-256：{case['sha256']}\n前 32 字节（十六进制）：{case['headHex']}")
            evidence['inspection'] = {'displayedText': displayed, 'screen': ui.capture(key + '-inspection')}
            require(displayed == wanted, 'Native file inspection differs from the frozen byte facts: ' + key)
            ui.click('关闭'); ui.absent('本地处理结果')
            evidence['inspection']['originals'] = preserved()

            evidence['phase'] = 'cancel-save'
            cancelled = outputs / ('cancelled-' + key + '.bin')
            destination = outputs / ('confirmed-' + key + '.bin')
            require(not cancelled.exists() and not destination.exists(), 'Save paths must be distinct and unused')
            evidence['cancel'] = ui.picker(source, cancelled, key + '-cancel-dialog', cancel=True)
            require(not cancelled.exists(), 'Cancelling the picker wrote the entered destination')
            evidence['cancel'].update({'destinationAbsent': True, 'originals': preserved()})
            evidence['phase'] = 'confirm-save'
            evidence['save'] = ui.picker(source, destination, key + '-save-dialog')
            ui.wait('confirmed copy exists, even for an empty source', destination.is_file, 6)
            saved_bytes = destination.read_bytes()
            evidence['save']['readback'] = facts(saved_bytes)
            require(saved_bytes == raw and facts(saved_bytes) == expected,
                    'Independently read saved file is not byte-identical to the W3 specimen')
            require(not cancelled.exists(), 'A later action wrote a previously cancelled destination')
            evidence['save'].update({'exactByteEquality': True, 'originals': preserved()})

            if key == 'opaque':
                evidence['phase'] = 'refuse-overwrite'
                existing = outputs / 'existing-target.bin'
                sentinel = b'F037 existing destination must survive\x00\xff\r\n'
                with existing.open('xb') as stream:
                    stream.write(sentinel)
                existing_identity = identity(existing)
                evidence['existingTarget'] = ui.picker(source, existing, key + '-existing-dialog')
                message = ui.wait('visible existing-target rejection', lambda: next((node.text or node.name for node in ui.nodes()
                    if '已存在' in (node.text or node.name)), None), 6)
                require(existing.read_bytes() == sentinel and identity(existing) == existing_identity,
                        'Save overwrote or modified the existing nonempty destination')
                evidence['existingTarget'].update({'rejection': message, 'unchanged': facts(existing.read_bytes()),
                                                    'identityUnchanged': True, 'originals': preserved()})
            evidence['after'] = ui.no_model(traffic)
            evidence['phase'] = 'passed'
        result['after'] = ui.no_model(traffic)
        result['status'] = 'passed'
    except Exception as error:
        result['status'] = 'failed'
        result['error'] = {'type': type(error).__name__, 'message': str(error)[:1200]}
        if ui is not None and getattr(ui, 'xid', None) and ui.main.poll() is None:
            try:
                result['failureScreen'] = ui.capture('failure')
                result['controls'] = [{'name': node.name[:200], 'text': node.text[:1000],
                                       'rect': node.rect, 'enabled': node.enabled} for node in ui.nodes() if node.name or node.text]
            except Exception as diagnostic_error:
                result['failureCaptureError'] = str(diagnostic_error)[:400]
        raise
    finally:
        try:
            if ui is not None:
                ui.close()
        finally:
            (out / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
