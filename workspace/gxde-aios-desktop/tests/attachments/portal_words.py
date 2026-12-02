"""F042: compare the shipping Portal's word boundaries with the retained independent samples."""
import hashlib
import json
from pathlib import Path
import re

from native_portal import Portal, digest
from verify import require


def exercise_words(args, root):
    fixture = json.loads(Path(__file__).with_name('word-cases.json').read_bytes())
    ui = Portal(args, root)
    out = args.artifacts
    result = {'feature': 'F042', 'status': 'incomplete', 'entry': '--portal', 'privateX11': True,
              'desktopSha256': digest(args.app), 'sourceReceiptSha256': fixture['sourceReceiptSha256'], 'cases': {}}
    try:
        ui.launch(); result['window'] = {'pid': ui.main.pid, 'xid': ui.xid}
        for key, case in fixture['cases'].items():
            source = ' ' * case.get('leadingSpaces', 0) + case['source']
            raw = source.encode('utf-8'); units = source.encode('utf-16-le')
            require(hashlib.sha256(raw).hexdigest() == case['sha256'], 'Changed reference input: ' + key)
            path = ui.work / (key + '.txt'); path.write_bytes(raw)
            if case['kind'] == 'file':
                ui.stage_file(path); ui.action(path.name, '本地分词')
                entry = 'selected UTF-8 file'
            elif source:
                # Paste the original MIME directly into staging, not through an editor that normalizes CRLF.
                with ui.offer('--offer-text', path):
                    ui.click('粘贴原始图片、文件或文本')
                    def staged():
                        saved = ui.saved()
                        return next((row for row in saved[1] if row.get('text') == source), None) if saved else None
                    row = ui.wait('original text staged without normalization', staged, 6)
                ui.action(row['name'], '本地分词', selected=True); entry = 'selected staged text'
            else:
                ui.click('添加文本'); require(not ui.find('待暂存文本').text, 'Expected empty input')
                ui.click('分词预览'); entry = 'empty local text preview'
            view = ui.find('本地处理结果'); display = view.text.replace('\u2029','\n')
            words = []
            for line in display.splitlines():
                m = re.fullmatch(r'([^\t\n]+)\t\[(\d+), (\d+)\)', line)
                require(m, 'Invalid displayed source range: '+repr(line))
                word, start, end = m[1], int(m[2]), int(m[3])
                require(0 <= start < end <= len(units)//2 and units[2*start:2*end].decode('utf-16-le') == word,
                        key+': result is not a slice of the original UTF-16 input')
                words.append({'text':word, 'start':start, 'end':end})
            require(words == case['words'], key+': different displayed words or ranges: '+repr(words))
            buttons = {name: ui.find(name).enabled for name in ('复制结果','保存到暂存区')}
            require(all(enabled == bool(words) for enabled in buttons.values()), key+': incorrect empty-result actions')
            require(digest(path) == case['sha256'], 'Local analysis changed its input')
            result['cases'][key] = {'entry':entry, 'inputSha256':case['sha256'], 'sourceUtf16Length':len(units)//2,
                                    'displayedText':display, 'words':words, 'actions':buttons, 'screen':ui.capture(key)}
            ui.click('关闭'); ui.absent('本地处理结果')
        for key, bad in (('invalid-utf8', bytes.fromhex('ff fe 20 41')), ('truncated-utf8', b'word\xe4\xb8')):
            path = ui.work/(key+'.txt'); path.write_bytes(bad); ui.stage_file(path)
            ui.action(path.name,'本地分词')
            message = ui.wait('visible rejection for invalid text', lambda: next((n.text or n.name for n in ui.nodes()
                               if '此文件不是有效 UTF-8 文本' in (n.text or n.name)), None), 6)
            require(not any(n.name=='本地处理结果' for n in ui.nodes()) and path.read_bytes()==bad,
                    'Encoding failure produced a result or changed the file')
            result['cases'][key]={'inputHex':bad.hex(), 'error':message, 'screen':ui.capture(key)}
        result['status'] = 'passed'
    except Exception as e:
        result['error']={'type':type(e).__name__, 'message':str(e)[:800]}
        if getattr(ui,'xid',None) and ui.main.poll() is None:
            result['failureScreen']=ui.capture('failure')
            result['controls']=[{'name':n.name[:200],'rect':n.rect,'enabled':n.enabled} for n in ui.nodes() if n.name]
        raise
    finally:
        ui.close()
        (out/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n',encoding='utf-8')
