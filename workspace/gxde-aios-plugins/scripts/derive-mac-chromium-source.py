#!/usr/bin/env python3
"""Extract Chromium Mac source text and notices from the pinned, xz-decoded tar.

Write the output tar to stdout. Keep the JSON Lines omission index alongside it.
Only a local copy of the official input can supply omitted data, not this index.
"""

import argparse
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path

# chromium-153.0.8010.0.tar.xz, generation 1787060839494277, after xz -dc
BASE_SHA256 = 'f9143f9918836495bb76b6ceae098c9651ca802c5d45dd909961d2e6938605d0'
BUNDLE = re.compile(
    r'/(?:build/linux/[^/]+-sysroot|buildtools/linux64(?:-format)?|'
    r'third_party/(?:llvm-build(?:-tools)?|llvm-libclang|rust-toolchain|'
    r'cpython3/(?:host|linux-amd64)|node/linux|jdk/current|typescript/linux-x64))/')
NOTICE = re.compile(r'^(?:licen[cs]es?|copying|notice|copyright|authors)(?:[._-]|$)', re.I)
RESOURCE = re.compile(r'\.(?:png|jpe?g|gif|webp|icns|ico|ttf|otf|woff2?|pnm)$', re.I)
COMPILED = re.compile(
    r'\.(?:a|o|obj|so(?:\.\d+)*|dll|exe|dylib|lib|class|jar|wasm|pyc|pyo|'
    r'rlib|rmeta|dex|apk|aar|whl|zip|gz|xz|bz2|zst|tar|tgz|7z|bin)$', re.I)


def exclusion(member, data):
    name = member.name.rsplit('/', 1)[-1]
    notice = NOTICE.match(name)
    if member.issym() and notice and '/.bin/' not in member.name:
        return None
    if not member.isfile():
        return 'link-or-special'
    if notice and b'\0' not in data:
        return None
    if BUNDLE.search(member.name) and not (
            name.endswith(('.gn', '.gni')) or name in ('VERSION', 'cr_build_revision')):
        return 'host-bundle'
    if data.startswith((b'\x7fELF', b'MZ', b'!<arch>\n', b'\0asm', b'\xcf\xfa\xed\xfe',
                        b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbe')):
        return 'compiled-signature'
    if RESOURCE.search(name) or name == 'icudtl.dat':
        return 'resource-candidate'
    if COMPILED.search(member.name):
        return 'compiled-or-container-name'
    if b'\0' in data:
        return 'nul'
    try:
        data.decode('utf-8')
    except UnicodeDecodeError:
        return 'non-utf8'
    return None


def derive(source, index, output):
    # Keep the official tar records (including long names, modes and padding) intact.
    with tarfile.open(fileobj=source, mode='r:', stream=True) as archive:
        for member in archive:
            source.seek(member.offset)
            header = source.read(member.offset_data - member.offset)
            data = source.read(member.size)
            padding = source.read(-member.size % 512)
            reason = None if member.isdir() else exclusion(member, data)
            if reason:
                index.write(json.dumps([member.name, reason, member.offset,
                                        len(header) + len(data) + len(padding),
                                        hashlib.sha256(data).hexdigest()]) + '\n')
            else:
                output.write(header)
                output.write(data)
                output.write(padding)
        output.write(bytes(1024))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path, help='uncompressed official 153.0.8010.0 tar')
    parser.add_argument('omissions', type=Path, help='new JSONL file')
    args = parser.parse_args()
    with args.baseline.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != BASE_SHA256:
            raise SystemExit('Wrong decoded Chromium baseline')
        source.seek(0)
        with args.omissions.open('x', encoding='utf-8') as index:
            derive(source, index, sys.stdout.buffer)


if __name__ == '__main__':
    main()
