#!/usr/bin/env python3
"""Real Portal Demucs probe/run, quality, refusal and profile checks, network-isolated."""
import argparse
import cProfile
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import pstats
import resource
import shutil
import socket
import subprocess
import sys
import time

sys.dont_write_bytecode = True
ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1'}


def inside():
    import numpy as np
    from vocals_fixture import tracks, mixture, encode, decode, quality
    out = Path('/mnt/results')
    helper = Path('/mnt/media/gxde-portal-media')
    assert os.getuid() == 1000 and {n for _, n in socket.if_nameindex()} == {'lo'}
    report = {'status': 'failed', 'uid': os.getuid(), 'network': 'loopback-only',
              'helperSha256': sha256(helper.read_bytes()).hexdigest(), 'cases': {}, 'quality': {}}

    def call(label, argv, data=None, expected=0):
        started = time.perf_counter()
        child = subprocess.run(list(map(str, argv)), input=data, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=ENV, timeout=60)
        (out / (label + '.stderr')).write_bytes(child.stderr)
        record = {'argv': list(map(str, argv)), 'exit': child.returncode, 'seconds': time.perf_counter() - started,
                  'inputBytes': len(data) if data else 0, 'outputBytes': len(child.stdout),
                  'outputSha256': sha256(child.stdout).hexdigest()}
        report['cases'][label] = record
        assert child.returncode == expected, (label, record, child.stderr.decode(errors='replace'))
        if expected:
            assert not child.stdout, label + ' emitted output after refusal'
        return child.stdout

    def run(label, data, expected=0, program=helper, digest=None):
        return call(label, [program, 'run', 'audio', 'extract_vocals', digest or sha256(data).hexdigest()], data, expected)

    try:
        capabilities = json.loads(call('probe', [helper, 'probe', 'audio']))
        assert capabilities['extract_vocals'] == 8 << 20
        parts = tracks()
        for name, samples in parts.items():
            (out / (name + '-reference.wav')).write_bytes(encode(samples))
        old = None
        if Path('/mnt/baseline.py').is_file():
            spec = importlib.util.spec_from_file_location('baseline', '/mnt/baseline.py')
            old = importlib.util.module_from_spec(spec); spec.loader.exec_module(old)
        for scene in ('mono', 'offcentre', 'centred-music', 'overlap'):
            selected = tracks(10) if scene == 'overlap' else parts
            mixed, voice, backing = mixture(selected, 'offcentre' if scene == 'overlap' else scene)
            original = encode(mixed)
            source = out / (scene + '-mix.wav'); source.write_bytes(original)
            stem = run(scene, original)
            (out / (scene + '-vocals.wav')).write_bytes(stem)
            estimate, shape = decode(stem)
            assert shape == (mixed.shape[1], 2, 16000, len(mixed)), shape
            metrics = quality(estimate, voice, backing, mixed)
            if old:
                try:
                    previous = old.extract_vocals(original)
                    (out / (scene + '-old.wav')).write_bytes(previous)
                    previous, _ = decode(previous)
                    metrics['old'] = quality(previous, voice, backing, mixed)
                    metrics['gainOverOldDb'] = metrics['siSdrDb'] - metrics['old']['siSdrDb']
                except ValueError:
                    metrics['old'] = {'refused': True}
            report['quality'][scene] = metrics
            assert source.read_bytes() == original
            assert metrics['improvementDb'] > 4 and metrics['siSdrDb'] > 5, metrics
            assert metrics['relativeMusicRejectionDb'] > 10, metrics
            if 'gainOverOldDb' in metrics:
                assert metrics['gainOverOldDb'] > 3, metrics
        run('byte-limit', bytes((8 << 20) + 1), 75)
        run('duration-limit', encode(np.zeros((16000 * 120 + 1, 1))), 75)
        run('digest-refusal', original, 65, digest='0' * 64)
        run('format-refusal', b'not a WAV file', 68)
        for scene in ('missing-model', 'missing-dependency', 'corrupt-model'):
            root = Path('/tmp') / scene; root.mkdir()
            for name in ('gxde-portal-media', 'audio.py', 'vocals.py', 'model-lock.json', 'demucs-lock.json'):
                shutil.copyfile(helper.parent / name, root / name)
            (root / 'gxde-portal-media').chmod(0o755)
            runtime = root / 'demucs'; runtime.mkdir()
            shutil.copyfile(helper.parent / 'demucs/runtime.json', runtime / 'runtime.json')
            if scene != 'missing-dependency':
                (runtime / 'python').symlink_to(helper.parent / 'demucs/python', target_is_directory=True)
            if scene == 'corrupt-model':
                with (runtime / 'hdemucs_high_trained.pt').open('wb') as damaged:
                    damaged.truncate((helper.parent / 'demucs/hdemucs_high_trained.pt').stat().st_size)
            elif scene == 'missing-dependency':
                (runtime / 'hdemucs_high_trained.pt').symlink_to(helper.parent / 'demucs/hdemucs_high_trained.pt')
            assert 'extract_vocals' not in json.loads(call(scene + '-probe', [root / 'gxde-portal-media', 'probe', 'audio']))
            run(scene + '-run', original, 69, root / 'gxde-portal-media')
        # Scaled profile separates Python/model cold load from neural inference.
        # The consumer above still processes each complete eight-second mixture.
        sys.path.insert(0, str(helper.parent))
        import vocals
        profile = cProfile.Profile(); profile.enable()
        start = time.perf_counter(); vocals._engine(); loaded = time.perf_counter()
        small = encode(mixed[:32000]); vocals.extract_vocals(small); inferred = time.perf_counter()
        profile.disable(); profile.dump_stats(str(out / 'demucs-profile.pstats'))
        with (out / 'demucs-profile.txt').open('w') as stream:
            pstats.Stats(profile, stream=stream).strip_dirs().sort_stats('cumulative').print_stats(35)
        report['profile'] = {'loadSeconds': loaded - start, 'twoSecondExtractSeconds': inferred - loaded,
                             'maxRssKiB': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                             'childMaxRssKiB': resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}
        report['status'] = 'passed'
    finally:
        (out / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


def main():
    if sys.argv[1:] == ['inside']:
        inside(); return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--media-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--baseline', type=Path)
    args = parser.parse_args()
    media = args.media_dir.resolve(strict=True)
    output = args.output.resolve(); output.mkdir(mode=0o700)
    results = output / 'results'; results.mkdir(mode=0o777); results.chmod(0o777)
    here = Path(__file__).resolve().parent
    command = ['/usr/bin/bwrap', '--unshare-all', '--new-session', '--die-with-parent', '--clearenv',
        '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL', '--ro-bind', '/usr', '/usr',
        '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
        '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run', '--dir', '/etc',
        '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind-try', '/etc/alternatives', '/etc/alternatives',
        '--ro-bind', str(media), '/mnt/media', '--ro-bind', str(here), '/mnt/tests',
        '--bind', str(results), '/mnt/results', '--chdir', '/tmp']
    if args.baseline:
        command += ['--ro-bind', str(args.baseline.resolve(strict=True)), '/mnt/baseline.py']
    for key, value in ENV.items():
        command += ['--setenv', key, value]
    command += ['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-B', '/mnt/tests/demucs_consumer.py', 'inside']
    (output / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    with (output / 'stdout.log').open('wb') as stdout, (output / 'stderr.log').open('wb') as stderr:
        child = subprocess.run(command, env=ENV, stdout=stdout, stderr=stderr, timeout=180)
    (output / 'exit').write_text(str(child.returncode) + '\n')
    print(json.dumps({'exit': child.returncode, 'evidence': str(output)}))
    return child.returncode


if __name__ == '__main__':
    raise SystemExit(main())
