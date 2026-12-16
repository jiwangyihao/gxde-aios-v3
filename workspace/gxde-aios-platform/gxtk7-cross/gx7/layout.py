# SPDX-License-Identifier: GPL-3.0-or-later
"""Install-time inventory of the actual GXTK7 SDK. All paths are prefix-relative."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath

URI = 'QtQuick.Controls.Gxde'
MODULE = 'qml/QtQuick/Controls/Gxde'
RCC = ':/qt-project.org/imports/QtQuick/Controls/Gxde/'
NOTICES = {'gxtk7-license': 'GXTK7-COPYING', 'gxtk7-copyright': 'GXTK7-copyright',
           'bernese-license': 'Bernese-LICENSE', 'bernese-copyright': 'Bernese-copyright',
           'qwindowkit-license': 'QWindowKit-LICENSE'}


def info(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return {'bytes': path.stat().st_size, 'sha256': h.hexdigest()}


def generate(prefix, target, architectures, qt, members, source_root, resource_list):
    prefix = prefix.resolve(strict=True)
    files, links = [], []
    for role, relative in members.items():
        pure = PurePosixPath(relative)
        if pure.is_absolute() or '..' in pure.parts or not pure.parts:
            raise ValueError(f'{role}: invalid relative path {relative}')
        path = prefix / pure
        real = path.resolve(strict=True)
        if not real.is_relative_to(prefix) or not real.is_file():
            raise ValueError(f'{role}: not a regular installed member: {relative}')
        files.append({'role': role, 'path': real.relative_to(prefix).as_posix(), **info(real)})
        if role in ('backing', 'bernese', 'plugin'):
            for alias in sorted(path.parent.iterdir()):
                if alias.is_symlink() and alias.resolve() == real:
                    links.append({'role': role, 'path': alias.relative_to(prefix).as_posix(),
                                  'target': os.readlink(alias)})
    # CMake can spell the macOS build directory /tmp while resolve() returns /private/tmp.
    src = source_root.resolve(strict=True) / 'src/style/qml/gxde'
    embedded = []
    for name in sorted(resource_list.read_text(encoding='utf-8').splitlines()):
        p = (src / name).resolve(strict=True)
        if not p.is_relative_to(src) or p.suffix not in ('.qml', '.svg', '.png'):
            raise ValueError(f'unexpected RCC input: {name}')
        embedded.append({'source': 'src/style/qml/gxde/' + name, 'url': RCC + name, **info(p)})
    arch_map = {'AMD64':'x86_64', 'amd64':'x86_64', 'x64':'x86_64', 'aarch64':'arm64', 'ARM64':'arm64'}
    arches = sorted({arch_map.get(a, a) for a in architectures.split(';') if a})
    if not arches or not embedded or set(members) != {'plugin','backing','bernese','qmldir','typeinfo', *NOTICES}:
        raise ValueError('incomplete installed module or architecture')
    return {'schema': 'gxde.gxtk7-cross.layout.v1', 'platform': target, 'architectures': arches,
            'qtVersion': qt, 'module': {'uri': URI, 'version': '1.0', 'directory': MODULE, 'resourcePrefix': RCC},
            'sources': json.loads(Path(__file__).with_name('sources.json').read_text(encoding='utf-8')),
            'files': files, 'links': links, 'embedded': embedded}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('prefix','source-root','resource-list'):
        p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--platform', choices=('windows','macos','linux'), required=True)
    p.add_argument('--architectures', required=True)
    p.add_argument('--qt-version', required=True)
    for role in ('plugin','backing','bernese','qmldir','typeinfo'):
        p.add_argument('--'+role, required=True)
    args = p.parse_args()
    members = {key: getattr(args, key) for key in ('plugin','backing','bernese','qmldir','typeinfo')}
    members.update({k: 'share/doc/gxde-gxtk7-cross/'+v for k,v in NOTICES.items()})
    doc = generate(args.prefix, args.platform, args.architectures, args.qt_version, members, args.source_root, args.resource_list)
    out = args.prefix/'share/gxde-gxtk7-cross/layout.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
