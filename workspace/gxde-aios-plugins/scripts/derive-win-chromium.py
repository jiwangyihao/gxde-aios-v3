#!/usr/bin/env python3
"""Build the Windows Host ZIP from the pinned Chromium snapshot and credited resources."""

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from zipfile import ZipFile, ZipInfo


def check(stream, expected):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        digest.update(block)
    if digest.hexdigest() != expected:
        raise SystemExit(f'{stream.name}: wrong SHA-256: {digest.hexdigest()}, expected {expected}')
    stream.seek(0)


def derive(source, resources, output, pin):
    prefix = pin['folder'] + '/'
    with ZipFile(source) as upstream, ZipFile(output, 'w') as archive:
        for entry in upstream.infolist():
            name = entry.filename
            if not name.startswith(prefix):
                raise SystemExit(f'Unexpected Chromium path: {name}')
            if entry.is_dir() or name[len(prefix):].split('/')[0] in pin['exclude']:
                continue
            # Preserve upstream order; fixed DOS epoch, Unix attributes and STORE
            # make the bytes independent of local time, OS and zlib version.
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            with archive.open(info, 'w') as dest:
                if name == prefix + 'resources.pak':
                    shutil.copyfileobj(resources, dest, 1024 * 1024)
                else:
                    with upstream.open(entry) as src:
                        shutil.copyfileobj(src, dest, 1024 * 1024)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('resources', type=Path)
    parser.add_argument('output', type=Path, help='new ZIP for browser-cache.mjs prepare --chromium --archive')
    args = parser.parse_args()
    pins = json.loads(Path(__file__).with_name('browser-pins.json').read_text(encoding='utf-8'))
    pin = pins['chromiumTargets']['win32-x64']
    with args.snapshot.open('rb') as source, args.resources.open('rb') as resources:
        check(source, pin['archiveSha256'])
        check(resources, pin['resourcesSha256'])
        output = args.output.open('x+b')
        try:
            with output:
                derive(source, resources, output, pin)
                output.seek(0)
                check(output, pin['derivedArchiveSha256'])
        except BaseException:
            args.output.unlink(missing_ok=True)
            raise
    print(pin['derivedArchiveSha256'], args.output)


if __name__ == '__main__':
    main()
