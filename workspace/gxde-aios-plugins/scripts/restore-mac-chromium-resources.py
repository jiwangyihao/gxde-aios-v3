#!/usr/bin/env python3
"""Restore local Mac_Arm 1681088 chrome inputs after MacSource/RESTORE.txt.

Use Python 3.11+ and the verified, xz-decoded official base.tar. Without
--only, select all listed tar resources. Optional CIPD zips supply Metal
data and the DevTools mac-arm64 esbuild host tool. Never ship this tree.
"""

import argparse
import hashlib
import json
import tarfile
import zipfile
from pathlib import Path

BASE = 'chromium-153.0.8010.0/'
INDEX_SHA = 'ccbf0df934df3b14158f89e35d95166d78773c3daebb90894f0d1e8aca136f55'
PATHS_SHA = 'c83d289a7aa446096174db55f2820a61ce0c94906856f77fb1df7ebb17819d35'
DEPS_SHA = '8e2163378d9fd7e1c2bb9956246e2d523faa70583c5a8ba978077b48fdbe2748'
METAL = 'ui/gl/resources/angle-metal/gpu_shader_cache.bin'
METAL_ZIP_SHA = '4b414f3952ab81a8aacae476d1248788fa2b2e061ecf6f5b7f011d281a1b50c3'
METAL_SHA = 'd3fc3a27c1d9a651f5d470e0f6ef2e06094ec5ad58c68b497b22b312442fdb8d'
DEVTOOLS = 'third_party/devtools-frontend/src'
DEVTOOLS_DEPS_SHA = '2b1cddb9dc216b67f59dfbd596bcd1a7ac02385134a5885b841ce2b4a0f571ff'
ESBUILD = f'{DEVTOOLS}/third_party/esbuild/esbuild'
ESBUILD_ZIP_SHA = 'f9801c81788b15756909420d7d03d97e55c15c56eb0829f2ecc938a5e8eb4233'
ESBUILD_SHA = 'ebd1cf6592e93cca856c064897a8b043104ed500db268b61311581f4640288ea'


def verify(stream, expected):
    if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
        raise SystemExit(f'SHA-256 mismatch: {stream.name}')
    stream.seek(0)


def records(index, selected):
    with index.open('rb') as stream:
        verify(stream, INDEX_SHA)
        for line in stream:
            name, _, offset, length, digest = json.loads(line)
            path = name.removeprefix(BASE)
            if path in selected:
                yield path, offset, length, digest
                selected.remove(path)
                if not selected:
                    return
    raise SystemExit(f'Not indexed: {sorted(selected)}')


def install(root, path, data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise SystemExit(f'Wrong upstream data: {path}')
    dest = root / path
    if dest.resolve() != dest or dest.is_symlink():
        raise SystemExit(f'Refusing symlink: {path}')
    if dest.exists():
        with dest.open('rb') as existing:
            verify(existing, expected)
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open('xb') as output:
        output.write(data)
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path, help='patched local Chromium source tree')
    parser.add_argument('baseline', type=Path, help='uncompressed official base.tar')
    parser.add_argument('index', type=Path, help='MacSource/omitted.jsonl')
    parser.add_argument('--only', action='append', help='exact listed tar path; repeatable')
    parser.add_argument('--metal-zip', type=Path, help='local angle-metal-shader-libraries CIPD zip')
    parser.add_argument('--esbuild-zip', type=Path,
                        help='infra/3pp/tools/esbuild/mac-arm64 CIPD zip, version:3@0.25.1.chromium.2')
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    with (root / 'DEPS').open('rb') as deps:
        verify(deps, DEPS_SHA)
    with Path(__file__).with_name('chrome-resources.paths').open('rb') as paths:
        verify(paths, PATHS_SHA)
        allowed = set(paths.read().decode().splitlines())
    selected = set(args.only) if args.only else allowed
    if selected - allowed:
        parser.error(f'Not a listed chrome resource: {sorted(selected - allowed)}')

    total = len(selected) + bool(args.metal_zip) + bool(args.esbuild_zip)
    written = 0
    with args.baseline.open('rb') as source:
        for path, offset, length, digest in records(args.index, selected):
            # The pinned index addresses complete tar records, including long names.
            source.seek(offset)
            with tarfile.open(fileobj=source, mode='r:') as archive:
                member = archive.next()
                if (not member or not member.isfile() or member.name != BASE + path
                        or archive.offset != offset + length):
                    raise SystemExit(f'Wrong tar record: {path}')
                written += install(root, path, archive.extractfile(member).read(), digest)
    if args.esbuild_zip:
        with (root / DEVTOOLS / 'DEPS').open('rb') as deps:
            verify(deps, DEVTOOLS_DEPS_SHA)
    for package_path, package_sha, path, digest in (
        (args.metal_zip, METAL_ZIP_SHA, METAL, METAL_SHA),
        (args.esbuild_zip, ESBUILD_ZIP_SHA, ESBUILD, ESBUILD_SHA),
    ):
        if not package_path:
            continue
        with package_path.open('rb') as package:
            verify(package, package_sha)
            with zipfile.ZipFile(package) as archive:
                written += install(root, path, archive.read(Path(path).name), digest)
        if path == ESBUILD and not (root / path).stat().st_mode & 0o100:
            (root / path).chmod(0o755)
    print(f'{written} restored, {total - written} already verified')


if __name__ == '__main__':
    main()
