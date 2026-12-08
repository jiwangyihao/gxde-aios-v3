"""Two installed speech waves: explicit cancel, then a real selected-chat-host switch."""
import hashlib
import os
from pathlib import Path
import re
import signal
import time

from preview_content import focused, need, wait_for
from speech_session import preview


AMBER = ('Amber ownership note\n' + ('The amber fox follows the river through the quiet meadow. '
    'This private English note belongs to the first explicit reading. ' * 24)).rstrip()
# The supplementary character straddles Qt's UTF-16 boundary. The route/service
# must return the complete original; only the desktop may choose this safe prefix.
BLUE_PREFIX = ('Blue ownership note\n' + ('The blue birds visit the garden and fly beyond the old wooden gate. '
    'This different private English note belongs to the second explicit reading. ' * 40))[:3995] + ' END'
TEXTS = (AMBER, BLUE_PREFIX + '\U0001d11e This original suffix remains staged, outside the reading preview.')
PREVIEWS = (AMBER, BLUE_PREFIX)
HOSTS = ('桌面宿主', '聊天宿主 2')


def process_identity(pid):
    base = Path('/proc') / str(pid)
    try:
        fields = (base / 'stat').read_text().rsplit(')', 1)[1].split()
        return {'pid': pid, 'parentPid': int(fields[1]), 'startTicks': int(fields[19]),
                'executable': os.readlink(base / 'exe')}
    except (FileNotFoundError, ProcessLookupError):
        return None


def pcm_bytes(path):
    return path.stat().st_size if path.exists() else 0


def pcm_segment(path, offset):
    with path.open('rb') as stream:
        stream.seek(offset)
        data = stream.read(65536)
    return {'offset': offset, 'bytes': len(data), 'nonzeroBytes': sum(byte != 0 for byte in data),
            'sha256': hashlib.sha256(data).hexdigest()}


def sink_owner(pid, path):
    """Bind the actual open PCM output inode to this process, not just its environment."""
    info = path.stat()
    descriptors = []
    for fd in (Path('/proc') / str(pid) / 'fd').iterdir():
        try:
            target = fd.stat()
        except FileNotFoundError:
            continue
        if (target.st_dev, target.st_ino) == (info.st_dev, info.st_ino):
            descriptors.append(int(fd.name))
    need(descriptors, 'The audio process does not own its observed disk PCM')
    return {'device': info.st_dev, 'inode': info.st_ino, 'openDescriptors': descriptors}


def retain_pcm(path, destination):
    # The sink is on the private /run tmpfs; evidence is a different filesystem.
    sha = hashlib.sha256()
    with path.open('rb') as stream, destination.open('xb') as output:
        while chunk := stream.read(65536):
            output.write(chunk)
            sha.update(chunk)
    result = {'artifact': destination.name, 'bytes': path.stat().st_size, 'sha256': sha.hexdigest()}
    path.unlink()
    return result


class UnrelatedAudio:
    def __init__(self, ui, seat):
        self.ui = ui
        self.path = seat / 'ownership-unrelated.pcm'
        self.child = ui.recorder.start([ui.config['programs']['ffplay'], '-hide_banner', '-loglevel', 'error',
            '-nostats', '-nodisp', '-autoexit', '-f', 'lavfi', '-i',
            'sine=frequency=440:sample_rate=16000:duration=60'],
            env=dict(os.environ, SDL_DISKAUDIOFILE=str(self.path), SDL_DISKAUDIODELAY='64'))
        self.identity = process_identity(self.child.pid)
        need(self.identity and self.identity['parentPid'] != ui.app.pid
             and os.path.samefile(f'/proc/{self.child.pid}/exe', ui.config['programs']['ffplay']),
             'Unrelated audio is not a separate real FFplay process')
        wait_for(lambda: pcm_bytes(self.path) > 8192 and pcm_segment(self.path, 0)['nonzeroBytes'],
                 'Unrelated real audio did not produce non-silent PCM', timeout=10)
        self.sink = sink_owner(self.child.pid, self.path)

    def alive(self):
        need(self.child.poll() is None and process_identity(self.child.pid) == self.identity,
             'Concurrent unrelated audio stopped or changed process identity')

    def grew_since(self, offset):
        self.alive()
        size = pcm_bytes(self.path)
        segment = pcm_segment(self.path, offset)
        need(size > offset and segment['nonzeroBytes'] > 0, 'Unrelated audio did not grow non-silent PCM')
        self.alive()
        return {'atNs': time.monotonic_ns(), 'identity': self.identity, 'bytes': size, 'appendedPcm': segment}


def window(ui, title):
    matches = ui.command('search', '--all', '--onlyvisible', '--pid', ui.app.pid,
                         '--name', '^' + title + '$', allowed=(0, 1)).split()
    need(len(matches) <= 1, 'Ambiguous native window: ' + title)
    return matches[0] if matches else None




def open_workbench(ui):
    ui.recorder.run([ui.config['binary'], '--chat'], binary=True)
    xid = wait_for(lambda: window(ui, '小埃同学'), 'The installed --chat activation did not reach its original owner')
    need(int(ui.command('getwindowpid', xid)) == ui.app.pid, 'Workbench is not the original installed process')
    ui.command('windowactivate', '--sync', xid)
    return xid


def open_settings(ui, workbench):
    ui.click('设置')
    xid = wait_for(lambda: window(ui, '工作台设置'), 'Native Workbench Settings did not open')
    ui.command('windowactivate', '--sync', xid)
    transient = ui.recorder.run([ui.config['programs']['xprop'], '-id', xid, 'WM_TRANSIENT_FOR'])
    match = re.search(r'0x[0-9a-fA-F]+', transient)
    need(match and int(match[0], 16) == int(workbench), 'Settings are not owned by this Workbench')
    ui.find('添加聊天宿主')
    return xid


def displayed_host(ui, selected):
    def current():
        nodes = ui.nodes()
        boxes = [n for n in nodes if n.name == '聊天宿主']
        if len(boxes) != 1:
            return None
        x, y, w, h = boxes[0].rect
        for node in nodes:
            if node.text != HOSTS[selected]:
                continue
            nx, ny, nw, nh = node.rect
            if x <= nx and nx + nw <= x + w and y <= ny and ny + nh <= y + h:
                return {'name': node.text, 'selectorRect': boxes[0].rect, 'textRect': node.rect}
        return None
    return wait_for(current, 'The chat-host selector did not display ' + HOSTS[selected])


def prepare_alternative_owner(ui, observation):
    # Create the ordinary disconnected chat owner before either speech wave. The
    # actual tested transition is selecting it, not closing a window or changing a row.
    workbench = open_workbench(ui)
    ui.command('windowsize', '--sync', workbench, 1000, 900, 'windowmove', '--sync', workbench, 1200, 40)
    settings = open_settings(ui, workbench)
    ui.click('添加聊天宿主')
    observation['createdAlternative'] = displayed_host(ui, 1)
    ui.click('聊天宿主')
    ui.key('Home')
    ui.key('Return')
    observation['initialSelectedOwner'] = displayed_host(ui, 0)
    ui.key('Escape')
    wait_for(lambda: not window(ui, '工作台设置'), 'Setup Settings did not close')
    ui.command('windowactivate', '--sync', ui.xid)
    observation.update(workbenchWindow=workbench, settingsWindowDuringSetup=settings,
                       alternativeConnected=False, storageOwner='Desktop host',
                       semantics='ChatHosts current selection: Desktop host (0) -> disconnected Chat host 2 (1); '
                                 'Portal staging remains on Desktop host')


def preparation(ui, host, row, rows, revision, index, wave):
    before = host.speech_observations()
    need(len(before) == index, 'Unexpected preparation outside the explicit Read aloud activation')
    earliest = time.monotonic_ns()
    preview(ui, row, rows, expected_text=PREVIEWS[index])
    def received():
        records = host.speech_observations()
        return records if len(records) > index else None

    observed = wait_for(received, 'No actual Qt POST prepareAction observation for this wave')
    need(len(observed) == index + 1, 'Read aloud issued duplicate official preparations')
    receipt = observed[index]
    expected_request = {'op': 'prepareAction', 'action': 'speak', 'itemId': row['id'], 'expectedRevision': revision}
    expected_response = {'ok': True, 'action': 'speak', 'requiresUserConfirmation': True,
                         'itemId': row['id'], 'revision': revision, 'source': 'text', 'text': row['text']}
    need(receipt['method'] == 'POST' and receipt['path'] == '/api/gxde-portal/v1/staging'
         and receipt['request'] == expected_request and receipt['requestFieldCount'] == 4,
         'Observed Qt preparation request does not bind this selected item and revision')
    need(receipt['status'] == 200 and receipt['cacheControl'] == 'no-store'
         and receipt['contentType'].split(';')[0] == 'application/json'
         and receipt['response'] == expected_response and receipt['responseFieldCount'] == len(expected_response),
         'Official successful preparation response is missing, different, or exposes extra fields')
    calls = receipt['serviceCalls']
    need(len(calls) == 1, 'The real route did not call official PortalService.prepareAction exactly once')
    call = calls[0]
    need((call['itemId'], call['action'], call['expectedRevision']) == (row['id'], 'speak', revision)
         and call['result'] == {'kind': 'host-action', 'action': 'speak', 'requiresUserConfirmation': True,
                                'source': 'text', 'revision': revision, 'itemId': row['id'], 'text': row['text']},
         'The route response is not bound to the actual official service result')
    need(earliest <= int(receipt['receivedNs']) <= int(call['completedNs']) <= int(receipt['completedNs'])
         <= time.monotonic_ns(), 'Preparation observation is outside this native activation')
    need(ui.inactive() and ui.find('start').enabled, 'Prepared preview is not idle with explicit Start')
    ui.app.quiet('ownership-preview-' + str(index), size=0, exec_count=index, duration=.6)
    actual_preview = ui.find('preview', action=False).text.replace('\u2029', '\n')
    wave.update(preparation=receipt, originalUtf16Units=len(row['text'].encode('utf-16-le')) // 2,
                originalSha256=hashlib.sha256(row['text'].encode()).hexdigest(),
                preview={'silent': True, 'bytes': 0, 'speechExecutions': index,
                         'utf16Units': len(actual_preview.encode('utf-16-le')) // 2,
                         'safeSurrogateBoundaryExercised': index == 1,
                         'textSha256': hashlib.sha256(actual_preview.encode()).hexdigest()})


def choose_rate(ui, wave, index):
    sliders = [n for n in ui.matching('语速') if 'Value' in n.interfaces]
    need(len(sliders) == 1, 'Expected one visible native speech-rate slider')
    ui.click_node(sliders[0])
    # This does not assume Home/End support or that reopening reset its value.
    keys = ['Left'] * 15 + ['Right'] * 8
    ui.recorder.event('native-speech-rate', name='语速', keys=keys, requestedPercent=130)
    ui.command('key', '--clearmodifiers', '--delay', 20, *keys)
    wait_for(lambda: any((node.text or node.name) == '130%' for node in ui.nodes()),
             'Native slider did not visibly select 130 percent')
    ui.app.quiet('ownership-rate-before-start-' + str(index), size=0, exec_count=index, duration=.3)
    wave['rate'] = {'selectedPercent': 130, 'nativeKeys': keys}


def start_wave(ui, wave, index):
    app = ui.app
    wave['explicitStartNs'] = time.monotonic_ns()
    ui.click('start')

    def playing():
        children = app.speech_processes()
        if len(children) != 1 or pcm_bytes(app.pcm) <= 8192:
            return None
        return children[0] if pcm_segment(app.pcm, 0)['nonzeroBytes'] else None

    child = wait_for(playing, 'Explicit Start did not launch real non-silent owned speech', timeout=10)
    need(os.path.samefile(f'/proc/{child["pid"]}/exe', ui.config['programs']['ffplay']), 'Wrong owned speech executable')
    executions = app.speech_execs()
    need(len(executions) == index + 1 and all(row['success'] for row in executions),
         'Start did not execute exactly one real engine for this wave')
    need(child['argv'].count('-af') == 1, 'The actual speech engine has no unique audio filter')
    tempo = child['argv'][child['argv'].index('-af') + 1]
    need(tempo == 'atempo=1.30', 'The actual FFplay filter does not match the selected nondefault rate')
    wave['rate']['actualFfplayFilter'] = tempo
    source = Path('/proc') / str(child['pid']) / 'cwd/speech.txt'
    text = source.read_bytes()
    need(text == PREVIEWS[index].encode() and not source.stat().st_mode & 0o077,
         'The actual private engine input differs from the safe Qt preview prefix')
    need(wave['explicitStartNs'] > int(wave['preparation']['completedNs']), 'Speech started before preparation')
    need(ui.find('stop').enabled and not ui.find('start').enabled and '正在朗读…' in ui.messages(),
         'Running speech and the visible controls disagree')
    wave.update(ownedProcess=child, sink=sink_owner(child['pid'], app.pcm), actualInputText=text.decode(),
                inputBytes=len(text), inputSha256=hashlib.sha256(text).hexdigest(),
                firstPcm=pcm_segment(app.pcm, 0), bytesWhilePlaying=pcm_bytes(app.pcm))
    need(wave['inputSha256'] == wave['preview']['textSha256'], 'Preview/engine input digest mismatch')
    return child


def active_checkpoint(ui, child, unrelated, record, phase, previous_pid=None):
    # Save the observed state even on failure: opening another surface must not
    # accidentally be credited as the subsequent selected-owner cancellation.
    current = process_identity(child['pid'])
    state = {'atNs': time.monotonic_ns(), 'pid': child['pid'],
             'sameOwnedProcess': bool(current and current['startTicks'] == child['startTicks']),
             'previewVisible': bool(ui.matching('preview')), 'bytes': pcm_bytes(ui.app.pcm),
             'firstSpeechGone': previous_pid is None or not (Path('/proc') / str(previous_pid)).exists()}
    record[phase] = state
    need(state['sameOwnedProcess'] and state['previewVisible'] and state['firstSpeechGone'],
         phase + ': opening/focusing another surface changed audio before the owner switch')
    unrelated.alive()
    offset, control_start = state['bytes'], pcm_bytes(unrelated.path)

    def audible_append():
        nonlocal offset
        need(process_identity(child['pid']) == current, phase + ': speech ended while awaiting fresh PCM')
        if pcm_bytes(ui.app.pcm) <= offset or pcm_bytes(unrelated.path) <= control_start:
            return None
        segment = pcm_segment(ui.app.pcm, offset)
        offset += segment['bytes']
        return segment if segment['nonzeroBytes'] else None

    state['appendedPcm'] = wait_for(audible_append, phase + ': no newly appended non-silent PCM', timeout=2)
    state['unrelated'] = unrelated.grew_since(control_start)
    state['bytes'] = pcm_bytes(ui.app.pcm)
    state['atNs'] = time.monotonic_ns()
    need(bool(ui.matching('preview')) and process_identity(child['pid']) == current,
         phase + ': speech ended before the selected-host action')
    return state


def stopped_wave(ui, child, unrelated, wave, index):
    app = ui.app
    wait_for(lambda: not (Path('/proc') / str(child['pid'])).exists() and not app.speech_processes(),
             'The stopped speech PID is still alive or unreaped', timeout=5)
    need(not ui.matching('preview'), 'Cancellation did not dismiss the owned speech preview')
    settled = pcm_bytes(app.pcm)
    need(settled >= wave['bytesImmediatelyBeforeStop'], 'Stopping discarded or truncated the owned PCM')
    intervals = []
    for number in range(2):
        control_start = pcm_bytes(unrelated.path)
        app.quiet(f'ownership-{index}-after-stop-{number}', size=settled, exec_count=index + 1, duration=.45)
        intervals.append({'ownedBytes': pcm_bytes(app.pcm), 'unrelated': unrelated.grew_since(control_start)})
    trace = app.recorder.root / (app.trace.name + '.' + str(child['pid']))

    def terminal():
        if not trace.exists():
            return None
        return next((line for line in reversed(trace.read_text().splitlines())
                     if re.search(r'\+\+\+ (?:exited with \d+|killed by SIG[A-Z0-9]+)', line)), None)

    ended = wait_for(terminal, 'The real speech process has no terminal strace receipt')
    exited = re.search(r'exited with (\d+)', ended)
    killed = re.search(r'killed by (SIG[A-Z0-9]+)', ended)
    wave.update(settledBytes=settled, afterStop=intervals,
                terminal={'trace': trace.name, 'line': ended,
                          'exitCode': int(exited[1]) if exited else -int(getattr(signal, killed[1]))},
                pcm=retain_pcm(app.pcm, app.recorder.root / f'ownership-{index}-owned.pcm'))


def exercise(ui, host, seat, report):
    app = ui.app
    need(os.environ['SDL_AUDIODRIVER'] == 'disk' and not Path('/dev/snd').exists(),
         'Ownership requires a private SDL disk sink without physical audio')
    rows = [ui.stage(host, text, f"ownership-note-{index}", paste_directly=True) for index, text in enumerate(TEXTS)]
    saved = host.snapshot('ownership-originals')
    need({row['id']: row['text'] for row in saved['items']} == {row['id']: row['text'] for row in rows},
         'Unexpected staged originals')
    observation = report['speechOwnership'] = {'scene': 'ownership', 'revision': saved['revision'],
        'audioDriver': 'disk', 'oldSuiteRun': False, 'syntheticPrepareCalls': 0, 'waves': [], 'owner': {}}
    prepare_alternative_owner(ui, observation['owner'])
    app.quiet('ownership-before-waves', size=0, exec_count=0)
    need(not host.speech_observations(), 'Owner setup unexpectedly prepared speech')
    unrelated = UnrelatedAudio(ui, seat)
    observation['unrelated'] = {'identity': unrelated.identity, 'sink': unrelated.sink,
                              'generator': 'real FFplay lavfi sine; separate process and disk PCM; finite 60-second source',
                              'sdlDiskDelayMs': 64}
    first_pid = None
    for index, row in enumerate(rows):
        wave = {'itemId': row['id'], 'revision': saved['revision'], 'edge': 'Escape cancel' if index == 0 else 'selected chat owner'}
        observation['waves'].append(wave)
        preparation(ui, host, row, saved['items'], saved['revision'], index, wave)
        choose_rate(ui, wave, index)
        child = start_wave(ui, wave, index)
        active_checkpoint(ui, child, unrelated, wave, 'beforeEdge', first_pid)
        if index == 0:
            first_pid = child['pid']
            wave['bytesImmediatelyBeforeStop'] = pcm_bytes(app.pcm)
            wave['stopActionNs'] = time.monotonic_ns()
            ui.key('Escape')
        else:
            owner = observation['owner']
            workbench = open_workbench(ui)
            owner['workbenchOpenedDuringPlayback'] = workbench
            active_checkpoint(ui, child, unrelated, owner, 'afterOpeningWorkbench', first_pid)
            owner['settingsOpenedDuringPlayback'] = open_settings(ui, workbench)
            active_checkpoint(ui, child, unrelated, owner, 'afterOpeningSettings', first_pid)
            owner['selectedImmediatelyBeforeSwitch'] = displayed_host(ui, 0)
            ui.click('聊天宿主')
            active_checkpoint(ui, child, unrelated, owner, 'immediatelyBeforeHostSwitch', first_pid)
            wave['bytesImmediatelyBeforeStop'] = pcm_bytes(app.pcm)
            wave['stopActionNs'] = time.monotonic_ns()
            ui.recorder.event('native-selected-owner-switch', fromHost=HOSTS[0], toHost=HOSTS[1],
                              firstSpeechPid=first_pid, secondSpeechPid=child['pid'],
                              priorStopOrClose=False, storageOwner='Desktop host')
            ui.key('Home')
            ui.key('Down')
            ui.key('Return')
        stopped_wave(ui, child, unrelated, wave, index)
        need(host.snapshot('ownership-preserved-' + str(index)) == saved,
             'Speech preparation/cancellation changed original staging or revision')
        if index == 0:
            need(focused(ui, 'read'), 'Cancel did not return focus to Read aloud')
        else:
            owner['selectedAfterSwitch'] = displayed_host(ui, 1)
            need(not ui.find('断开').enabled, 'The alternative host unexpectedly has a connection')
            ui.key('Escape')
            wait_for(lambda: not window(ui, '工作台设置'), 'Settings did not close after the proved switch')
    need(len(host.speech_observations()) == 2 and len(app.speech_execs()) == 2,
         'An extra preparation or speech execution occurred')
    need(not (seat / 'unexpected.pcm').exists(), 'Audio escaped the two explicitly assigned disk sinks')
    observation.update(originalsAndRevisionUnchanged=True, executionAttempts=app.speech_execs(),
                       firstSpeechGoneBeforeSwitch=True, priorStopOrCloseBeforeSwitch=False)
    # Use the installed Workbench menu. This GXTK7 build exposes the menu title
    # only after opening it; its opener precedes the three system buttons.
    ui.command('windowactivate', '--sync', observation['owner']['workbenchOpenedDuringPlayback'])
    x, y, width, _ = ui.find('小埃同学', action=False).rect
    def menu_opener():
        buttons = sorted((n for n in ui.nodes() if n.enabled and 'Action' in n.interfaces
                          and n.rect[1] == y and x <= n.rect[0] < x + width and n.rect[2] == n.rect[3]),
                         key=lambda n: n.rect[0])
        return buttons[0] if len(buttons) == 4 else None
    ui.click_node(wait_for(menu_opener, 'The Workbench titlebar controls are not visible'))
    ui.click('退出')
    wait_for(lambda: process_identity(app.pid) is None, 'Installed desktop did not exit naturally from its menu', timeout=8)
    app.close()
    observation['installedExitCode'] = app.exit_code
    need(app.exit_code == 0, 'Installed desktop did not exit cleanly')
    unrelated.alive()
    unrelated.child.wait(timeout=75)
    code = ui.recorder.stop(unrelated.child, orderly=True)
    observation['unrelated'].update(exitCode=code, exitedBy='finite source and FFplay -autoexit',
        pcm=retain_pcm(unrelated.path, ui.recorder.root / 'ownership-unrelated.pcm'))
    need(code == 0, 'The unrelated real audio process did not exit naturally')
