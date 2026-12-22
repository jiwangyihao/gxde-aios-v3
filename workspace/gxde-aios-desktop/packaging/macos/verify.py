#!/usr/bin/env python3
"""Statically audit a GXDE macOS bundle, including after moving it away from its SDK.

Usage: python3 -B verify.py [--complete | --slim | --computer-use-only | --browser-use-only] BUNDLE.app
For a local build, use the separate baseline and its SHA-256 from the trusted packager:
  python3 -B verify.py --complete --local-chromium-baseline FILE --baseline-sha256 HEX BUNDLE.app
Without a profile flag, identify the installed applications and check each one.
Prints one JSON receipt. No Qt, Apple tools, GUI, certificate or network required.
"""
import argparse
import hashlib
import json
import mmap
import os
from pathlib import Path
import plistlib
import re
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
from macho import MACOS_TARGET, audit_links, check_upstream_member, inspect, version_string
from qt_layout import audit_qt, local
from gxtk7_layout import NATIVE, audit_toolkit, audit_toolkit_links, fingerprint, read_json
from managed_apps import BROWSER_LAUNCHER, PROFILES, add_profile_arguments, excluded_packages, inspect_apps
from managed_apps import local_chromium_pins


APP = 'gxde-aios-desktop'
HOST_ROOT = Path('Resources/gxde-aios/host')
PLUGINS = Path(__file__).resolve().parents[3] / 'gxde-aios-plugins'
HOST_SCRIPTS = ('scripts/start-host.mjs', 'scripts/local-profile.mjs', 'scripts/runtime-manifest.mjs',
                'scripts/computer-use-runtime.mjs')
CONTROL_SCRIPTS = (*HOST_SCRIPTS, 'scripts/native-runtime.mjs', 'scripts/windows-runtime.mjs')
REQUIRED_HOST_PACKAGES = ('node', '@deepseek-ai/dsh', '@deepseek-ai/dsh-app-boot', '@deepseek-ai/dsh-base',
                          'dsh-go-bridge', '@gxde-aios/plugin-kit', 'gxde-plugin-workspace',
                          'gxde-plugin-portal', 'gxde-plugin-todo', 'gxde-plugin-balance')


def _runtime_file(root, value, label, *, executable=False):
    if (not isinstance(value, str) or not value or '\\' in value or '\0' in value
            or any(part in ('', '.', '..') for part in value.split('/'))):
        raise ValueError(f'managed host {label}: expected a relative file inside the managed payload')
    path = local(root, root / value)
    mode = path.stat().st_mode
    if not mode & 0o444 or not os.access(path, os.R_OK):
        raise ValueError(f'managed host {label}: unreadable file: {value}')
    if executable and (not mode & 0o111 or not os.access(path, os.X_OK)):
        raise ValueError(f'managed host {label}: non-executable file: {value}')
    return path


def _runtime_links(root, apps, excluded):
    # Package/workspace links are allowed, but must survive moving the entire payload.
    control_only = apps.keys() == {'computerUse'}
    pending = [root]
    while pending:
        directory = pending.pop()
        check_launchers = control_only and os.path.basename(directory) == '.bin'
        with os.scandir(directory) as entries:
            for entry in entries:
                check_upstream_member(entry.name, entry.path, apps)
                if check_launchers and BROWSER_LAUNCHER.fullmatch(entry.name):
                    raise ValueError(f'unexpected browser launcher in control-only Host: {entry.path}')
                if entry.name == 'node_modules' and Path(entry.path) != root / 'node_modules':
                    modules = Path(entry.path)
                    for name in excluded:
                        if os.path.lexists(modules / name):
                            raise ValueError(f'unexpected nested capability package: {modules / name}')
                if entry.is_symlink():
                    path = Path(entry.path)
                    name = path.relative_to(root)
                    target = Path(os.readlink(path))
                    if target.is_absolute():
                        raise ValueError(f'managed host {name}: absolute, non-relocatable symlink')
                    depth = len(name.parent.parts)
                    for part in target.parts:
                        depth += -1 if part == '..' else int(part != '.')
                        if depth < 0:
                            raise ValueError(f'managed host {name}: symlink leaves the managed payload')
                    try:
                        actual = path.resolve(strict=True)
                    except (OSError, RuntimeError) as error:
                        raise ValueError(f'managed host {name}: broken or cyclic symlink') from error
                    if not actual.is_relative_to(root):
                        raise ValueError(f'managed host {name}: symlink leaves the managed payload')
                    if control_only and entry.name == '.bin' and actual.is_dir():
                        for launcher in actual.iterdir():
                            if BROWSER_LAUNCHER.fullmatch(launcher.name):
                                raise ValueError(f'unexpected browser launcher in control-only Host: {path / launcher.name}')
                elif entry.is_dir():
                    pending.append(entry.path)
                elif not entry.is_file():
                    raise ValueError(f'managed host {Path(entry.path).relative_to(root)}: unsupported file type')


def _executable_image(path, label):
    try:
        image = inspect(path)
    except ValueError as error:
        detail = str(error).removeprefix(str(path) + ': ')
        raise ValueError(f'{label}: {detail}') from error
    if image is None or image.kind != 'execute':
        raise ValueError(f'{label}: expected an arm64 macOS MH_EXECUTE image')
    return image


def _reject_json_constant(value):
    raise ValueError(f'invalid JSON constant: {value}')


def inspect_runtime(root, architecture, *, profile=None, local_pins=None):
    """Inspect the existing managed-host schema and native images without starting them."""
    if architecture != 'arm64':
        raise ValueError('this managed-host verifier supports only the arm64 desktop target')
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('managed host runtime root must be a directory')
    manifest = _runtime_file(root, 'gxde-host-runtime.json', 'manifest')
    metadata = json.loads(manifest.read_text(encoding='utf-8'), parse_constant=_reject_json_constant)
    if (not isinstance(metadata, dict) or type(metadata.get('schemaVersion')) not in (int, float)
            or metadata['schemaVersion'] != 1 or metadata.get('platform') != 'darwin'
            or metadata.get('arch') != 'arm64'):
        raise ValueError('managed host manifest must declare schemaVersion 1, platform darwin and arch arm64')
    versions = metadata.get('versions')
    if (not isinstance(versions, dict) or not isinstance(versions.get('node'), str)
            or any(not isinstance(value, str) or not value.strip() for value in versions.values())):
        raise ValueError('managed host manifest must declare nonempty package versions, including node')
    missing = set(REQUIRED_HOST_PACKAGES).difference(versions)
    if missing:
        raise ValueError('managed host manifest is missing required host package versions: ' + ', '.join(sorted(missing)))
    node = _runtime_file(root, metadata.get('node'), 'Node executable', executable=True)
    entry = _runtime_file(root, metadata.get('entry'), 'entry')
    if metadata['entry'] != 'scripts/start-host.mjs':
        raise ValueError('managed host entry must be scripts/start-host.mjs')
    if 'browserExecutable' not in metadata:
        raise ValueError('managed host manifest must declare browserExecutable or null')
    # Bind the full validator import graph even when no browser scripts are shipped.
    control_only = 'computerUse' in metadata and metadata['browserExecutable'] is None
    for name in CONTROL_SCRIPTS if control_only else HOST_SCRIPTS:
        path = entry if name == metadata['entry'] else _runtime_file(root, name, 'Host script')
        if path != root / name or path.read_bytes() != (PLUGINS / name).read_bytes():
            raise ValueError(f'managed host script does not match this source: {name}')
    browser = (None if metadata['browserExecutable'] is None else
               _runtime_file(root, metadata['browserExecutable'], 'browser executable', executable=True))
    _executable_image(node, 'managed host Node executable')
    if browser is not None:
        _executable_image(browser, 'managed host browser executable')
    for name, version in versions.items():
        # The producer records its Bun tool and optional Chromium image, not npm packages, here.
        if name in ('bun', 'chromium'):
            continue
        if not re.fullmatch(r'(?:@[^/@]+/)?[^/@]+', name):
            raise ValueError(f'managed host versions: invalid package name: {name!r}')
        package = _runtime_file(root, f'node_modules/{name}/package.json', f'package {name}')
        installed = json.loads(package.read_text(encoding='utf-8'), parse_constant=_reject_json_constant)
        if not isinstance(installed, dict) or installed.get('name') != name or installed.get('version') != version:
            raise ValueError(f'managed host package {name}: installed manifest does not match declared name and version {version!r}')
    apps = inspect_apps(root, metadata, profile, local_pins=local_pins)
    _runtime_links(root, apps, excluded_packages(metadata))
    return {'root': root, 'manifest': manifest, 'metadata': metadata, 'node': node, 'entry': entry,
            'browser': browser, 'apps': apps}


def audit_host(contents, *, profile=None, local_pins=None):
    contents = Path(contents).resolve(strict=True)
    runtime = inspect_runtime(local(contents, contents / HOST_ROOT, directory=True), 'arm64',
                              profile=profile, local_pins=local_pins)
    short = lambda path: path.relative_to(contents).as_posix()
    metadata = runtime['metadata']
    return ({'root': short(runtime['root']), 'manifest': short(runtime['manifest']),
             'schemaVersion': metadata['schemaVersion'], 'platform': metadata['platform'], 'arch': metadata['arch'],
             'node': short(runtime['node']), 'entry': short(runtime['entry']),
             'browserExecutable': short(runtime['browser']) if runtime['browser'] is not None else None,
             'profile': PROFILES[frozenset(runtime['apps'])],
             'applications': {role: short(path) for role, path in runtime['apps'].items()},
             'browserRevision': metadata.get('browserRevision'), 'browserTreeSha256': metadata.get('browserTreeSha256'),
             'computerUseProvider': metadata.get('computerUse', {}).get('provider'),
             'versions': metadata['versions'], 'check': 'static manifest, installed package versions and Mach-O headers',
             'engineStarted': False}, runtime)


def check_chromium_credits(browser, credits):
    pak = browser / 'Contents/Frameworks/Chromium Framework.framework/Versions/Current/Resources/resources.pak'
    # Mac_Arm 1681088: GRIT v5 stores IDR_ABOUT_UI_CREDITS_HTML as a unique
    # Brotli entry. Use the build host's Node, never the executable in the ZIP.
    expected = credits.read_bytes()
    if (not expected.startswith(b'<!-- Generated by licenses.py; do not edit. -->')
            or b'<span class="title">@vscode/web-custom-data</span>' not in expected):
        raise ValueError('expected generated Chromium credits including @vscode/web-custom-data')
    with pak.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if len(data) < 12 or data[:4] != b'\x05\0\0\0':
            raise ValueError('expected Chromium GRIT v5 resources')
        count = struct.unpack_from('<H', data, 8)[0]
        if len(data) < 12 + (count + 1) * 6:
            raise ValueError('truncated Chromium resource index')
        for pos in range(12, 12 + count * 6, 6):
            resource, start, end = struct.unpack_from('<HI2xI', data, pos)
            if resource != 38941:
                continue
            if (not start + 8 < end <= len(data) or data[start:start + 2] != b'\x1e\x9b'
                    or int.from_bytes(data[start + 2:start + 8], 'little') != len(expected)):
                raise ValueError('unexpected embedded Chromium credits encoding or size')
            decode = ("const input = require('node:fs').readFileSync(0);"
                      "process.stdout.write(require('node:zlib').brotliDecompressSync(input,"
                      "{maxOutputLength: Number(process.argv[1])}))")
            result = subprocess.run(['node', '-e', decode, str(len(expected))], input=data[start + 8:end],
                                    stdout=subprocess.PIPE)
            if result.returncode or result.stdout != expected:
                raise ValueError('embedded Chromium credits differ from chromium/credits.html')
            return
    raise ValueError('missing IDR_ABOUT_UI_CREDITS_HTML')


def verify(bundle, *, profile=None, local_pins=None):
    bundle = Path(bundle).resolve(strict=True)
    contents = bundle / 'Contents'
    if not bundle.is_dir() or bundle.suffix != '.app' or contents.is_symlink() or not contents.is_dir():
        raise ValueError('expected a macOS .app with a local Contents directory')
    info = contents / 'Info.plist'
    if info.is_symlink() or not info.is_file():
        raise ValueError('missing or non-local Contents/Info.plist')
    with info.open('rb') as stream:
        metadata = plistlib.load(stream)
    if not isinstance(metadata, dict) or metadata.get('CFBundlePackageType') != 'APPL' or metadata.get('CFBundleExecutable') != APP:
        raise ValueError('Info.plist must identify the GXDE APPL executable: ' + APP)
    target = version_string(MACOS_TARGET)
    overrides = metadata.get('LSMinimumSystemVersionByArchitecture', {})
    if (metadata.get('LSMinimumSystemVersion') != target or not isinstance(overrides, dict)
            or overrides.get('arm64', target) != target):
        raise ValueError(f'Info.plist must declare LSMinimumSystemVersion {target} for arm64')
    icon_name = metadata.get('CFBundleIconFile')
    if (not isinstance(icon_name, str) or not icon_name.strip()
            or '/' in icon_name or '\\' in icon_name or icon_name in ('.', '..')):
        raise ValueError('Info.plist must declare a valid local CFBundleIconFile')
    icon_file = icon_name if icon_name.endswith('.icns') else icon_name + '.icns'
    icon_path = local(contents, contents / 'Resources' / icon_file)
    with icon_path.open('rb') as stream:
        if stream.read(4) != b'icns':
            raise ValueError('bundle icon is not a valid Apple .icns file: ' + icon_file)
    executable = contents / 'MacOS' / APP
    if executable.is_symlink() or executable.parent.is_symlink() or not executable.is_file() or not executable.stat().st_mode & 0o111:
        raise ValueError('missing or non-executable Contents/MacOS/' + APP)
    _executable_image(executable, 'Contents/MacOS/' + APP)
    inputs = read_json(local(contents, contents / 'Resources/gxde-aios/qml-inputs.json'))
    if (not isinstance(inputs, dict) or 'Main.qml' not in inputs
            or any(not isinstance(name, str) or not name or name.startswith('/')
                   or any(ch in name for ch in ('\\', ':', '$', '\0'))
                   or any(part in ('', '.', '..') for part in name.split('/'))
                   or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)
                   for name, digest in inputs.items())):
        raise ValueError('QML input inventory is missing or invalid')
    toolkit, toolkit_paths = audit_toolkit(contents)
    layout, roots = audit_qt(contents)
    host, runtime = audit_host(contents, profile=profile, local_pins=local_pins)
    if local_pins is not None:
        check_chromium_credits(runtime['apps']['chromium'], contents / 'Resources/licenses/third-party/chromium/credits.html')
    if toolkit_paths['plugin'] not in roots:
        raise ValueError('QML import resolver did not select the declared genuine GXTK7 plugin')
    roots = list(dict.fromkeys([*roots, *(toolkit_paths[role] for role in sorted(NATIVE))]))
    links = audit_links(contents, executable, roots, runtime=(runtime['root'], runtime['node']),
                        upstream=runtime['apps'])
    audit_toolkit_links(toolkit, links)
    return {'status': 'passed', 'check': 'static macOS arm64 bundle closure', 'executable': 'Contents/MacOS/' + APP,
            'icon': 'Resources/' + icon_file, 'qt': layout, 'gxtk7': toolkit,
            'qmlInputsSha256': fingerprint(inputs), 'machO': links, 'managedHost': host, 'appLaunched': False,
            'codeSignatureChecked': False, 'notarizationChecked': False}


def load_baseline(path, expected, bundle):
    if path.is_symlink() or not path.is_file() or path.resolve().is_relative_to(bundle.resolve()):
        raise ValueError('local Chromium baseline must be a regular file outside the bundle')
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('local Chromium baseline SHA-256 mismatch')
    target = json.loads(data)
    if not isinstance(target, dict):
        raise ValueError('invalid local Chromium baseline')
    pins = local_chromium_pins(target.get('executableSha256'), target.get('treeSha256'))
    if target != pins['chromiumTargets']['darwin-arm64']:
        raise ValueError('local Chromium baseline does not match the release target')
    return pins


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    add_profile_arguments(parser)
    parser.add_argument('--local-chromium-baseline', type=Path, help='trusted external local build target (complete only)')
    parser.add_argument('--baseline-sha256', help='independently retained SHA-256 from deploy_complete.py')
    args = parser.parse_args()
    try:
        pins = None
        if args.local_chromium_baseline is not None or args.baseline_sha256 is not None:
            if args.profile != 'complete' or not args.local_chromium_baseline or not args.baseline_sha256:
                parser.error('local builds require --complete, --local-chromium-baseline and --baseline-sha256')
            pins = load_baseline(args.local_chromium_baseline, args.baseline_sha256, args.bundle)
        result = verify(args.bundle, profile=args.profile, local_pins=pins)
    except (OSError, ValueError, RuntimeError, plistlib.InvalidFileException) as error:
        print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
