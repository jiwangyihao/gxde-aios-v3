"""Static Linux Host checks shared by Debian staging and archive verification."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from dependencies import COMPUTER_USE_PACKAGE, inspect_elf

WORKSPACE = Path(__file__).resolve().parents[3]
PLUGINS = WORKSPACE / 'gxde-aios-plugins'
PROVIDER = WORKSPACE / 'gxde-aios-platform/provider'
PROVIDER_NAME = 'gxde-dsh-computer-use'
BROWSER_PROFILES = frozenset(('full', 'browser-use-only'))
COMPUTER_PROFILES = frozenset(('full', 'computer-use-only'))
RELEASE_PROFILES = BROWSER_PROFILES | COMPUTER_PROFILES
HOST_PROFILES = RELEASE_PROFILES | {'slim'}
FOREIGN_PROVIDERS = {'gxde-dsh-windows-consent', '@deepseek-ai/dsh-experimental-cua-macos',
                     '@deepseek-ai/dsh-cua', '@deepseek-ai/dsh-cua-bundle',
                     '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native', '@trycua', '@ubjs'}
HELPER_PATH = '/usr/bin/' + COMPUTER_USE_PACKAGE
_BROWSER_SCRIPTS = ('browser-cache.mjs', 'browser-runtime.mjs', 'browser-pins.json')


def _file(host, name, *, executable=False):
    path = host / name
    bits = 0o005 if executable else 0o004
    if (path.resolve() != path or not path.is_file() or path.stat().st_mode & bits != bits):
        raise ValueError('missing, linked or inaccessible managed Host file: ' + name)
    return path


def _metadata(path):
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('invalid Host metadata: ' + str(path))
    return value


def _require_provider(host, manifest):
    binding = manifest.get('computerUse')
    if (not isinstance(binding, dict) or binding.get('schemaVersion') != 2
            or binding.get('package') != PROVIDER_NAME or binding.get('provider') != 'gxde-computer-use-linux'
            or binding.get('helper') != HELPER_PATH
            or not isinstance(binding.get('helperVersion'), str)
            or not re.fullmatch(r'[0-9][A-Za-z0-9.+:~\-]*', binding['helperVersion'])
            or not isinstance(binding.get('helperSha256'), str)
            or not re.fullmatch(r'[0-9a-f]{64}', binding['helperSha256'])):
        raise ValueError('Computer Use requires the versioned independent /usr/bin/gxde-computer-use binding')
    source = _metadata(PROVIDER / 'package.json')
    prefix = 'node_modules/' + PROVIDER_NAME + '/'
    expected = {}
    for name in ['package.json', 'README.md', *source['files']]:
        original = PROVIDER / name.removeprefix('dist/')
        content = _file(host, prefix + name).read_bytes()
        if content != original.read_bytes():
            raise ValueError('computer-use provider file differs from source: ' + name)
        expected[prefix + name] = hashlib.sha256(content).hexdigest()
    members = {p.relative_to(host).as_posix() for p in (host / prefix).rglob('*')
               if p.is_symlink() or not p.is_dir()}
    if binding.get('files') != expected or members != expected.keys():
        raise ValueError('computer-use provider file inventory or SHA256 mismatch')
    for name, version in source['peerDependencies'].items():
        package = _metadata(_file(host, 'node_modules/' + name + '/package.json'))
        if (package.get('name') != name or package.get('version') != version
                or manifest['versions'].get(name) != version):
            raise ValueError('computer-use peer version mismatch: ' + name)
    if manifest['versions'].get(PROVIDER_NAME) != source['version']:
        raise ValueError('computer-use provider version mismatch')
    return binding


def _require_script(host, name):
    source = PLUGINS / 'scripts' / name
    if source.resolve().is_relative_to(host):
        raise ValueError('trusted release script must be outside the candidate Host: ' + name)
    if _file(host, 'scripts/' + name).read_bytes() != source.read_bytes():
        raise ValueError('managed Host file differs from release source: ' + name)


def _require_control_links(host):
    # The payload gate checks package and launcher names without following links.
    # Workspace links must resolve inside this Host, not just inside the deb.
    def visit(directory):
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    visit(entry.path)
                elif entry.is_symlink():
                    link = Path(entry.path)
                    if link.readlink().is_absolute():
                        raise ValueError('absolute Host link: ' + str(link.relative_to(host)))
                    try:
                        target = link.resolve(strict=True)
                    except (OSError, RuntimeError) as error:
                        raise ValueError('broken Host link: ' + str(link.relative_to(host))) from error
                    if not target.is_relative_to(host) or target in link.parents:
                        raise ValueError('invalid Host link: ' + str(link.relative_to(host)))

    visit(host)


def _require_layout(host, manifest, profile):
    """Require both the declarations and their roots, including explicit absence."""
    if profile not in HOST_PROFILES:
        raise ValueError('unknown managed Linux Host profile: ' + str(profile))
    versions = manifest['versions']
    browser = profile in BROWSER_PROFILES
    computer = profile in COMPUTER_PROFILES
    modules = host / 'node_modules'
    if (FOREIGN_PROVIDERS & versions.keys() or any(name.startswith(('@trycua/', '@ubjs/')) for name in versions)
            or any(os.path.lexists(modules / name) for name in FOREIGN_PROVIDERS)):
        raise ValueError('foreign computer-use provider in Linux Host')
    if (('computerUse' in manifest) != computer or (PROVIDER_NAME in versions) != computer
            or os.path.lexists(modules / PROVIDER_NAME) != computer):
        raise ValueError(profile + ' Host computer-use binding, version or provider mismatch')
    if ('browserExecutable' not in manifest or (manifest['browserExecutable'] is not None) != browser
            or any((key in manifest) != browser for key in ('browserRevision', 'browserSha256', 'browserTreeSha256'))
            or ('chromium' in versions) != browser or os.path.lexists(host / 'browsers') != browser):
        raise ValueError(profile + ' Host browser declaration, version or cache mismatch')
    # Slim still ships the verifier and pins; only the control-only payload omits them.
    for name in _BROWSER_SCRIPTS:
        if profile != 'computer-use-only':
            _require_script(host, name)
        elif os.path.lexists(host / 'scripts' / name):
            raise ValueError('unexpected browser file in computer-use-only Host: scripts/' + name)


def _trusted_node(host, build_node):
    checker = Path(build_node or '/usr/bin/node').resolve(strict=True)
    candidate = host / 'node_modules/node/bin/node'
    if checker.is_relative_to(host) or (candidate.is_file() and checker.samefile(candidate)):
        raise ValueError('trusted --build-node must be outside the candidate Host')
    version = subprocess.check_output([checker, '--version'], cwd=PLUGINS, text=True,
                                      env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}).strip()
    expected = 'v' + _metadata(PLUGINS / 'package.json')['dependencies']['node']
    if version != expected:
        raise ValueError(f'--build-node requires trusted Node {expected}; found {version!r} at {checker}')
    return checker


def check_host(host, profile, architecture=None, *, build_node=None):
    """Use trusted build sources only. Never import or run code from the candidate."""
    host = Path(host).resolve(strict=True)
    checker = _trusted_node(host, build_node)
    manifest = _metadata(_file(host, 'gxde-host-runtime.json'))
    versions = manifest.get('versions')
    expected = _metadata(PLUGINS / 'package.json')['dependencies']
    node = _file(host, 'node_modules/node/bin/node', executable=True)
    native = inspect_elf(node)
    if (manifest.get('schemaVersion') != 1 or manifest.get('platform') != 'linux'
            or manifest.get('node') != 'node_modules/node/bin/node' or manifest.get('entry') != 'scripts/start-host.mjs'
            or native['type'] not in ('EXEC', 'DYN') or architecture and native['architecture'] != architecture
            or native['architecture'] not in ('amd64', 'arm64')
            or manifest.get('arch') != {'amd64': 'x64', 'arm64': 'arm64'}[native['architecture']]
            or not isinstance(versions, dict)
            or any(versions.get(name) != expected[name] for name in ('node', '@deepseek-ai/dsh'))):
        raise ValueError('managed Linux Host schema, architecture, Node or DSH version mismatch')
    _require_layout(host, manifest, profile)
    if os.path.lexists(host / 'bin' / COMPUTER_USE_PACKAGE):
        raise ValueError('Host must not bundle a second gxde-computer-use executable')
    for name in ('start-host.mjs', 'start-cli.mjs', 'local-profile.mjs', 'runtime-manifest.mjs',
                 'computer-use-runtime.mjs', 'native-runtime.mjs', 'windows-runtime.mjs', 'start-portal.mjs',
                 'acp-client.mjs', 'acp-session.mjs', 'restricted-control.mjs'):
        _require_script(host, name)
    if profile == 'computer-use-only':
        _require_control_links(host)

    def verify(label, *args):
        result = subprocess.run([checker, *args], cwd=PLUGINS / 'scripts',
                                env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}, text=True, capture_output=True)
        if result.returncode:
            raise ValueError(label + ' verification failed with ' + str(checker) + ': '
                             + (result.stderr or result.stdout).strip())

    binding = _require_provider(host, manifest) if profile in COMPUTER_PROFILES else None
    # Resolve the default plugins without importing them. Only the builder has the
    # target dpkg database; the archive must pass the payload-only provider gate.
    verify('managed Host payload', '--input-type=module', '--eval',
           'import * as gate from "./runtime-manifest.mjs";'
           'const runtime=gate.installedRuntime(process.argv[1]); gate.requireInstalledPackages(runtime);'
           'if (process.argv[2]==="computer-use-only") gate.requireControlOnlyPayload(runtime);'
           'else if (process.argv[2]==="full") gate.requireComputerUsePayload(runtime);', host, profile)
    if profile in BROWSER_PROFILES:
        # Checks the pinned Playwright graph, executable and tree hashes offline.
        verify('managed browser-cache', 'browser-cache.mjs', 'verify', '--host', host)
        chrome = manifest['browserExecutable']
        _file(host, chrome, executable=True)
        _file(host, str(Path(chrome).with_name('chrome_crashpad_handler')), executable=True)
    return binding
