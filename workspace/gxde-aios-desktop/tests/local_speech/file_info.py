"""Inspect a real, non-previewable archive through the installed manual Portal."""
import hashlib
from pathlib import Path
import select
from zipfile import ZipFile, ZipInfo

from preview_content import clipboard, focused, need, wait_for


ACTION, RESULT = '查看文件信息', '本地处理结果'
PASTE = '粘贴原始图片、文件或文本'
REFERENCE = 'application/vnd.gxde.portal-local-reference+json'


def facts(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_mode, stat.st_mtime_ns, stat.st_size,
            hashlib.sha256(path.read_bytes()).hexdigest())


def launch_attempts(app):
    # The installed launcher already traces this application's private process tree.
    return sum('execve(' in line or 'execveat(' in line for p in app.trace.parent.glob(app.trace.name + '.*')
               for line in p.read_text(errors='replace').splitlines())


def exercise(ui, host, report):
    source = Path(ui.config['seat']) / ('PT40-' + 'Archive0123456789' * 10 + '-原件.zip')
    with ZipFile(source, 'x') as archive:
        archive.writestr(ZipInfo('note.txt', (2025, 1, 1, 0, 0, 0)), b'PT-40 local archive\n')
    original = facts(source)
    owner = ui.recorder.start([ui.config['clipboard'], '--offer-file', source], protocol=True)
    try:
        need(select.select([owner.stdout], [], [], 5)[0] and owner.stdout.readline().strip() == b'ready',
             'Owned URI clipboard was not ready')
        ui.click(PASTE)
        saved = wait_for(lambda: (s if (s := host.snapshot('reference-staged'))['items'] else None),
                         'Portal did not acknowledge the archive reference')
    finally:
        ui.recorder.stop(owner)
    item, = saved['items']
    need(item['name'] == source.name and item['mediaType'] == REFERENCE and item['blob']['sha256'] != original[-1],
         'The fixture must be a signed source reference, not a service-owned copy')
    checkbox = '选择 ' + source.name
    if not ui.find(checkbox).states & (1 << 4): ui.click(checkbox)
    wait_for(lambda: ui.find(checkbox).states & (1 << 4), 'Archive not selected')
    ui.find('复制文件路径')
    start_execs = launch_attempts(ui.app)
    obs = report['referenceFileInfo'] = {'id': item['id'], 'revision': saved['revision'], 'file': source.name,
            'bytes': original[-2], 'sha256': original[-1], 'descriptorSha256': item['blob']['sha256']}
    ui.capture('reference-selected')
    need(any(n.name == ACTION and n.enabled and 'Action' in n.interfaces for n in ui.nodes()),
         'The selected archive reference offers no file-information action')
    ui.click(ACTION)
    field = ui.find(RESULT, action=False)
    expected = (f'文件名：{source.name}\nMIME：application/zip\n字节数：{original[-2]}\n'
                f'SHA-256：{original[-1]}\n前 32 字节（十六进制）：{source.read_bytes()[:32].hex()}')
    need(field.text.replace('\u2029', '\n') == expected, 'The dialog does not describe the source bytes')
    ui.key('ctrl+a'); ui.key('ctrl+c')
    wait_for(lambda: clipboard(ui) == expected, 'Could not select and copy the complete information')
    ui.capture('reference-information')
    ui.key('Escape')
    wait_for(lambda: not ui.matching(RESULT) and focused(ui, ACTION), 'Closing did not return to file information')
    need(facts(source) == original and host.snapshot('after-read') == saved, 'Inspection changed the file or staging')
    displaced = source.with_suffix('.held')
    source.rename(displaced)  # Change only path availability, not the captured item or its bytes.
    try:
        ui.key('space')
        def rejection():
            for node in ui.nodes():
                text = node.text or node.name
                if source.name in text and '找不到引用' in text:
                    return node
        reason = wait_for(rejection, 'Missing reference did not report which source was unavailable')
        need(not ui.matching(RESULT) and not any(original[-1] in (n.text or n.name) for n in ui.nodes()),
             'The previous metadata reappeared as a success for the missing source')
        ui.capture('missing-reference')
        need(not source.exists() and facts(displaced) == original and host.snapshot('after-refusal') == saved,
             'The failed read recreated, rewrote or removed the source or staged item')
        obs.update(missingMessage=reason.text or reason.name, missingMessageRect=list(reason.rect),
                   reopenedOldResult=False, focusReturned=True, unchangedRevision=saved['revision'])
    finally:
        displaced.rename(source)
    need(facts(source) == original and launch_attempts(ui.app) == start_execs,
         'Inspection modified the file or attempted to launch another executable')
    obs.update(originalPreserved=True, applicationExecAttemptsDuringInspection=0)
