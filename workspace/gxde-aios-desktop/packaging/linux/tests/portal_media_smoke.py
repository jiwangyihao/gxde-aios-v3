#!/usr/bin/env python3
"""Real, offline consumer-path checks on installed media; all inputs are synthetic."""
from __future__ import annotations

import argparse
import array
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import wave
sys.path.insert(0, str(Path(__file__).resolve().parent))
from vocals_fixture import tracks, mixture, encode, decode, quality

ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
HELPER = Path('/mnt/install/usr/libexec/gxde-aios/portal-media/gxde-portal-media')
RATE = 16000


def check_onset(execute, process, wav):
    # A short first word and a brief digital pause can fall entirely before
    # Silero's first segment even after the usual 300 ms of left context.
    def speak(text):
        pcm = execute('onset-' + text.split()[0], ['/usr/bin/ffmpeg', '-nostdin', '-v', 'error',
                      '-f', 'lavfi', '-i', f'flite=text={text}:voice=rms', '-ar', str(RATE),
                      '-ac', '1', '-f', 's16le', 'pipe:1'])
        samples = array.array('h', pcm)
        first = next(i for i, value in enumerate(samples) if abs(value) >= 32)
        last = next(i for i in reversed(range(len(samples))) if abs(samples[i]) >= 32)
        return pcm[2 * first:2 * (last + 1)]

    phrase = speak('Take') + bytes(320 * 32) + speak('the train to the city.') + bytes(640 * 32)
    for silence_ms in (0, 1024):
        pcm = bytes(silence_ms * 32) + phrase
        mono = process(f'onset-{silence_ms}', 'audio', 'transcribe', wav(pcm))
        text = mono.decode().lower()
        assert text.startswith('take ') and 'train' in text, text
        stereo = array.array('h')
        for sample in array.array('h', pcm):
            stereo.extend((sample, -sample))
        inverse = process(f'inverse-{silence_ms}', 'audio', 'transcribe', wav(stereo.tobytes(), 2))
        assert inverse == mono, (inverse, mono)


def run_inside():
    import numpy as np
    from PIL import Image, ImageDraw
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'tests'))
    from portal_single_writer.background_cases import scene, png, require_quality

    out = Path('/mnt/results')
    assert os.getuid() == 1000
    assert {name for _, name in socket.if_nameindex()} == {'lo'}
    assert Path('/proc/net/route').read_text().strip().count('\n') == 0
    for namespace in ('user', 'mnt', 'net', 'pid'):
        assert os.readlink('/proc/self/ns/' + namespace) != os.environ['OUTER_' + namespace]
    report = {'status': 'failed', 'network': 'loopback-only', 'cases': {}, 'helperSha256': sha256(HELPER.read_bytes()).hexdigest()}

    def execute(label, argv, *, data=None, expected=0, timeout=30):
        started = time.monotonic()
        child = subprocess.run(list(map(str, argv)), input=data, cwd=HELPER.parent, env=ENV,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        (out / (label + '.stderr')).write_bytes(child.stderr)
        record = {'argv': list(map(str, argv)), 'exit': child.returncode, 'seconds': time.monotonic() - started,
                  'inputBytes': len(data) if data else 0, 'outputBytes': len(child.stdout),
                  'outputSha256': sha256(child.stdout).hexdigest()}
        report['cases'][label] = record
        assert child.returncode == expected, (label, record, child.stderr.decode(errors='replace'))
        if expected:
            assert not child.stdout, label + ' emitted output on refusal'
        return child.stdout

    def process(label, kind, action, data, expected=0):
        return execute(label, [HELPER, 'run', kind, action, sha256(data).hexdigest()],
                       data=data, expected=expected, timeout=110)

    def wav(pcm, channels=1):
        stream = BytesIO()
        with wave.open(stream, 'wb') as sound:
            sound.setparams((channels, 2, RATE, 0, 'NONE', ''))
            sound.writeframes(pcm)
        return stream.getvalue()

    def save(name, content):
        (out / name).write_bytes(content)
        return content

    try:
        assert json.loads(execute('probe-image', [HELPER, 'probe', 'image'])) == {'remove_background': 20 << 20}
        assert json.loads(execute('probe-audio', [HELPER, 'probe', 'audio'])) == {'extract_vocals': 8 << 20, 'transcribe': 30 << 20}
        assert json.loads(execute('probe-video', [HELPER, 'probe', 'video'])) == {'transcribe': 30 << 20}

        image, truth = scene()
        original = save('input.png', png(image))
        transparent = save('background-removed.png', process('background', 'image', 'remove_background', original))
        with Image.open(BytesIO(transparent)) as result:
            assert result.mode == 'RGBA' and result.size == image.size
            report['cases']['background']['quality'] = require_quality(image, truth, result)
        assert (out / 'input.png').read_bytes() == original

        pcm = execute('flite', ['/usr/bin/ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
            'flite=text=Welcome to the library. Please open the window.:voice=slt', '-af',
            'adelay=400,apad=pad_dur=0.7', '-ar', str(RATE), '-ac', '1', '-f', 's16le', 'pipe:1'])
        mono = save('speech.wav', wav(pcm))
        execute('make-video', ['/usr/bin/ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
            'color=c=teal:s=160x90:r=10', '-i', out / 'speech.wav', '-shortest', '-c:v', 'mpeg4', '-c:a', 'aac', out / 'speech.mp4'])
        video = (out / 'speech.mp4').read_bytes()
        streams = json.loads(execute('video-streams', ['/usr/bin/ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type',
                            '-of', 'json', out / 'speech.mp4']))
        assert sorted(s['codec_type'] for s in streams['streams']) == ['audio', 'video']
        for label, kind, data in (('wav-transcribe', 'audio', mono), ('mp4-transcribe', 'video', video)):
            transcript = process(label, kind, 'transcribe', data).decode('utf-8').strip()
            save(label + '.txt', transcript.encode('utf-8'))
            assert 'library' in transcript.lower() and 'window' in transcript.lower(), transcript
            report['cases'][label]['text'] = transcript
        assert (out / 'speech.wav').read_bytes() == mono and (out / 'speech.mp4').read_bytes() == video
        check_onset(execute, process, wav)

        parts = tracks()
        mixed, reference, backing = mixture(parts, 'offcentre')
        stereo = save('stereo.wav', encode(mixed))
        stem = save('vocals.wav', process('vocals', 'audio', 'extract_vocals', stereo))
        samples, shape = decode(stem)
        assert shape == (2, 2, RATE, len(reference)), shape
        metrics = quality(samples, reference, backing, mixed)
        assert metrics['improvementDb'] > 4 and metrics['siSdrDb'] > 5, metrics
        assert metrics['relativeMusicRejectionDb'] > 10, metrics
        report['cases']['vocals'].update(metrics)
        assert (out / 'stereo.wav').read_bytes() == stereo

        for label, kind, action, limit in (('image-byte-limit', 'image', 'remove_background', 20 << 20),
                ('vocals-byte-limit', 'audio', 'extract_vocals', 8 << 20),
                ('wav-byte-limit', 'audio', 'transcribe', 30 << 20),
                ('mp4-byte-limit', 'video', 'transcribe', 30 << 20)):
            process(label, kind, action, bytes(limit + 1), 75)
        process('duration-limit', 'audio', 'transcribe', wav(bytes(RATE * 121 * 2)), 75)
        mono_mix, mono_voice, mono_backing = mixture(parts, 'mono')
        mono_stem, shape = decode(process('mono-vocals', 'audio', 'extract_vocals', encode(mono_mix)))
        assert shape == (1, 2, RATE, len(mono_voice)), shape
        assert quality(mono_stem, mono_voice, mono_backing, mono_mix)['improvementDb'] > 4
        execute('digest-refusal', [HELPER, 'run', 'image', 'remove_background', '0' * 64], data=original, expected=65)
        report['status'] = 'passed'
    finally:
        (out / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False))


def main():
    if sys.argv[1:] == ['inside']:
        run_inside()
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True, help='private extracted/installed package root, containing usr/')
    parser.add_argument('--output', type=Path, required=True, help='new evidence root')
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    output = args.output.resolve()
    if output.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError('Evidence and installation roots must be separate')
    output.mkdir(mode=0o700)
    results = output / 'results'; results.mkdir(mode=0o777); results.chmod(0o777)
    command = ['/usr/bin/bwrap', '--unshare-all', '--new-session', '--die-with-parent', '--clearenv',
        '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL', '--ro-bind', '/usr', '/usr',
        '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
        '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run', '--dir', '/etc',
        '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind-try', '/etc/alternatives', '/etc/alternatives',
        '--ro-bind', str(root), '/mnt/install', '--ro-bind', str(Path(__file__).resolve().parents[4]), '/mnt/source',
        '--bind', str(results), '/mnt/results', '--chdir', '/tmp']
    for key, value in ENV.items():
        command.extend(['--setenv', key, value])
    for namespace in ('user', 'mnt', 'net', 'pid'):
        command.extend(['--setenv', 'OUTER_' + namespace, os.readlink('/proc/self/ns/' + namespace)])
    command.extend(['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-I', '-B',
                    '/mnt/source/gxde-aios-desktop/packaging/linux/tests/portal_media_smoke.py', 'inside'])
    (output / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    with (output / 'stdout.log').open('wb') as stdout, (output / 'stderr.log').open('wb') as stderr:
        child = subprocess.run(command, env=ENV, stdout=stdout, stderr=stderr, timeout=110)
    (output / 'exit').write_text(str(child.returncode) + '\n')
    print(json.dumps({'exit': child.returncode, 'evidence': str(output)}))
    return child.returncode


if __name__ == '__main__':
    os.umask(0o077)
    raise SystemExit(main())
