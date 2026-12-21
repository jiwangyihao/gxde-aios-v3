#!/usr/bin/env python3
"""Build Chromium.app from the existing Relink graph. Run beside src/ on macOS."""

import argparse
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def idle():
    output = subprocess.check_output(
        ['ioreg', '-c', 'IOHIDSystem', '-r', '-d', '1'], text=True, timeout=4)
    match = re.search(r'"HIDIdleTime" = (\d+)', output)
    return match and int(match[1]) > 300_000_000_000


def build(src, env, deadline):
    interrupted = False

    def interrupt(signum, frame):
        nonlocal interrupted
        interrupted = True

    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupt)

    # //chrome:chrome builds :chrome_app, including :chrome_versioned_bundle_data.
    process = subprocess.Popen(
        ['third_party/ninja/ninja', '-C', 'out/Relink', '-d', 'keeprsp',
         '-j', '5', '-k', '1', 'chrome'], cwd=src, env=env, start_new_session=True)
    try:
        while not interrupted and time.time() < deadline:
            try:
                return process.wait(timeout=min(5, max(0, deadline - time.time())))
            except subprocess.TimeoutExpired:
                if time.time() >= deadline or not idle():
                    break
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
    sys.exit('Build interrupted or idle window ended; resume in the next window')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', type=int, required=True, help='window start (Unix seconds)')
    parser.add_argument('--stop', type=int, required=True, help='window end (Unix seconds)')
    args = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('requires macOS')
    root = Path.cwd()
    src = root / 'src'
    out = src / 'out/Relink'
    if not (out / 'build.ninja').is_file():
        parser.error(f'missing existing graph: {out}/build.ninja')
    # Leave time for Ninja and any remaining subprocesses to shut down.
    deadline = args.stop - 35
    if not args.start <= time.time() < deadline or not idle():
        sys.exit('Outside idle build window')
    commands = subprocess.check_output(['ps', '-axo', 'comm='], text=True, timeout=4)
    if any(Path(cmd.strip()).name in ('ninja', 'autoninja') for cmd in commands.splitlines()):
        sys.exit('Ninja already running')

    env = os.environ.copy()
    env.pop('LIBRARY_PATH', None)
    env.update(GOPATH=str(root / 'gopath'), GOCACHE=str(root / 'gocache'),
               GOTOOLCHAIN='local', GOENV='off', GOTELEMETRY='off', GOMAXPROCS='4',
               PYTHONDONTWRITEBYTECODE='1', PATH=os.pathsep.join((
                   str(src / 'third_party/cpython3/host/bin'),
                   str(src / 'third_party/ninja'), env['PATH'])))
    rc = build(src, env, deadline)
    if rc:
        sys.exit(rc if rc > 0 else 128 - rc)

    app = out / 'Chromium.app'
    contents = app / 'Contents'
    framework = contents / 'Frameworks/Chromium Framework.framework'
    for binary in (contents / 'MacOS/Chromium', framework / 'Chromium Framework'):
        if not binary.is_file() or not os.access(binary, os.X_OK):
            sys.exit(f'Missing executable: {binary}; app bundles: {list(out.glob("*.app"))}')
    print(app)


if __name__ == '__main__':
    main()
