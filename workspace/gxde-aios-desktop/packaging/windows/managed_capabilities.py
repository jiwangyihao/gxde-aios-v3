"""Static checks for the two editions of the managed Windows x64 Host."""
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
    if (not isinstance(binding, dict) or binding.get('schemaVersion') != 2
            or binding.get('package') != GUARD or binding.get('provider') != 'cua-driver-native'
            or not isinstance(binding.get('files'), dict)):
        raise ValueError('complete Windows release requires the GXDE Windows consent binding (--computer-use)')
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
                   if path.endswith(('.js', '.mjs', '.cjs', '.dll', '.node', '.json'))
                   or path in ('NOTICE', 'LICENSE', 'node-runtime-NOTICE.md')}
        if _tree_digest(runtime) != pin['runtimeSha256']:
            raise ValueError(f'incomplete or modified official Windows runtime: {name}')
    actual = {f'node_modules/{name}/{path}': digest
              for name, members in packages.items() for path, digest in members.items()}
    if binding['files'] != actual:
        raise ValueError('computerUse.files does not match the installed Windows packages')


def _browser(stage, manifest, pins, files):
    versions = manifest['versions']
    target = pins['targets']['win32-x64']
    revision, version = pins['browserRevision'], pins['chromiumVersion']
    root = f'browsers/chromium-{revision}/'
    exe = f"chrome-{target['target']}/chrome.exe"
    if (manifest.get('browserExecutable') != root + exe or manifest.get('browserRevision') != revision
            or versions.get('chromium') != version or manifest.get('browserSha256') != target['executableSha256']
            or manifest.get('browserTreeSha256') != target['treeSha256']):
        raise ValueError('complete Windows release requires the pinned Chromium (--browser-cache)')
    for name, entries in BROWSER_ENTRIES.items():
        _package(stage, versions, name, pins['browserVersions'][name])
        for entry in entries:
            stage.require(f'node_modules/{name}/{entry}', 'managed Browser Use')
    descriptor = read_json(stage.require('node_modules/playwright-core/browsers.json', 'Playwright'))
    browsers = descriptor.get('browsers') if isinstance(descriptor, dict) else None
    chromium = [row for row in browsers if isinstance(row, dict) and row.get('name') == 'chromium'] if isinstance(browsers, list) else []
    if len(chromium) != 1 or chromium[0].get('revision') != revision or chromium[0].get('browserVersion') != version:
        raise ValueError('Playwright browsers.json does not describe the pinned Chromium')
    if any(not name.startswith(root) for name in files):
        raise ValueError('unexpected browser outside the pinned Chromium directory')
    # First Run in the upstream archive is legitimately zero bytes. _Stage already
    # rejected aliases, links and reparse points throughout the Host.
    digests = {name[len(root):]: file_info(stage.root / name)['sha256'] for name in files}
    if digests.get(exe) != target['executableSha256'] or _tree_digest(digests) != target['treeSha256']:
        raise ValueError('incomplete or modified official Windows Chromium tree')


def check_capabilities(stage, manifest, pins, *, slim):
    versions = manifest['versions']
    packages = {name: {} for name in (*CUA, GUARD)}
    browsers = []
    for name in (*OTHER_BACKENDS, *(packages if slim else ())):
        if name in versions or ('node_modules/' + name).casefold() in stage.spellings:
            raise ValueError(f'unexpected computer-use package in this Windows edition: {name}')
    if 'bin/gxde-computer-use' in stage.spellings:
        raise ValueError('Linux computer-use helper is not part of Windows')
    if slim:
        if ('computerUse' in manifest or manifest.get('browserExecutable', False) is not None
                or {'browserRevision', 'browserSha256', 'browserTreeSha256'} & manifest.keys()
                or 'chromium' in versions or 'browsers' in stage.spellings):
            raise ValueError('--slim requires a Host prepared without --computer-use and --browser-cache')
        return
    for path in stage.files:
        if path.casefold().startswith('browsers/'):
            browsers.append(path)
        if not path.startswith('node_modules/'):
            continue
        member = path[len('node_modules/'):]
        parts = member.split('/', 2 if member.startswith('@') else 1)
        name = '/'.join(parts[:-1])
        if name not in packages:
            continue
        relative = parts[-1]
        if 'node_modules/' in relative:
            if relative.split('node_modules/', 1)[1].startswith(('@deepseek-ai/', '@trycua/', '@ubjs/')):
                raise ValueError(f'private Windows driver or registry copy: {path}')
            continue
        packages[name][relative] = file_info(stage.root / path)['sha256']
    _computer_use(stage, manifest, packages)
    _browser(stage, manifest, pins, browsers)
