#!/usr/bin/env python3
"""Produce the native Windows x64 portable desktop from one managed Release build."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

sys.dont_write_bytecode = True
from deploy import ENTRY, stage_release
from gxtk7 import file_info, local_file, read_json
from managed_capabilities import BROWSER_PACKAGES, add_edition_options, check_capabilities
from pe import read_imports
from qt_layout import _Stage
from verify import verify

HERE = Path(__file__).resolve().parent
PLUGINS = HERE.parents[2] / 'gxde-aios-plugins'
INTENTS = ('chat', 'portal', 'todo')
NOTICES = ('GCC.txt', 'MinGW.txt', 'LGPL-3.txt', 'QtBase.txt', 'QtDeclarative.txt', 'QtSvg.txt')
CONTROL_NOTICES = ('Cua-MIT.txt', 'UniFFI-LICENSE.txt', 'MPL-2.0.txt', 'SOURCES.txt')
BROWSER_SCRIPTS = ('browser-runtime.mjs', 'browser-cache.mjs', 'browser-pins.json')
HOST_SCRIPTS = ('start-host.mjs', 'start-portal.mjs', 'local-profile.mjs', 'runtime-manifest.mjs',
                'windows-runtime.mjs', 'native-runtime.mjs', 'computer-use-runtime.mjs', 'restricted-control.mjs',
                *BROWSER_SCRIPTS)
STARTUP_BINARIES = ('node-pty/prebuilds/win32-x64/conpty.node', 'node-pty/prebuilds/win32-x64/conpty_console_list.node',
                    'node-pty/prebuilds/win32-x64/conpty/conpty.dll', 'node-pty/prebuilds/win32-x64/conpty/OpenConsole.exe',
                    '@img/sharp-win32-x64/lib/sharp-win32-x64-0.35.5.node', '@img/sharp-win32-x64/lib/libvips-42.dll',
                    '@img/sharp-win32-x64/lib/libvips-cpp-8.18.7.dll', '@koromix/koffi-win32-x64/win32_x64/koffi.node',
                    '@vscode/ripgrep-win32-x64/bin/rg.exe')


def launcher(intent):
    return f'@start "" "%~dp0bin\\{ENTRY}" --{intent}\r\n'.encode('ascii')


def selected(name):
    # node-pty includes development copies of ConPTY and prebuilds for five other targets.
    pty = 'node_modules/node-pty/'
    if name.startswith(pty + 'prebuilds/'):
        return name.startswith(pty + 'prebuilds/win32-x64/') and not name.endswith('.pdb')
    return not (name.startswith(pty + 'third_party/conpty/') and name.endswith(('.dll', '.exe', '.lib')))


def host_files(root, *, installed=False, edition='complete'):
    """Check the Windows file inventory, independent of the native Node release gate."""
    control_only = edition == 'computer-use-only'
    inventory = _Stage(root)
    manifest = read_json(inventory.require('gxde-host-runtime.json', 'managed desktop'))
    pin = read_json(PLUGINS / 'scripts/windows-node-release.json')
    if (not isinstance(manifest, dict) or not isinstance(manifest.get('versions'), dict)
            or manifest.get('schemaVersion') != 1 or manifest.get('platform') != 'win32'
            or manifest.get('arch') != 'x64' or manifest.get('entry') != 'scripts/start-host.mjs'
            or manifest.get('node') != 'node_modules/node/bin/node.exe'):
        raise ValueError('expected the native win32/x64 managed Host')
    for name, field in ((manifest['node'], 'executableSha256'), ('node_modules/node/LICENSE', 'licenseSha256')):
        if file_info(inventory.require(name, 'official Node'))['sha256'] != pin[field]:
            raise ValueError(f'{name}: not the pinned official Node release')
    for name in HOST_SCRIPTS:
        path = 'scripts/' + name
        if control_only and name in BROWSER_SCRIPTS:
            if path in inventory.spellings:
                raise ValueError(f'unexpected Browser Use script or pin: {inventory.spellings[path]}')
            continue
        if inventory.require(path, 'Host').read_bytes() != local_file(PLUGINS, path).read_bytes():
            raise ValueError(f'Host script does not match this source: {name}')
    versions = manifest['versions']
    for name, version in read_json(PLUGINS / 'package.json')['dependencies'].items():
        # These dependencies must be absent, not optional, in the pruned control Host.
        if control_only and name in BROWSER_PACKAGES:
            continue
        meta = read_json(inventory.require(f'node_modules/{name}/package.json', 'Host dependency'))
        if (not isinstance(meta, dict) or meta.get('name') != name or not meta.get('version') or versions.get(name) != meta['version']
                or (version[0].isdigit() and version != meta['version'])):
            raise ValueError(f'Host dependency mismatch: {name}')
    for name in ('@deepseek-ai/dsh', '@deepseek-ai/dsh-computer-use'):
        inventory.require(f'node_modules/{name}/LICENSE', 'DSH notices')
    inventory.require(f"notices/dsh-tui-{versions.get('@deepseek-harness-tui/dsh-tui')}.THIRD_PARTY_LICENSES", 'TUI notices')
    for name in STARTUP_BINARIES:
        inventory.require('node_modules/' + name, 'Windows Host startup')
    pins = None if control_only else read_json(PLUGINS / 'scripts/browser-pins.json')
    check_capabilities(inventory, manifest, pins, edition=edition)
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
    for name in inventory.files:
        if name.lower().endswith(('.exe', '.dll', '.node', '.cmd', '.bat', '.ps1')):
            raise ValueError(f'unexpected executable in notices: {name}')
    for name in NOTICES:
        inventory.require(name, 'Qt and compiler notices')
    for name in ('qt/qtwebsockets', 'msys2/qrencode', 'msys2/icu'):
        if not any(p.startswith(name + '/') and size for p, size in inventory.files.items()):
            raise ValueError(f'missing notices: {name}')
    return inventory.files


def _require_control_only(host, build_node):
    # Resolve the release gate from the checkout, never from the candidate Host.
    if not build_node:
        raise ValueError('control-only admission requires the official Windows x64 build Node')
    node = Path(build_node).resolve(strict=True)
    host = host.resolve(strict=True)
    pin = read_json(PLUGINS / 'scripts/windows-node-release.json')
    if node.is_relative_to(host) or file_info(node)['sha256'] != pin['executableSha256']:
        raise ValueError('expected the pinned Windows x64 build Node outside the candidate Host')
    gate = local_file(PLUGINS, 'scripts/runtime-manifest.mjs').resolve(strict=True)
    if gate.is_relative_to(host):
        raise ValueError('expected the trusted Host validator outside the candidate Host')
    script = ('const { installedRuntime, requireControlOnlyPayload } = await import(process.argv[1]);'
              'requireControlOnlyPayload(installedRuntime(process.argv[2]));')
    result = subprocess.run([node, '--no-addons', '--input-type=module', '--eval', script, gate.as_uri(), host],
                            cwd=PLUGINS, env={k: os.environ[k] for k in ('SystemRoot', 'WINDIR') if k in os.environ})
    if result.returncode:
        raise ValueError('trusted Host validation rejected the control-only payload')


def _control_notices():
    for name in CONTROL_NOTICES:
        relative = 'computer-use/' + name
        yield relative, local_file(HERE, relative)


def verify_release(root, *, edition='complete'):
    allowed = {'bin', 'host', 'licenses', *(intent + '.cmd' for intent in INTENTS)}
    for path in root.iterdir():
        if path.name not in allowed:
            raise ValueError(f'unexpected Windows release member: {path.name}')
    result = verify(root / 'bin', 'x64')
    for intent in INTENTS:
        if local_file(root, intent + '.cmd').read_bytes() != launcher(intent):
            raise ValueError(f'invalid {intent} entry')
    count = sum(1 for _ in host_files(root / 'host', installed=True, edition=edition))
    if edition == 'computer-use-only':
        for name, source in _control_notices():
            if local_file(root / 'licenses', name).read_bytes() != source.read_bytes():
                raise ValueError(f'Windows control notice does not match this source: {name}')
        _require_control_only(root / 'host', shutil.which('node.exe'))
    return {'status': result['status'], 'platform': result['platform'], 'appLaunched': False,
            'edition': edition,
            'hostFiles': count, 'notices': len(notices(root / 'licenses')), 'desktopFiles': len(result['provenance']['files'])}


def _write_archive(archive, desktop, host, notice_root, *, edition, build_node=None):
    members = sorted(host_files(host, edition=edition))
    if edition == 'computer-use-only':
        _require_control_only(host, build_node)
    _write_zip(archive, desktop, host, notice_root, members, edition=edition)


def _write_zip(archive, desktop, host, notice_root, members, *, edition):
    external = sorted(notices(notice_root))
    if edition == 'computer-use-only' and any(name.partition('/')[0].casefold() == 'computer-use' for name in external):
        raise ValueError('computer-use notices are supplied by the Windows packager')
    # Reproducible upstream notices can be dated at the Unix epoch, before DOS time.
    with ZipFile(archive, 'x', ZIP_DEFLATED, compresslevel=6, strict_timestamps=False) as z:
        for intent in INTENTS:
            z.writestr(intent + '.cmd', launcher(intent))
        for prefix, root, names in (('bin', desktop, sorted(_Stage(desktop).files)),
                                    ('host', host, members), ('licenses', notice_root, external)):
            for name in names:
                z.write(root / name, prefix + '/' + name)
        for path in sorted((HERE.parents[1] / 'cmake/gxtk7/licenses').glob('*.txt')):
            z.write(path, 'licenses/gxtk7/' + path.name)
        if edition == 'computer-use-only':
            for name, source in _control_notices():
                z.write(source, 'licenses/' + name)


def package(args):
    if os.name != 'nt':
        raise ValueError('run on the native Windows x64 build machine')
    build = args.build.resolve(strict=True)
    cache = local_file(build, 'CMakeCache.txt').read_text(encoding='utf-8')
    values = dict(re.findall(r'^([\w-]+):[A-Z_]+=(.*)$', cache, re.M))
    if (not values.get('GXDE_DSH_RUNTIME_DIR') or values.get('CMAKE_CROSSCOMPILING') == 'TRUE'
            or values.get('CMAKE_INSTALL_BINDIR') != 'bin'):
        raise ValueError('configure a native managed desktop with GXDE_DSH_RUNTIME_DIR and bin/')
    host = Path(values['GXDE_DSH_RUNTIME_DIR'])
    if not host.is_absolute():
        raise ValueError('GXDE_DSH_RUNTIME_DIR must be an absolute managed Host directory')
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
        _write_archive(archive, desktop, host, args.notices, edition=args.edition,
                       build_node=values.get('GXDE_BUILD_NODE'))
        archive.rename(output)
    return {'archive': output.name, 'edition': args.edition, **file_info(output)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ('build', 'qt', 'gxtk7-prefix', 'notices', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--runtime-dir', type=Path, action='append', default=[])
    add_edition_options(parser, default='complete')
    args = parser.parse_args()
    try:
        print(json.dumps(package(args)))
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        parser.exit(1, f'Windows desktop: {e}\n')


if __name__ == '__main__':
    main()
