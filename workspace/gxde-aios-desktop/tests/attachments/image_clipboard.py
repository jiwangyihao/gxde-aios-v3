"""Exercise a real image-only clipboard against --chat; no model submission or file picker."""
from contextlib import ExitStack
import hashlib
import io
import json
import re
import shutil
import subprocess as sp
import time

from PIL import Image

from desktop import _Desktop, _private_environment, _run
from verify import line, require, stop


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def exercise_image_paste(args, work, fixture, host, counts, receiver):
    _private_environment(work)
    out = args.artifacts
    session = host['sessions']['vision']
    result = {'feature': 'F139', 'status': 'incomplete', 'appSha256': sha(args.app),
              'helperSha256': sha(args.source), 'display': 'private Xvfb/xcb', 'loopbackOnly': True,
              'sessionId': session['id'], 'checkpoints': {}, 'cases': {}}

    def checkpoint(key):
        state, events, _ = counts()
        state['modelPreparations'] = sum(e['kind'] == 'model-prepared' for e in events)
        state['receivedFiles'] = sum(p.is_file() for p in (receiver/'received').iterdir())
        result['checkpoints'][key] = state
        require(not any(state.values()), f'{key}: clipboard/draft operation reached the host: {state}')

    def chip_names():
        prefix = '预览草稿附件：'
        return [n.name[len(prefix):] for n in ui.nodes() if n.name.startswith(prefix) and 'Action' in n.interfaces]

    ui = _Desktop(args.app, args.source, work, dict(fixture), host, out)
    try:
        ui.start(); ui.select(session); ui.draft(''); ui.empty_transcript()
        marker = 'keep this draft'
        ui.click('消息草稿', action=False)
        _run('xdotool', 'type', '--clearmodifiers', '--', marker)
        require(ui.find('消息草稿').text == marker, 'Draft setup did not reach the editor')
        checkpoint('before-paste')
        for key, option in (('shortcut', '--offer-png'), ('toolbar', '--offer-pixels')):
            sample = out/(key+'-source.png')
            if key == 'shortcut':
                shutil.copyfile(fixture['png'], sample)  # Includes the original non-pixel metadata.
            else:
                with Image.open(fixture['png']) as original:
                    original.transpose(Image.Transpose.ROTATE_90).save(sample)
            ui.fixture['png'] = sample
            file = work/(key+'-temporary-source.png'); shutil.copyfile(sample, file)
            with ExitStack() as owner:
                peer = sp.Popen([args.source, option, file], env=ui.env, stdout=sp.PIPE, stderr=sp.DEVNULL)
                owner.callback(stop, peer)
                require(line(peer.stdout.fileno(), 5)=='ready', 'Independent image source did not own the private clipboard')
                file.unlink()  # Only the offered MIME/pixels remain; the user never selected a file.
                readback = sp.check_output([args.source, '--read-image-only'], env=ui.env, timeout=4)
                wire_png = out/(key+'-clipboard.png'); wire_png.write_bytes(readback)
                with Image.open(sample) as wanted, Image.open(io.BytesIO(readback)) as seen:
                    size = wanted.size
                    require(seen.format=='PNG' and seen.size==size and seen.convert('RGBA').tobytes()==wanted.convert('RGBA').tobytes(),
                            'Another process did not read the offered pixels from the private selection')
                if key == 'shortcut':
                    require(readback==sample.read_bytes(),'Encoded PNG changed before pasting')
                    ui.click('消息草稿', action=False); ui.key('ctrl+v')
                else:
                    ui.open_desktop_route('添加', '粘贴')
                names = ui.wait('one pasted image chip', chip_names, 6)
                require(len(names)==1, 'Image alternatives became duplicate draft attachments')
                name, = names
            require(peer.poll() is not None and not file.exists(), 'Source still live or file still present')
            require(ui.find('消息草稿').text==marker, 'Pasting an image inserted a path or changed the draft text')
            ui.selected(session); ui.empty_transcript(); checkpoint(key+'-draft')
            ui.screenshot(key+'-draft')
            ui.click('预览草稿附件：'+name); ui.find('草稿附件预览'); ui.local_notice()
            pattern = re.compile(r'(\d+) × (\d+) · (image/[^ ]+) · (\d+) 字节')
            match = ui.wait('visible preview dimensions, MIME and byte count', lambda: next(
                (m for n in ui.nodes() if (m := pattern.fullmatch(n.text or n.name))), None), 5)
            detail = match[0]
            require((int(match[1]), int(match[2]))==size and int(match[4])>0, 'Unexpected preview details: '+detail)
            if key=='shortcut':
                require(match[3]=='image/png' and int(match[4])==len(readback), 'Draft no longer describes the original PNG')
            ui.image_proof(name, key+'-preview')  # Compares all texels and alpha holes on actual scanout.
            checkpoint(key+'-preview'); ui.click('关闭预览'); ui.absent('关闭预览')
            time.sleep(.65); ui.selected(session); ui.empty_transcript(); checkpoint(key+'-idle')
            result['cases'][key]={'sourceMode':option, 'offeredFile':sample.name, 'offeredSha256':sha(sample),
                                  'clipboardReadback':wire_png.name,'clipboardSha256':sha(wire_png),'clipboardOwnerPid':peer.pid,
                                  'clipboardHadText':False,'clipboardHadUrls':False,'sourceGoneBeforePreview':True,
                                  'chipNames':names,'draftText':marker,'previewDetails':detail,'rendered':ui.evidence['previews'][-1]}
            ui.click('移除附件 '+name); ui.absent('预览草稿附件：'+name)
            require(not chip_names() and ui.find('消息草稿').text==marker, 'Image removal changed the remaining draft')
        checkpoint('after-removal'); result['status']='passed'
    finally:
        ui.close()
        for filename in ('wire.jsonl','native-events.jsonl','receive.jsonl'):
            shutil.copyfile(receiver/filename,out/filename)
        (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
