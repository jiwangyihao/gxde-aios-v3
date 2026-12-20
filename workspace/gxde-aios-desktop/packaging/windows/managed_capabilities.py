"""Static admission of independently packaged Windows x64 Host capabilities."""
import hashlib
import json
from pathlib import Path

from gxtk7 import file_info, read_json

HERE = Path(__file__).resolve().parent
CONSENT = HERE.parents[2] / 'gxde-aios-platform/windows-consent'
GUARD = 'gxde-dsh-windows-consent'
CUA = read_json(HERE / 'windows-cua-release.json')
OTHER_BACKENDS = ('gxde-dsh-computer-use', 'dsh-computer-use-windows', 'dsh-codex-computer-use',
                  '@deepseek-ai/dsh-cua', '@deepseek-ai/dsh-cua-bundle', '@deepseek-ai/dsh-experimental-cua-macos')
BROWSER_ENTRIES = {
    '@deepseek-ai/dsh-browser-use': ('lib/index.js', 'lib/types/brand.js'),
    '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp': ('lib/index.js',),
    '@playwright/mcp': ('cli.js', 'index.js'),
    'playwright': ('index.js', 'index.mjs'),
    'playwright-core': ('index.js', 'index.mjs', 'lib/coreBundle.js', 'lib/utilsBundle.js'),
}
BROWSER_PACKAGES = {*BROWSER_ENTRIES, '@deepseek-ai/dsh-experimental-browser-use-runtime'}
BROWSER_COMMANDS = {'playwright', 'playwright-core', 'playwright-mcp'}
EDITIONS = {
    # (Computer Use, Browser Use)
    'complete': (True, True),
    'slim': (False, False),
    'computer-use-only': (True, False),
    'browser-use-only': (False, True),
}
DRIVER_BINARIES = {
    'cua_driver_sdk.dll': '@trycua/cua-driver-win32-x64-msvc',
    'cua_driver_node_runtime.node': '@trycua/cua-driver-win32-x64-msvc',
    'uniffi-runtime-napi.win32-x64-msvc.node': '@ubjs/node-win32-x64-msvc',
    'local-safety.ps1': GUARD,
}


def add_edition_options(parser, *, default=None):
    group = parser.add_mutually_exclusive_group()
    for name, (computer, browser) in EDITIONS.items():
        group.add_argument('--' + name, dest='edition', action='store_const', const=name,
                           help=f'managed x64 Host: Windows consent/driver={computer}, Chromium={browser}')
    parser.set_defaults(edition=default)


def _tree_digest(files):
    # Same depth-first UTF-8 path order and compact JSON records as browser-runtime.mjs.
    digest = hashlib.sha256()
    for name in sorted(files, key=lambda path: path.split('/')):
        row = json.dumps([name, 'file', files[name]], ensure_ascii=False, separators=(',', ':'))
        digest.update((row + '\n').encode('utf-8'))
    return digest.hexdigest()


def _package(stage, versions, name, expected):
    meta = read_json(stage.require(f'node_modules/{name}/package.json', 'managed capability'))
    if (not isinstance(meta, dict) or meta.get('name') != name or meta.get('version') != expected
            or versions.get(name) != expected):
        raise ValueError(f'expected the pinned {name}@{expected} in the Host and its manifest')


def _computer_use(stage, manifest, packages):
    binding = manifest.get('computerUse')
    if (not isinstance(binding, dict) or set(binding) != {'schemaVersion', 'package', 'provider', 'files'}
            or binding['schemaVersion'] != 2 or binding['package'] != GUARD
            or binding['provider'] != 'cua-driver-native' or not isinstance(binding['files'], dict)):
        raise ValueError('expected the GXDE Windows consent binding (--computer-use)')
    versions = manifest['versions']
    source = read_json(CONSENT / 'package.json')
    _package(stage, versions, GUARD, source['version'])
    for name, version in source['peerDependencies'].items():
        _package(stage, versions, name, version)
        stage.require(f'node_modules/{name}/lib/index.js', 'Windows consent peer')
    stage.require('node_modules/@deepseek-ai/dsh-computer-use/lib/types/brand.js', 'Windows consent registry')
    expected = {'package.json', *source['files']}
    if set(packages[GUARD]) != expected:
        raise ValueError('Windows consent package must contain exactly the same release files as windows-consent')
    for name in expected:
        if packages[GUARD][name] != file_info(CONSENT / name)['sha256']:
            raise ValueError(f'Windows consent file does not match this source: {name}')
    # The Host manifest binds all package files. Independently pin code, metadata, native
    # binaries and notices from the integrity-checked npm archives, not that manifest.
    for name, pin in CUA.items():
        _package(stage, versions, name, pin['version'])
        runtime = {path: digest for path, digest in packages[name].items()
                   if path.lower().endswith(('.js', '.mjs', '.cjs', '.dll', '.node', '.json', '.exe', '.ps1', '.cmd', '.bat'))
                   or path in ('NOTICE', 'LICENSE', 'node-runtime-NOTICE.md')}
        if _tree_digest(runtime) != pin['runtimeSha256']:
            raise ValueError(f'incomplete or modified official Windows runtime: {name}')
    actual = {f'node_modules/{name}/{path}': digest
              for name, members in packages.items() for path, digest in members.items()}
    if binding['files'] != actual:
        raise ValueError('computerUse.files does not match the installed Windows packages')


def _browser_packages(stage, versions, pins):
    # The legacy slim Host still ships the JS chain; only the control-only Host omits it.
    for name, entries in BROWSER_ENTRIES.items():
        _package(stage, versions, name, pins['browserVersions'][name])
        for entry in entries:
            stage.require(f'node_modules/{name}/{entry}', 'managed Browser Use')
        stage.require(f'node_modules/{name}/LICENSE', 'Browser Use notices')
    for name in ('playwright', 'playwright-core'):
        stage.require(f'node_modules/{name}/NOTICE', 'Playwright notices')
    descriptor = read_json(stage.require('node_modules/playwright-core/browsers.json', 'Playwright'))
    browsers = descriptor.get('browsers') if isinstance(descriptor, dict) else None
    chromium = [row for row in browsers if isinstance(row, dict) and row.get('name') == 'chromium'] if isinstance(browsers, list) else []
    if (len(chromium) != 1 or chromium[0].get('revision') != pins['browserRevision']
            or chromium[0].get('browserVersion') != pins['chromiumVersion']):
        raise ValueError('Playwright browsers.json does not describe the pinned Chromium')


def _browser(stage, manifest, pins, files):
    target = pins.get('chromiumTargets', {}).get('win32-x64')
    if not target:
        raise ValueError('missing unbranded Windows Chromium release pin')
    revision = pins['browserRevision']
    root = f'browsers/chromium-{revision}/'
    exe = target['executable']
    if (manifest.get('browserExecutable') != root + exe or manifest.get('browserRevision') != revision
            or manifest.get('browserSource') != target['url']
            or manifest['versions'].get('chromium') != target['chromiumVersion']
            or manifest.get('browserSha256') != target['executableSha256']
            or manifest.get('browserTreeSha256') != target['treeSha256']):
        raise ValueError('expected the pinned Chromium (--browser-cache)')
    if any(not name.startswith(root) for name in files):
        raise ValueError('unexpected browser outside the pinned Chromium directory')
    # First Run in the upstream archive is legitimately zero bytes. _Stage already
    # rejected aliases, links and reparse points throughout the Host.
    digests = {name[len(root):]: file_info(stage.root / name)['sha256'] for name in files}
    if digests.get(exe) != target['executableSha256'] or _tree_digest(digests) != target['treeSha256']:
        raise ValueError('incomplete or modified official Windows Chromium tree')


def _check_package(name, *, computer, control_only, nested=False):
    if name in OTHER_BACKENDS or name == GUARD or name in CUA or name.startswith(('@trycua/', '@ubjs/')):
        if not computer or nested or (name != GUARD and name not in CUA):
            raise ValueError(f'unexpected computer-use package in this Windows edition: {name}')
    if name in BROWSER_PACKAGES and (control_only or nested):
        raise ValueError(f'unexpected Browser Use package: {name}')


def check_capabilities(stage, manifest, pins, *, edition):
    computer, browser = EDITIONS[edition]
    control_only = computer and not browser
    versions = manifest['versions']
    if not computer and 'computerUse' in manifest:
        raise ValueError(f'--{edition} requires a Host without --computer-use')
    if not browser and (manifest.get('browserExecutable', False) is not None
                        or {'browserRevision', 'browserSha256', 'browserTreeSha256', 'browserSource'} & manifest.keys()
                        or 'chromium' in versions or 'browsers' in stage.spellings):
        raise ValueError(f'--{edition} requires a Host without --browser-cache')
    for name in versions:
        _check_package(name.casefold(), computer=computer, control_only=control_only)
    if not control_only:
        _browser_packages(stage, versions, pins)

    # Check nested package roots as well: Node resolves them before a top-level copy.
    for path in stage.directories:
        parent, marker, name = path.casefold().rpartition('node_modules/')
        if marker and name.count('/') == (1 if name.startswith('@') else 0):
            _check_package(name, computer=computer, control_only=control_only, nested=bool(parent))

    packages = {name: {} for name in (*CUA, GUARD)} if computer else {}
    browsers = []
    for path in stage.files:
        key = path.casefold()
        filename = key.rsplit('/', 1)[-1]
        if control_only and '/.bin/' in key and filename.partition('.')[0] in BROWSER_COMMANDS:
            raise ValueError(f'unexpected Browser Use command: {path}')
        if filename in ('gxde-computer-use', 'gxde-computer-use.exe'):
            raise ValueError('Linux computer-use helper is not part of Windows')
        if filename in DRIVER_BINARIES and (not computer or path != f'node_modules/{DRIVER_BINARIES[filename]}/{filename}'):
            raise ValueError(f'unexpected Windows driver or consent file: {path}')
        if key.startswith('browsers/'):
            browsers.append(path)
        elif filename in ('chrome.exe', 'chrome.dll', 'chromium.exe', 'headless_shell.exe', 'msedge.exe'):
            raise ValueError(f'unexpected browser outside the managed cache: {path}')
        if not computer or not path.startswith('node_modules/'):
            continue
        member = path[len('node_modules/'):]
        parts = member.split('/', 2 if member.startswith('@') else 1)
        name = '/'.join(parts[:-1])
        if name not in packages:
            continue
        relative = parts[-1]
        if 'node_modules/' in relative.casefold():
            if relative.casefold().split('node_modules/', 1)[1].startswith(('@deepseek-ai/', '@trycua/', '@ubjs/')):
                raise ValueError(f'private Windows driver or registry copy: {path}')
            continue
        packages[name][relative] = file_info(stage.root / path)['sha256']
    if computer:
        _computer_use(stage, manifest, packages)
    if browser:
        _browser(stage, manifest, pins, browsers)
