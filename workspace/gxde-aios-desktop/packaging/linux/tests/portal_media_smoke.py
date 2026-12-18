#!/usr/bin/env python3
"""Real, offline consumer-path checks on installed media; all inputs are synthetic."""
from __future__ import annotations

import argparse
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

ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
HELPER = Path('/mnt/install/usr/libexec/gxde-aios/portal-media/gxde-portal-media')
RATE = 16000


def run_inside():
    import numpy as np
    from PIL import Image, ImageDraw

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

        image = Image.new('RGB', (240, 180), 'white')
        draw = ImageDraw.Draw(image)
        draw.rectangle((22, 36, 220, 163), fill='teal')
        draw.ellipse((80, 70, 160, 110), fill='white')
        png = BytesIO(); image.save(png, 'PNG')
        original = save('input.png', png.getvalue())
        transparent = save('background-removed.png', process('background', 'image', 'remove_background', original))
        with Image.open(BytesIO(transparent)) as result:
            assert result.mode == 'RGBA' and result.size == (240, 180)
            assert result.getpixel((0, 0))[3] == 0
            assert result.getpixel((50, 50)) == (0, 128, 128, 255)
            assert result.getpixel((120, 90)) == (255, 255, 255, 255)
        report['cases']['background']['alpha'] = [0, 255, 255]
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

        reference = np.frombuffer(pcm, '<i2').astype(float) * .65
        t = np.arange(len(reference)) / RATE
        left = reference + 3000 * np.sin(2 * np.pi * 725 * t)
        right = reference + 3000 * np.sin(2 * np.pi * 1480 * t)
        stereo = save('stereo.wav', wav(np.stack((left, right), axis=1).astype('<i2').tobytes(), 2))
        stem = save('vocals.wav', process('vocals', 'audio', 'extract_vocals', stereo))
        with wave.open(BytesIO(stem), 'rb') as sound:
            assert (sound.getnchannels(), sound.getsampwidth(), sound.getframerate(), sound.getnframes()) == (1, 2, RATE, len(reference))
            samples = np.frombuffer(sound.readframes(len(reference)), '<i2').astype(float)
        correlation = float(np.corrcoef(samples, reference)[0, 1])
        residual = [float(abs(samples @ np.exp(2j * np.pi * f * t)) * 2 / len(t)) for f in (725, 1480)]
        assert correlation > .85 and max(residual) < 150, (correlation, residual)
        report['cases']['vocals'].update(voiceCorrelation=correlation, sideAmplitudes=residual, inputSideAmplitude=3000)
        assert (out / 'stereo.wav').read_bytes() == stereo

        for label, kind, action, limit in (('image-byte-limit', 'image', 'remove_background', 20 << 20),
                ('vocals-byte-limit', 'audio', 'extract_vocals', 8 << 20),
                ('wav-byte-limit', 'audio', 'transcribe', 30 << 20),
                ('mp4-byte-limit', 'video', 'transcribe', 30 << 20)):
            process(label, kind, action, bytes(limit + 1), 75)
        process('duration-limit', 'audio', 'transcribe', wav(bytes(RATE * 121 * 2)), 75)
        process('mono-refusal', 'audio', 'extract_vocals', mono, 68)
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
        '--ro-bind', str(root), '/mnt/install', '--ro-bind', str(Path(__file__).resolve()), '/mnt/check.py',
        '--bind', str(results), '/mnt/results', '--chdir', '/tmp']
    for key, value in ENV.items():
        command.extend(['--setenv', key, value])
    for namespace in ('user', 'mnt', 'net', 'pid'):
        command.extend(['--setenv', 'OUTER_' + namespace, os.readlink('/proc/self/ns/' + namespace)])
    command.extend(['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-I', '-B', '/mnt/check.py', 'inside'])
    (output / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    with (output / 'stdout.log').open('wb') as stdout, (output / 'stderr.log').open('wb') as stderr:
        child = subprocess.run(command, env=ENV, stdout=stdout, stderr=stderr, timeout=110)
    (output / 'exit').write_text(str(child.returncode) + '\n')
    print(json.dumps({'exit': child.returncode, 'evidence': str(output)}))
    return child.returncode


if __name__ == '__main__':
    os.umask(0o077)
    raise SystemExit(main())
