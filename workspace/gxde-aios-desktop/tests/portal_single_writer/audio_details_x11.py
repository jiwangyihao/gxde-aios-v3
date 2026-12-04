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
from attachments.verify import boot_display, require


def chunk(tag, body):
    return tag + struct.pack('<I', len(body)) + body + bytes(len(body) % 2)


def wav(*chunks):
    body = b'WAVE' + b''.join(chunks)
    return b'RIFF' + struct.pack('<I', len(body)) + body


def sources(directory):
    rate, frames, align = 24000, 9000, 3
    fmt = struct.pack('<HHIIHH', 1, 1, rate, rate * align, align, 24)
    data = chunk(b'data', b'\x01\x02\x03' * frames)
    raw = wav(chunk(b'JUNK', bytes(8193)), chunk(b'fmt ', fmt), data)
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


def inspect(ui, path, duration, bitrate, reason):
    require(ui.checked() == {path.name}, 'Expected a single selected service item')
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
    fields = ui.wait('visible values for ' + path.name, read_dialog)
    ui.key('Escape')
    ui.absent('音频详情')
    return {'file': path.name, 'displayed': fields, 'requiredExplanation': reason}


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
            host = w.Host(children, 'present', 1)
            stack.callback(host.close)
            ui = w.UI(children, report)
            stack.callback(ui.accessibility.close)
            ui.launch(host)
            pcm, broken, missing, vbr, rates = sources(ui.work)
            report['fixture'] = {'frames': 9000, 'sampleRateHz': 24000, 'bitsPerSample': 24, 'channels': 1,
                                 'mpegFrameBitratesKbitPerSecond': rates}
            report['inputs'] = {p.name: w.digest(p.read_bytes()) for p in (pcm, broken, missing, vbr)}
            for path, dur, rate, why in ((pcm, '0.375 s', '576.0 kbit/s', '1000 bit/s'),
                                        (vbr, '未知', '未知', '不支持'),
                                        (missing, '未知', '未知', '格式块'),
                                        (broken, '未知', '未知', '截断')):
                ui.stage_file(path)
                ui.wait('sole selected audio', lambda: ui.checked() == {path.name})
                before = host.observe('before-' + path.stem)['snapshot']
                report['reads'].append(inspect(ui, path, dur, rate, why))
                after = host.observe('after-' + path.stem)['snapshot']
                require(before == after, 'Reading metadata changed authoritative staging')
            ui.click('内容操作 ' + pcm.name)
            ui.key('Escape')
            report['reads'].append(inspect(ui, pcm, '0.375 s', '576.0 kbit/s', '1000 bit/s'))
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
