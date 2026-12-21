"""Static admission for the two upstream applications in the Darwin Host."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re

from gxtk7_layout import fingerprint, read_json, sha
from macho import MACOS_TARGET, inspect, version_string
from qt_layout import local


PINS = Path(__file__).resolve().parents[3] / 'gxde-aios-plugins/scripts/browser-pins.json'
CHROME = 'Google Chrome for Testing'
BROWSER_SCRIPTS = ('browser-cache.mjs', 'browser-runtime.mjs', 'browser-pins.json')
BROWSER_PACKAGES = ('playwright', 'playwright-core', '@playwright', '@deepseek-ai/dsh-browser-use',
                    '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp',
                    '@deepseek-ai/dsh-experimental-browser-use-runtime')
BROWSER_LAUNCHER = re.compile(r'playwright(?:-core|-mcp)?(?:\.(?:bunx|exe|cmd|ps1))?', re.IGNORECASE)
ADAPTER = '@deepseek-ai/dsh-experimental-cua-macos'
BUNDLE = '@deepseek-ai/dsh-cua-bundle'
PACKAGES = (ADAPTER, BUNDLE, '@deepseek-ai/dsh-cua')
FOREIGN_PACKAGES = ('gxde-dsh-computer-use', 'gxde-dsh-windows-consent', '@trycua', '@ubjs',
                    '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native')
# The signed arm64 application in the reviewed DSH release, not a locally rebuilt helper.
CUA_VERSION = '0.2.2-rc.1'
CUA_BUNDLE = 'f0879ec551751eaefd3402b3980575207183f0bf60590e02fb1591e34b740644'
CUA_SHA256 = '87800c34d6fcacd26cf58b127c317df012245f6cace2d0b409452cb521c5f18d'
# Digest of the three locked npm file inventories after omitting only native/bin/darwin-x64.
# Bind the permission UI, Cordis patch and notices too, not just a self-reported file list.
CUA_INVENTORY = '87f917c4acee8237113e0e31f3bae440b5daf44714ed55b9eeea7fdd78047cdd'
PROFILES = {frozenset(): 'slim', frozenset({'chromium', 'computerUse'}): 'complete',
            frozenset({'computerUse'}): 'computer-use-only', frozenset({'chromium'}): 'browser-use-only'}


def add_profile_arguments(parser, *, default=None):
    group = parser.add_mutually_exclusive_group()
    for name in PROFILES.values():
        group.add_argument('--' + name, dest='profile', action='store_const', const=name)
    parser.set_defaults(profile=default)


def excluded_packages(metadata):
    # Legacy slim Hosts keep JS peers; the dedicated control distribution does not.
    if 'computerUse' not in metadata:
        return (*FOREIGN_PACKAGES, *PACKAGES)
    if metadata['browserExecutable'] is None:
        return (*FOREIGN_PACKAGES, *BROWSER_PACKAGES)
    return FOREIGN_PACKAGES


def _regular(root, name):
    path = root / name
    if local(root, path) != path or not path.stat().st_mode & 0o444:
        raise ValueError(f'expected a readable, canonical managed Host file: {name}')
    return path


def _application(root, executable, identifier):
    main = _regular(root, executable)
    app = main.parents[2]
    info = plistlib.loads(_regular(app, 'Contents/Info.plist').read_bytes())
    if (not isinstance(info, dict) or info.get('CFBundlePackageType') != 'APPL'
            or info.get('CFBundleIdentifier') != identifier or info.get('CFBundleExecutable') != main.name):
        raise ValueError(f'{app.name}: invalid upstream application identity')
    overrides = info.get('LSMinimumSystemVersionByArchitecture', {})
    if not isinstance(overrides, dict):
        raise ValueError(f'{app.name}: invalid per-architecture minimum system version')
    minimum = overrides.get('arm64', info.get('LSMinimumSystemVersion'))
    if (not isinstance(minimum, str) or not re.fullmatch(r'\d+\.\d+(?:\.\d+)?', minimum)
            or tuple(map(int, minimum.split('.'))) > (MACOS_TARGET >> 16, MACOS_TARGET >> 8 & 255, MACOS_TARGET & 255)):
        raise ValueError(f'{app.name}: invalid or unsupported minimum macOS version for {version_string(MACOS_TARGET)}')
    image = inspect(main)
    if (image is None or image.kind != 'execute' or image.minos > MACOS_TARGET
            or not main.stat().st_mode & 0o111 or not os.access(main, os.X_OK)):
        raise ValueError(f'{app.name}: expected executable arm64 image for macOS {version_string(MACOS_TARGET)}')
    return app, info


def _browser_tree(directory):
    # Byte-for-byte equivalent of the Playwright cache producer; never follow a framework alias.
    digest = hashlib.sha256()

    def visit(folder):
        for path in sorted(folder.iterdir(), key=lambda p: p.name.encode('utf-8')):
            if path.is_symlink():
                target = os.readlink(path)
                if os.path.isabs(target) or not path.resolve(strict=True).is_relative_to(directory):
                    raise ValueError(f'Chromium link leaves its cache: {path.relative_to(directory)}')
                kind, value = 'link', target
            elif path.is_dir():
                visit(path)
                continue
            elif path.is_file():
                kind, value = 'file', sha(path)
            else:
                raise ValueError(f'invalid Chromium member: {path.relative_to(directory)}')
            row = [path.relative_to(directory).as_posix(), kind, value]
            digest.update((json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8'))
    visit(directory)
    return digest.hexdigest()


def local_chromium_pins(executable_sha, tree_sha):
    if not all(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)
               for value in (executable_sha, tree_sha)):
        raise ValueError('expected local Chromium executable and tree SHA-256')
    pins = read_json(PINS)
    target = pins['chromiumTargets']['darwin-arm64']
    version = target['chromiumVersion']
    pins['chromiumTargets']['darwin-arm64'] = {
        'chromiumVersion': version, 'folder': target['folder'], 'executable': target['executable'],
        'url': f'urn:gxde:chromium:darwin-arm64:local:{version}:sha256:{tree_sha}',
        'treeSha256': tree_sha, 'executableSha256': executable_sha,
    }
    return pins


def _browser(root, metadata, local_pins=None):
    pins = read_json(PINS) if local_pins is None else local_pins
    if local_pins is not None and 'browserSource' not in metadata:
        raise ValueError('expected a local Chromium build, not Chrome for Testing')
    if 'browserSource' in metadata:
        target = pins.get('chromiumTargets', {}).get('darwin-arm64')
        if not target or metadata['browserSource'] != target['url']:
            raise ValueError('unrecognized Darwin Chromium source')
        folder = target['folder']
        binary = target['executable']
        identifier = 'org.chromium.Chromium'
        version = target['chromiumVersion']
    else:
        target = pins['targets']['darwin-arm64']
        folder = 'chrome-' + target['target']
        binary = f'{folder}/{CHROME}.app/Contents/MacOS/{CHROME}'
        identifier = 'com.google.chrome.for.testing'
        version = pins['chromiumVersion']
    versions = metadata['versions']
    revision = pins['browserRevision']
    if (read_json(_regular(root, 'scripts/browser-pins.json')) != pins
            or any(versions.get(name) != value for name, value in pins['browserVersions'].items())
            or versions.get('chromium') != version or metadata.get('browserRevision') != revision):
        raise ValueError('managed Chromium or Playwright versions do not match the release pins')
    for entry in ('scripts/browser-cache.mjs', 'scripts/browser-runtime.mjs', 'node_modules/@playwright/mcp/cli.js',
                  'node_modules/playwright/index.js', 'node_modules/playwright-core/index.js',
                  'node_modules/@deepseek-ai/dsh-browser-use/lib/index.js',
                  'node_modules/@deepseek-ai/dsh-experimental-browser-use-playwright-mcp/lib/index.js'):
        _regular(root, entry)
    descriptor = read_json(_regular(root, 'node_modules/playwright-core/browsers.json'))
    rows = descriptor.get('browsers') if isinstance(descriptor, dict) else None
    if not isinstance(rows, list):
        raise ValueError('missing Playwright browser descriptors')
    chromium = [row for row in rows if isinstance(row, dict) and row.get('name') == 'chromium']
    if (len(chromium) != 1 or chromium[0].get('revision') != revision
            or chromium[0].get('browserVersion') != pins['chromiumVersion']):
        raise ValueError('installed Playwright does not select the pinned Chromium revision')
    cache = Path('browsers') / ('chromium-' + revision)
    executable = cache / binary
    if (metadata['browserExecutable'] != executable.as_posix()
            or set((root / 'browsers').iterdir()) != {root / cache}
            or set((root / cache).iterdir()) != {root / cache / folder}):
        raise ValueError('expected only the pinned Darwin arm64 Chromium cache and executable')
    app, info = _application(root, executable, identifier)
    if (info.get('CFBundleShortVersionString') != version
            or metadata.get('browserSha256') != target['executableSha256']
            or metadata.get('browserTreeSha256') != target['treeSha256']
            or sha(root / executable) != target['executableSha256']
            or _browser_tree(root / cache) != target['treeSha256']):
        raise ValueError('managed Chromium application or tree differs from the official release')
    return app


def _computer_use(root, metadata):
    capability = metadata.get('computerUse')
    if (not isinstance(capability, dict) or capability.get('schemaVersion') != 2
            or capability.get('package') != ADAPTER or capability.get('provider') != 'dsh-cua'
            or any(key in capability for key in ('helper', 'helperVersion', 'helperSha256'))
            or metadata['versions'].get('@deepseek-ai/cordis') != '4.1.0'
            or not isinstance(capability.get('files'), dict)
            or any(metadata['versions'].get(name) != CUA_VERSION for name in (*PACKAGES, '@deepseek-ai/dsh-computer-use'))):
        raise ValueError('expected the official DSH macOS computerUse v2 binding')
    _regular(root, 'node_modules/@deepseek-ai/cordis/lib/index.js')
    _regular(root, 'node_modules/@deepseek-ai/dsh-computer-use/lib/index.js')
    inventory = {}
    for name in PACKAGES:
        package = root / 'node_modules' / name
        _regular(root, package.relative_to(root) / 'lib/index.js')
        pending = [package]
        while pending:
            for path in pending.pop().iterdir():
                if path.is_symlink():
                    raise ValueError(f'non-canonical computerUse member: {path.relative_to(root)}')
                if path.is_dir():
                    if path.name != 'node_modules':
                        pending.append(path)
                    elif any((path / scope).exists() for scope in ('@deepseek-ai', '@trycua', '@ubjs')):
                        raise ValueError('unexpected private computerUse SDK')
                elif path.is_file():
                    inventory[path.relative_to(root).as_posix()] = sha(path)
                else:
                    raise ValueError(f'invalid computerUse member: {path.relative_to(root)}')
    if inventory != capability['files']:
        raise ValueError('computerUse.files does not match the installed DSH packages')
    if fingerprint(inventory) != CUA_INVENTORY:
        raise ValueError('computerUse packages differ from the official arm64 application and permission UI')
    _regular(root, f'node_modules/{BUNDLE}/cordis.patch.yml')
    native = Path('node_modules') / ADAPTER / 'native/bin/darwin-arm64'
    if set((root / native.parent).iterdir()) != {root / native}:
        raise ValueError('expected only the Darwin arm64 computerUse backend')
    current = read_json(_regular(root, native / 'current.json'))
    if not isinstance(current, dict) or current.get('bundle') != CUA_BUNDLE:
        raise ValueError('DSH current.json does not select the reviewed arm64 application')
    executable = native / current['bundle'] / 'DSH Computer Use.app/Contents/MacOS/dsh-cua-native'
    if inventory.get(executable.as_posix()) != CUA_SHA256:
        raise ValueError('DSH computerUse executable differs from the official arm64 helper')
    app, _ = _application(root, executable, 'com.deepseek.harness.computer-use')
    _regular(app, 'Contents/_CodeSignature/CodeResources')
    return app


def inspect_apps(root, metadata, profile, *, local_pins=None):
    """Validate both the selected applications and the absence of every unselected backend."""
    versions = metadata['versions']
    browser = metadata['browserExecutable'] is not None
    computer = 'computerUse' in metadata
    apps = {}
    excluded = excluded_packages(metadata)
    for name in versions:
        if name in excluded or name.partition('/')[0] in excluded:
            raise ValueError(f'unexpected capability package version in the Darwin Host: {name}')
    for name in excluded:
        if os.path.lexists(root / 'node_modules' / name):
            raise ValueError(f'unexpected capability package in the Darwin Host: {name}')
    if browser:
        apps['chromium'] = _browser(root, metadata, local_pins)
    elif (any(field in metadata for field in ('browserRevision', 'browserSha256', 'browserTreeSha256', 'browserSource'))
          or 'chromium' in versions or os.path.lexists(root / 'browsers')):
        raise ValueError('Host contains undeclared browser components')
    elif computer:
        for name in BROWSER_SCRIPTS:
            if os.path.lexists(root / 'scripts' / name):
                raise ValueError(f'unexpected browser component in control-only Host: scripts/{name}')
    if computer:
        apps['computerUse'] = _computer_use(root, metadata)
    actual = PROFILES[frozenset(apps)]
    if profile is not None and actual != profile:
        raise ValueError(f'expected --{profile} Host, found --{actual}; check --browser-cache and --computer-use inputs')
    return apps
