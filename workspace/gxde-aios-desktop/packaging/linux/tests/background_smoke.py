#!/usr/bin/env python3
"""Real installed F128 consumer checks, UID 1000 and no network; CC0 synthetic inputs."""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
HERE = Path(__file__).resolve()


def inside(mode):
    import importlib.util
    import resource
    import socket
    from PIL import Image
    sys.path.insert(0, str(HERE.parents[3] / 'tests'))
    from portal_single_writer.background_cases import scene, png, measure, require_quality

    out = Path('/mnt/results')
    helper = Path('/mnt/media/gxde-portal-media')
    assert os.getuid() == 1000 and {n for _, n in socket.if_nameindex()} == {'lo'}
    assert Path('/proc/net/route').read_text().strip().count('\n') == 0
    report = {'status': 'failed', 'uid': os.getuid(), 'network': 'loopback-only', 'mode': mode,
              'helperSha256': sha256(helper.read_bytes()).hexdigest(), 'cases': {}, 'qualityFailures': []}

    def execute(name, args, data=None, expected=0):
        started = time.monotonic()
        child = subprocess.run([str(helper), *args], input=data, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=ENV, timeout=60)
        (out / (name + '.stderr')).write_bytes(child.stderr)
        report['cases'][name] = {'exit': child.returncode, 'seconds': time.monotonic() - started,
            'inputSha256': sha256(data).hexdigest() if data else None,
            'outputSha256': sha256(child.stdout).hexdigest(), 'outputBytes': len(child.stdout)}
        assert child.returncode == expected, (name, report['cases'][name], child.stderr.decode(errors='replace'))
        if expected:
            assert not child.stdout, name
        return child.stdout

    def process(name, data, expected=0):
        return execute(name, ['run', 'image', 'remove_background', sha256(data).hexdigest()], data, expected)

    try:
        offered = json.loads(execute('probe', ['probe', 'image']))
        if mode != 'normal':
            assert offered == {}, offered
            process('refuse-unavailable-model', png(scene()[0]), 69)
        else:
            assert offered == {'remove_background': 20 << 20}, offered
            before = None
            if Path('/mnt/before.py').is_file():
                spec = importlib.util.spec_from_file_location('before', '/mnt/before.py')
                before = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(before)
            for name, options in [('texture', {}), ('touching', {'touching': True}),
                                  ('same-colour', {'textured': False}), ('transparent', {'transparent': True})]:
                image, truth = scene(**options)
                data = png(image)
                original = out / (name + '-input.png'); original.write_bytes(data)
                truth.save(out / (name + '-truth.png'))
                output = process(name, data)
                (out / (name + '-result.png')).write_bytes(output)
                with Image.open(BytesIO(output)) as result:
                    assert result.format == 'PNG' and result.mode == 'RGBA' and result.size == image.size
                    properties = measure(image, truth, result)
                    report['cases'][name]['quality'] = properties
                    try:
                        require_quality(image, truth, result)
                        if name == 'same-colour':
                            assert result.getchannel('A').crop((280, 290, 350, 350)).getextrema()[0] > 240
                        if name == 'touching':
                            assert result.getchannel('A').crop((0, 260, 3, 300)).getextrema()[0] > 230
                    except AssertionError as error:
                        report['qualityFailures'].append({'case': name, 'error': str(error)})
                assert original.read_bytes() == data
                report['cases'][name]['originalUnchanged'] = True
                if before:
                    try:
                        old = before.remove_background(data)
                        (out / (name + '-old.png')).write_bytes(old)
                        with Image.open(BytesIO(old)) as result:
                            report['cases'][name]['before'] = {'status': 'png', **measure(image, truth, result)}
                    except ValueError as error:
                        report['cases'][name]['before'] = {'status': 'refused', 'error': str(error)}
            process('byte-limit', bytes((20 << 20) + 1), 75)
            process('pixel-limit', png(Image.new('RGB', (4097, 4096))), 75)
            process('dimension-limit', png(Image.new('RGB', (8193, 3))), 75)
            process('small-image', png(Image.new('RGB', (2, 32))), 65)
            process('all-transparent', png(Image.new('RGBA', (32, 32), (100, 50, 20, 0))), 66)
            animation = BytesIO()
            Image.new('RGB', (32, 32), 'red').save(animation, 'PNG', save_all=True,
                                                append_images=[Image.new('RGB', (32, 32), 'blue')], duration=100)
            process('animated-image', animation.getvalue(), 65)
            execute('digest-mismatch', ['run', 'image', 'remove_background', '0' * 64], data, 65)
            assert not report['qualityFailures'], report['qualityFailures']
        report['peakChildRssKiB'] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        report['status'] = 'passed'
    finally:
        (out / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    return 0


def main():
    if len(sys.argv) == 3 and sys.argv[1] == 'inside':
        return inside(sys.argv[2])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--media-dir', type=Path, required=True, help='real prepared/installed PortalMedia directory')
    parser.add_argument('--output', type=Path, required=True, help='new evidence directory')
    parser.add_argument('--before', type=Path, help='saved old background.py for comparison; never installed')
    args = parser.parse_args()
    media = args.media_dir.resolve(strict=True)
    output = args.output.resolve()
    if output.is_relative_to(media) or media.is_relative_to(output):
        raise ValueError('Evidence and installation must be separate')
    output.mkdir(mode=0o755)
    source = HERE.parents[4]
    relative = HERE.relative_to(source)
    assets = json.loads((media / 'background-lock.json').read_text())['assets']
    corrupt = {}
    for role in ('semantic', 'decoder'):
        path = output / (role + '-corrupt.onnx')
        with path.open('wb') as stream:
            stream.truncate(assets[role]['bytes'])
        corrupt[role] = path
    failures = []
    try:
        for mode in ('normal', 'missing', 'corrupt', 'missing-encoder', 'corrupt-decoder'):
            result = output / mode; result.mkdir(mode=0o777); result.chmod(0o777)
            command = ['/usr/bin/bwrap', '--unshare-all', '--new-session', '--die-with-parent', '--clearenv',
                '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL', '--ro-bind', '/usr', '/usr',
                '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
                '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run',
                '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind', str(source), '/mnt/source',
                '--ro-bind', '/etc/alternatives', '/etc/alternatives',
                '--ro-bind', str(media), '/mnt/media', '--bind', str(result), '/mnt/results', '--chdir', '/tmp']
            if args.before:
                command += ['--ro-bind', str(args.before.resolve(strict=True)), '/mnt/before.py']
            if mode == 'missing':
                command += ['--tmpfs', '/mnt/media/rembg']
            elif mode == 'corrupt':
                command += ['--ro-bind', str(corrupt['semantic']), '/mnt/media/rembg/' + assets['semantic']['name']]
            elif mode == 'missing-encoder':
                command += ['--ro-bind', '/dev/null', '/mnt/media/rembg/' + assets['encoder']['name']]
            elif mode == 'corrupt-decoder':
                command += ['--ro-bind', str(corrupt['decoder']), '/mnt/media/rembg/' + assets['decoder']['name']]
            for name, value in ENV.items():
                command += ['--setenv', name, value]
            command += ['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-I', '-B',
                        '/mnt/source/' + relative.as_posix(), 'inside', mode]
            (result / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
            with (result / 'stdout.log').open('wb') as stdout, (result / 'stderr.log').open('wb') as stderr:
                child = subprocess.run(command, env=ENV, stdout=stdout, stderr=stderr, timeout=240)
            (result / 'exit').write_text(str(child.returncode) + '\n')
            if child.returncode:
                failures.append(mode)
    finally:
        for path in corrupt.values():
            path.unlink()
    print(json.dumps({'status': 'failed' if failures else 'passed', 'failedModes': failures, 'evidence': str(output)}))
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
