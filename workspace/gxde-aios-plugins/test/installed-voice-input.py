#!/usr/bin/env python3
"""Linux supervisor for installed-voice-input.mjs (Node 24.12.0 inside bwrap)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

HERE = Path(__file__).resolve().parent
NODE = '/mnt/host/node_modules/node/bin/node'
ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
# The fixed flite/rms sample from the offline voice check, never a user recording.
SAMPLE_SHA256 = '75ba993d063c21cf51fcde6a3c22f3d33f051235e145d0ee09b7025749167242'


def data_file(name, data):
    stream = os.fdopen(os.memfd_create(name), 'w+b')
    stream.write(data)
    stream.seek(0)
    return stream


def run(args):
    host = args.host.resolve(strict=True)
    chrome = args.chrome.resolve(strict=True)
    output = args.output.resolve()
    if any(output.is_relative_to(root) for root in (host, chrome.parent, HERE)):
        raise ValueError('Output must be outside the installation, browser and fixture')
    if chrome.name not in ('chrome', 'chromium', 'headless_shell'):
        raise ValueError('Expected a Chromium executable')
    manifest = json.loads((host / 'gxde-host-runtime.json').read_bytes())
    if manifest['versions']['@deepseek-ai/dsh'] != '0.2.2-rc.1':
        raise ValueError('Unexpected DSH version')
    output.mkdir(mode=0o700)
    cmd = ['/usr/bin/bwrap', '--unshare-all', '--unshare-user', '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL',
           '--die-with-parent', '--new-session', '--clearenv', '--ro-bind', '/usr', '/usr',
           '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
           '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run', '--dir', '/etc',
           '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind-try', '/etc/fonts', '/etc/fonts',
           '--ro-bind', host, '/mnt/host', '--ro-bind', chrome.parent, '/mnt/browser', '--dir', '/mnt/qa',
           '--ro-bind', HERE / 'installed-voice-input.mjs', '/mnt/qa/voice.mjs',
           '--ro-bind', HERE / 'context-host.mjs', '/mnt/qa/context-host.mjs', '--bind', output, '/mnt/results',
           '--chdir', '/tmp', '--setenv', 'HOME', '/tmp/home', '--setenv', 'DSH_HOME', '/tmp/home/dsh',
           '--setenv', 'DSH_AGENTS_HOME', '/tmp/home/agents']
    for key, value in ENV.items():
        cmd.extend(['--setenv', key, value])
    for ns in ('user', 'net', 'mnt', 'pid'):
        cmd.extend(['--setenv', 'OUTER_' + ns, os.readlink('/proc/self/ns/' + ns)])
    if args.assets:
        lock = host / 'node_modules/@deepseek-ai/dsh-experimental-speech-to-text-sensevoice/runtime/assets.json'
        assets = json.loads(lock.read_bytes())
        for directory, asset in (('sensevoice-onnx', assets['models']['int8']),
                                 ('sensevoice-onnx', assets['tokens']), ('silero', assets['vad'])):
            name = asset['name']
            if Path(name).name != name:
                raise ValueError('Invalid model asset name')
            cmd.extend(['--ro-bind', (args.assets / name).resolve(strict=True), f'/mnt/models/{directory}/{name}'])
    if args.sample:
        with args.sample.open('rb') as stream:
            wav = stream.read(302925)
        if hashlib.sha256(wav).hexdigest() != SAMPLE_SHA256:
            raise ValueError('Expected the reference synthetic flite/rms WAV')
        (output / 'phrase.wav').write_bytes(wav)
    elif args.scenario == 'transcribe':
        # Debian FFmpeg dependencies can resolve through /etc/alternatives.
        cmd.extend(['--ro-bind-try', '/etc/alternatives', '/etc/alternatives'])

    # Keep the caller's lock descriptors and stdin out of the sandbox. No
    # persistent passwd/group directory or Node cleanup after the child exits.
    with data_file('passwd', b'qa:x:1000:1000::/tmp/home:/bin/sh\n') as passwd, data_file('group', b'qa:x:1000:\n') as group:
        for stream, path in ((passwd, '/etc/passwd'), (group, '/etc/group')):
            cmd.extend(['--ro-bind-data', str(stream.fileno()), path])
        cmd.extend(['--', '/usr/bin/setpriv', '--no-new-privs', NODE, '/mnt/qa/voice.mjs', 'inside', chrome.name, args.scenario])
        with subprocess.Popen(cmd, env=ENV, stdin=subprocess.DEVNULL, pass_fds=(passwd.fileno(), group.fileno())) as child:
            try:
                rc = child.wait(timeout=80)
            except subprocess.TimeoutExpired:
                child.kill()
                rc = child.wait()
    result = {'code': rc if rc >= 0 else None, 'signal': signal.Signals(-rc).name if rc < 0 else None}
    with (output / 'outer.json').open('x') as stream:
        json.dump(result, stream)
        stream.write('\n')
    return rc if rc >= 0 else 128 - rc


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', type=Path)
    parser.add_argument('chrome', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('scenario', nargs='?', default='setup', choices=('setup', 'cancel', 'denied', 'unavailable', 'transcribe'))
    parser.add_argument('assets', nargs='?', type=Path)
    parser.add_argument('sample', nargs='?', type=Path)
    args = parser.parse_args()
    if (args.scenario == 'setup') != (args.assets is None):
        parser.error('Provide the model asset directory for every scenario except setup')
    if args.sample and args.scenario != 'transcribe':
        parser.error('A synthetic WAV is only valid for transcribe')
    return run(args)


if __name__ == '__main__':
    sys.exit(main())
