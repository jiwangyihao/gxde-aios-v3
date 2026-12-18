#!/usr/bin/env python3
"""Produce the native Windows x64 portable desktop from one managed Release build."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

sys.dont_write_bytecode = True
from deploy import ENTRY, stage_release
from gxtk7 import file_info, local_file, read_json
from pe import read_imports
from qt_layout import _Stage
from verify import verify

HERE = Path(__file__).resolve().parent
PLUGINS = HERE.parents[2] / 'gxde-aios-plugins'
INTENTS = ('chat', 'portal', 'todo')
NOTICES = ('GCC.txt', 'MinGW.txt', 'LGPL-3.txt', 'QtBase.txt', 'QtDeclarative.txt', 'QtSvg.txt')


def launcher(intent):
    return f'@start "" "%~dp0bin\\{ENTRY}" --{intent}\r\n'.encode('ascii')


def selected(name):
    # node-pty includes development copies of ConPTY and prebuilds for five other targets.
    pty = 'node_modules/node-pty/'
    if name.startswith(pty + 'prebuilds/'):
        return name.startswith(pty + 'prebuilds/win32-x64/') and not name.endswith('.pdb')
    return not (name.startswith(pty + 'third_party/conpty/') and name.endswith(('.dll', '.exe', '.lib')))


def host_files(root, *, installed=False):
    inventory = _Stage(root)
    manifest = read_json(inventory.require('gxde-host-runtime.json', 'managed desktop'))
    pin = read_json(PLUGINS / 'scripts/windows-node-release.json')
    if (manifest.get('schemaVersion') != 1 or manifest.get('platform') != 'win32'
            or manifest.get('arch') != 'x64' or manifest.get('entry') != 'scripts/start-host.mjs'
            or manifest.get('node') != 'node_modules/node/bin/node.exe'):
        raise ValueError('expected the native win32/x64 managed Host')
    for name, field in ((manifest['node'], 'executableSha256'), ('node_modules/node/LICENSE', 'licenseSha256')):
        if file_info(inventory.require(name, 'official Node'))['sha256'] != pin[field]:
            raise ValueError(f'{name}: not the pinned official Node release')
    for name in ('start-host.mjs', 'start-portal.mjs', 'local-profile.mjs', 'runtime-manifest.mjs', 'windows-runtime.mjs'):
        if inventory.require('scripts/' + name, 'Host').read_bytes() != (PLUGINS / 'scripts' / name).read_bytes():
            raise ValueError(f'Host script does not match this source: {name}')
    versions = manifest.get('versions', {})
    for name, version in read_json(PLUGINS / 'package.json')['dependencies'].items():
        meta = read_json(inventory.require(f'node_modules/{name}/package.json', 'Host dependency'))
        if (meta.get('name') != name or not meta.get('version') or versions.get(name) != meta['version']
                or (version[0].isdigit() and version != meta['version'])):
            raise ValueError(f'Host dependency mismatch: {name}')
    for name in ('@deepseek-ai/dsh', '@deepseek-ai/dsh-computer-use'):
        inventory.require(f'node_modules/{name}/LICENSE', 'DSH notices')
    inventory.require(f"notices/dsh-tui-{versions.get('@deepseek-harness-tui/dsh-tui')}.THIRD_PARTY_LICENSES", 'TUI notices')
    for name in inventory.files:
        if not selected(name):
            if installed:
                raise ValueError(f'unexpected non-release PTY file: {name}')
            continue
        if name.lower().endswith(('.node', '.exe', '.dll')):
            read_imports(root / name, 'x64')
        yield name


def notices(root):
    inventory = _Stage(root)
    for name in NOTICES:
        inventory.require(name, 'Qt and compiler notices')
    for name in ('qt/qtwebsockets', 'msys2/qrencode', 'msys2/icu'):
        if not any(p.startswith(name + '/') and size for p, size in inventory.files.items()):
            raise ValueError(f'missing notices: {name}')
    return inventory.files


def verify_release(root):
    result = verify(root / 'bin', 'x64')
    for intent in INTENTS:
        if local_file(root, intent + '.cmd').read_bytes() != launcher(intent):
            raise ValueError(f'invalid {intent} entry')
    count = sum(1 for _ in host_files(root / 'host', installed=True))
    return {'status': result['status'], 'platform': result['platform'], 'appLaunched': False,
            'hostFiles': count, 'notices': len(notices(root / 'licenses')), 'desktopFiles': len(result['provenance']['files'])}


def package(args):
    if os.name != 'nt':
        raise ValueError('run on the native Windows x64 build machine')
    build = args.build.resolve(strict=True)
    cache = local_file(build, 'CMakeCache.txt').read_text(encoding='utf-8')
    values = dict(re.findall(r'^([\w-]+):[A-Z_]+=(.*)$', cache, re.M))
    if (not values.get('GXDE_DSH_RUNTIME_DIR') or values.get('CMAKE_CROSSCOMPILING') == 'TRUE'
            or values.get('CMAKE_INSTALL_BINDIR') != 'bin'):
        raise ValueError('configure a native managed desktop with GXDE_DSH_RUNTIME_DIR and bin/')
    host = Path(values['GXDE_DSH_RUNTIME_DIR']).resolve(strict=True)
    output = args.out.absolute()
    if output.exists() or output.suffix.lower() != '.zip':
        raise ValueError('select a new .zip output')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        desktop = Path(scratch) / 'bin'
        subprocess.run(['cmake', '--build', build, '--config', 'Release', '--target', 'gxde-aios-desktop'], check=True)
        exe = build / ('Release' if values.get('CMAKE_CONFIGURATION_TYPES') else '') / ENTRY
        stage_release(build, args.qt, desktop, args.runtime_dir, None, args.gxtk7_prefix,
                      'x64', HERE.parents[1], executable=exe)
        archive = Path(scratch) / output.name
        # Reproducible upstream notices can be dated at the Unix epoch, before DOS time.
        with ZipFile(archive, 'x', ZIP_DEFLATED, compresslevel=6, strict_timestamps=False) as z:
            for intent in INTENTS:
                z.writestr(intent + '.cmd', launcher(intent))
            for prefix, root, names in (('bin', desktop, _Stage(desktop).files),
                                        ('host', host, host_files(host)),
                                        ('licenses', args.notices, notices(args.notices))):
                for name in sorted(names):
                    z.write(root / name, prefix + '/' + name)
            for path in sorted((HERE.parents[1] / 'cmake/gxtk7/licenses').glob('*.txt')):
                z.write(path, 'licenses/gxtk7/' + path.name)
        archive.rename(output)
    return {'archive': output.name, **file_info(output)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'qt', 'gxtk7-prefix', 'notices', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--runtime-dir', type=Path, action='append', default=[])
    args = parser.parse_args()
    try:
        print(json.dumps(package(args)))
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        parser.exit(1, f'Windows desktop: {e}\n')


if __name__ == '__main__':
    main()
