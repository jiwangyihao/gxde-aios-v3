#!/usr/bin/env python3
"""Read synthetic files in the shipping Portal. Never open a player or audio device."""
from contextlib import ExitStack
from fractions import Fraction
import json
import os
from pathlib import Path
import random
import struct
import subprocess as sp
import sys
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import desktop as w
from portal_single_writer.remove_ack_x11 import mutations
from attachments.verify import boot_display, require
from portal_popup_x11 import same_caption


def chunk(tag, body):
    return tag + struct.pack('<I', len(body)) + body + bytes(len(body) % 2)


def wav(*chunks):
    body = b'WAVE' + b''.join(chunks)
    return b'RIFF' + struct.pack('<I', len(body)) + body


def sources(directory):
    rate, frames, align = 24000, 9000, 3
    fmt = struct.pack('<HHIIHH', 1, 1, rate, rate * align, align, 24)
    data = chunk(b'data', b'\x01\x02\x03' * frames)
    raw = wav(chunk(b'JUNK', b'x' * 8193), chunk(b'fmt ', fmt), data)
    pcm, broken, missing, vbr = [directory / n for n in ('frame-clock.wav', 'cut-frame.wav', 'no-bit-depth.wav', 'changing-rate.mp3')]
    pcm.write_bytes(raw)
    broken.write_bytes(raw[:-7])  # The RIFF extent now exceeds the actual length.
    missing.write_bytes(wav(chunk(b'fmt ', fmt[:-2]), data))  # Complete container, missing wBitsPerSample.
    with wave.open(str(pcm), 'rb') as stream:
        require((stream.getnframes(), stream.getframerate(), stream.getsampwidth(), stream.getnchannels()) ==
                (frames, rate, align, 1), 'Incorrect independent PCM fixture')
        require(Fraction(frames, rate) == Fraction(375, 1000) and rate * align * 8 == 576000,
                'Independent PCM duration or stream bitrate mismatch')
    # One second of digital silence, followed by one second of deterministic PCM noise.
    # The decoder is never played. Padding alone can change frame sizes in a CBR file:
    # check the MPEG-1 Layer III per-frame bitrate indices, not an average or file size.
    signal = bytes(44100 * 2) + random.Random(131).randbytes(44100 * 2)
    sp.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 's16le', '-ar', '44100', '-ac', '1', '-i', 'pipe:0',
            '-c:a', 'libmp3lame', '-q:a', '2', str(vbr)], input=signal, check=True, timeout=10)
    packets = json.loads(sp.check_output(['ffprobe', '-v', 'error', '-f', 'mp3', '-select_streams', 'a:0',
                         '-show_entries', 'packet=pos', '-of', 'json', str(vbr)], timeout=10))['packets']
    table = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
    encoded = vbr.read_bytes()
    rates = set()
    for packet in packets:
        pos = int(packet['pos'])
        header = int.from_bytes(encoded[pos:pos + 4], 'big')
        index = (header >> 12) & 15
        require(header >> 21 == 0x7ff and (header >> 19) & 3 == 3 and (header >> 17) & 3 == 1
                and 0 < index < len(table), 'Not a verifiable MPEG-1 Layer III frame')
        rates.add(table[index])
    require(len(rates) > 1, 'The unsupported control must actually have a variable bitrate')
    return pcm, broken, missing, vbr, sorted(rates)


def drop_file(ui, path):
    source = ui.children.start([ui.source, '--drag-file', path], env=ui.env)
    ui.drag_source = source
    try:
        ui.drag('拖入原始文件', '暂存区放置区')
        ui.find('已复制：1', pid=source.pid)
    finally:
        ui.drag_source = None
        ui.children.terminate(source, 'finished-file-drop')
    ui.wait('acknowledged dropped row', lambda: path.name in ui.rows())


def inspect(ui, host, path, duration, bitrate, reason, selected, phase):
    ui.wait('checkboxes before ' + phase, lambda: ui.checked() == selected)
    before = host.observe('before-' + phase)
    item_id, = [item['id'] for item in before['snapshot']['items'] if item['name'] == path.name]
    storage = w.business_storage()
    ui.click('读取音频属性')
    def read_dialog():
        dialogs = [d for d in ui.accessibility.nodes(ui.main.pid, role='dialog') if d.visible and d.name == '音频详情']
        require(len(dialogs) <= 1, 'Ambiguous audio details window')
        if not dialogs:
            return None
        x, y, width, height = dialogs[0].rect
        names = {n.name for n in ui.nodes() if x <= n.rect[0]+n.rect[2]//2 < x+width and y <= n.rect[1]+n.rect[3]//2 < y+height}
        fields = {name for name in names if name.startswith(('时长：', '音频码率：'))}
        if (fields == {'时长：' + duration, '音频码率：' + bitrate} and path.name in names
                and any(reason in name for name in names)):
            return sorted(fields)
        return None
    try:
        fields = ui.wait('visible values for ' + path.name, read_dialog)
        xid = ui.commands.text('xdotool', 'getactivewindow')
        require(xid != ui.xid and ui.commands.text('xdotool', 'getwindowpid', xid) == str(ui.main.pid)
                and same_caption(ui.commands.text('xdotool', 'getwindowname', xid), '音频详情')
                and hex(int(ui.xid)) in ui.commands.text('xprop', '-id', xid, 'WM_TRANSIENT_FOR'),
                'The audio readout is not a native dialog owned by this Portal')
    except AssertionError:
        ui.capture(phase + '-failure')
        raise
    ui.capture(phase)
    ui.key('Escape')
    ui.absent('音频详情')
    ui.wait('native focus restored to Portal', lambda: ui.commands.text('xdotool', 'getactivewindow') == ui.xid)
    after = host.observe('after-' + phase)
    require(after['snapshot'] == before['snapshot'] and mutations(after, None) == mutations(before, None)
            and w.business_storage() == storage, 'Audio detail action wrote staging data: ' + phase)
    require(ui.checked() == selected, 'Reading audio changed the selection: ' + phase)
    return {'phase': phase, 'file': path.name, 'itemId': item_id, 'checked': sorted(selected),
            'displayed': fields, 'requiredExplanation': reason, 'revision': after['snapshot']['revision'],
            'dialogXid': xid, 'portalXid': ui.xid}


def main():
    require(os.environ.get('W7_PORTAL_SCENE') == 'audio-details' and not Path('/dev/snd').exists(),
            'Only the isolated no-audio-device Portal test may run')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ, 'Refusing inherited display')
    report = {'status': 'failed', 'children': [], 'reads': []}
    try:
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        with ExitStack() as stack:
            boot_display(stack, w.PROFILE / 'x11', isolated_socket_dir=True)
            children = w.Children(report)
            stack.callback(children.cleanup)
            host = w.Host(children, 'present', 1, env=dict(os.environ, W7_PORTAL_SCENE='remove-ack-normal'))
            stack.callback(host.close)
            ui = w.UI(children, report)
            stack.callback(ui.accessibility.close)
            ui.launch(host)
            ui.commands.run('xdotool', 'windowsize', '--sync', ui.xid, 1120, 840)
            pcm, broken, missing, vbr, rates = sources(ui.work)
            report['fixture'] = {'frames': 9000, 'sampleRateHz': 24000, 'bitsPerSample': 24, 'channels': 1,
                                 'mpegFrameBitratesKbitPerSecond': rates}
            report['inputs'] = {p.name: w.digest(p.read_bytes()) for p in (pcm, broken, missing, vbr)}
            for path, dur, rate, why in ((pcm, '0.375 s', '576.0 kbit/s', '1000 bit/s'),
                                        (vbr, '未知', '未知', '不支持'),
                                        (missing, '未知', '未知', '格式块'),
                                        (broken, '未知', '未知', '截断')):
                for name in ui.checked():
                    ui.click('选择 ' + name)
                drop_file(ui, path)
                if path == pcm:
                    report['reads'].append(inspect(ui, host, pcm, dur, rate, why, set(), 'unchecked-drop'))
                ui.click('选择 ' + path.name)
                report['reads'].append(inspect(ui, host, path, dur, rate, why, {path.name}, 'selected-' + path.stem))
                if path == vbr:
                    ui.click('选择 ' + pcm.name)
                    report['reads'].append(inspect(ui, host, pcm, '0.375 s', '576.0 kbit/s', '1000 bit/s',
                                                   {vbr.name, pcm.name}, 'multiple-last-pcm'))
            ui.click('内容操作 ' + pcm.name)
            ui.key('Escape')
            report['reads'].append(inspect(ui, host, pcm, '0.375 s', '576.0 kbit/s', '1000 bit/s',
                                           {pcm.name}, 'row-menu-pcm'))
            require(all(w.digest((ui.work / n).read_bytes()) == v for n, v in report['inputs'].items()), 'Source changed')
            report['desktopPid'] = ui.main.pid
        report['status'] = 'passed'
    except Exception as error:
        report['failure'] = str(error) if isinstance(error, AssertionError) else type(error).__name__
        raise
    finally:
        w.save(w.OUTPUT / 'result.json', report)


if __name__ == '__main__':
    main()
