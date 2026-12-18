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
CU_PACKAGES = {PROVIDER_NAME, 'gxde-dsh-windows-consent', '@deepseek-ai/dsh-experimental-cua-macos',
               '@deepseek-ai/dsh-cua', '@deepseek-ai/dsh-cua-bundle',
               '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native'}
HELPER_PATH = '/usr/bin/' + COMPUTER_USE_PACKAGE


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
        raise ValueError('full Host requires the versioned independent /usr/bin/gxde-computer-use binding')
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


def _require_slim(host, manifest):
    if (manifest.get('browserExecutable', False) is not None
            or {'browserRevision', 'browserSha256', 'browserTreeSha256', 'computerUse'} & manifest.keys()
            or (CU_PACKAGES | {'chromium'}) & manifest['versions'].keys()
            or any(name.startswith(('@trycua/', '@ubjs/')) for name in manifest['versions'])
            or os.path.lexists(host / 'browsers')
            or any(os.path.lexists(host / 'node_modules' / name) for name in CU_PACKAGES | {'@trycua', '@ubjs'})):
        raise ValueError('slim Host must be prepared without --browser-cache and --computer-use')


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
    if os.path.lexists(host / 'bin' / COMPUTER_USE_PACKAGE):
        raise ValueError('Host must not bundle a second gxde-computer-use executable')
    for name in ('start-host.mjs', 'start-cli.mjs', 'local-profile.mjs', 'runtime-manifest.mjs', 'computer-use-runtime.mjs',
                 'browser-cache.mjs', 'browser-runtime.mjs', 'browser-pins.json'):
        if _file(host, 'scripts/' + name).read_bytes() != (PLUGINS / 'scripts' / name).read_bytes():
            raise ValueError('managed Host file differs from release source: ' + name)

    def verify(label, *args):
        result = subprocess.run([checker, *args], cwd=PLUGINS / 'scripts',
                                env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}, text=True, capture_output=True)
        if result.returncode:
            raise ValueError(label + ' verification failed with ' + str(checker) + ': '
                             + (result.stderr or result.stdout).strip())

    if profile == 'slim':
        _require_slim(host, manifest)
        return None
    binding = _require_provider(host, manifest)
    # Use the packager API, not requireInstalledComputerUse: only the builder
    # has the target's dpkg database. Offline extraction checks the payload.
    verify('computer-use payload', '--input-type=module', '--eval',
           'import {installedRuntime,requireComputerUsePayload} from "./runtime-manifest.mjs";'
           'requireComputerUsePayload(installedRuntime(process.argv[1]));', host)
    # The repository verifier checks the pinned Playwright dependency graph, target,
    # executable and tree hashes offline. Only --launch would execute the browser.
    verify('full Host browser-cache', 'browser-cache.mjs', 'verify', '--host', host)
    chrome = manifest['browserExecutable']
    _file(host, chrome, executable=True)
    _file(host, str(Path(chrome).with_name('chrome_crashpad_handler')), executable=True)
    return binding
