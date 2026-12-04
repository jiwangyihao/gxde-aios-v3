# SPDX-License-Identifier: GPL-3.0-or-later
"""Materialize only the runtime source from the two pinned Git objects.

The checkouts may be read-only or dirty. Neither their working tree nor hooks
are used. Git blobs, not a mutable download or submodule checkout, are inputs.
"""
from pathlib import Path
import argparse
import io
import os
import subprocess


GXTK7 = 'c69c9a0e4ac39a3521f990e241ef0cd4adf71623'
BERNESE = 'dd60c1188281a88333e26158e75cb26ce12d376a'


def materialize(repo, revision, paths, dest):
    git = ['git', '--no-replace-objects', '--no-optional-locks', '-C', str(repo)]
    listing = subprocess.check_output([*git, 'ls-tree', '-rz', '--full-tree', revision, '--', *paths])
    entries = []
    for row in listing.split(b'\0'):
        if not row:
            continue
        meta, name = row.split(b'\t', 1)
        mode, kind, oid = meta.split()
        path = Path(os.fsdecode(name))
        if kind != b'blob' or mode not in (b'100644', b'100755') or path.is_absolute() or '..' in path.parts:
            raise ValueError(f'unexpected upstream member: {path}')
        entries.append((oid, dest / path))
    if not entries:
        raise ValueError(f'missing sources for {revision} in {repo}')
    # A single batch keeps extraction fast on Windows and does not apply local
    # filters, autocrlf, archive attributes, or filesystem symlinks from a checkout.
    data = subprocess.check_output([*git, 'cat-file', '--batch'], input=b''.join(oid + b'\n' for oid, _ in entries))
    stream = io.BytesIO(data)
    for oid, target in entries:
        got, kind, size = stream.readline().split()
        if got != oid or kind != b'blob':
            raise ValueError(f'unexpected Git object for {target.name}')
        blob = stream.read(int(size))
        if len(blob) != int(size) or stream.read(1) != b'\n':
            raise ValueError(f'incomplete Git object for {target.name}')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)


# QWindowKit examples, fonts, gallery pictures, and application branding are
# not module inputs. Licence and attribution travel with the installed SDK.
STYLE_FILES = ('CMakeLists.txt', 'COPYING', 'debian/copyright', 'src/style',
               'libs/qwindowkit/CMakeLists.txt', 'libs/qwindowkit/LICENSE',
               'libs/qwindowkit/cmake', 'libs/qwindowkit/src')
BERNESE_FILES = ('CMakeLists.txt', 'LICENSE', 'debian/copyright', 'src', 'cmake', 'docs/man')
