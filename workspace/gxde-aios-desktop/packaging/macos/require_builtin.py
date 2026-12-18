"""Build the macOS arm64 N-API addon in the staged bundle, never in the producer's host.

Pass --addon-inputs DIR to deploy.py. DIR contains these SHA-256 pinned archives:
https://codeload.github.com/deepseek-ai/dsh-node-addon-require-builtin/tar.gz/<REVISION>
https://nodejs.org/dist/v24.12.0/node-v24.12.0-headers.tar.gz
https://registry.npmjs.org/<package>/-/<package>-<version>.tgz

The locked 0.1.10 prebuild needs macOS 15 and has no matching public source release.
Use the complete public 0.1.9 family allowed by DSH, not a mixed-version install.
"""
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import tempfile

from macho import MACOS_TARGET, inspect, version_string
from verify import HOST_ROOT


REVISION = 'a58d3599a2e551d7d706d1ff796c9fd4bbaff63c'
SOURCE = 'dsh-node-addon-require-builtin-' + REVISION
HEADERS = 'node-v24.12.0-headers.tar.gz'
API = 'node-addon-api-8.9.0'
ENTRY = 'node-addon-require-builtin'
PLATFORM = ENTRY + '-darwin-arm64'
PACKAGES = (ENTRY, 'node-addon-native-custom-loader', PLATFORM)
BINARY = Path('node_modules') / PLATFORM / 'prebuilt/darwin-arm64-napi-v9.node'
INPUTS = {
    SOURCE + '.tar.gz': '286616f15e4f12013988e45ad27a69b4968a9f059c8bd351e412505230577948',
    HEADERS: 'af120bedced0f62cf6506503347e165032b50274383e0dcc6d216c8d32260172',
    API + '.tgz': '19b87e2ce3a77fec0121ac97d7db088aae28aacfff481adab50d5f61b70e68f4',
    ENTRY + '-0.1.9.tgz': '294587fd95a71dced665a11e5e037ac27441e4b0ea710e08474366a03b54a1ef',
    'node-addon-native-custom-loader-0.1.9.tgz': '0aa7b2c02cfca9bf1aa3ad788e37c8c4ec5369b9e49f0fa6988496489abadee8',
    PLATFORM + '-0.1.9.tgz': 'd2c9556551583c78268a31a3230a14b8e68c1246a58613c87978c59bb3c58039',
}


def _unpack(inputs, name, prefix, root, selected=None):
    # Read only regular source/package files. Never install an npm prebuilt image.
    with (inputs / name).open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
        if digest.hexdigest() != INPUTS[name]:
            raise ValueError('require-builtin input SHA-256 mismatch: ' + name)
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode='r:gz') as archive:
            for item in archive:
                if not item.isfile() or not item.name.startswith(prefix):
                    continue
                relative = item.name[len(prefix):]
                if relative.endswith('.node') or (selected is not None and relative not in selected):
                    continue
                destination = root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open('xb') as output:
                    shutil.copyfileobj(archive.extractfile(item), output)


def stage_require_builtin(contents, inputs, run):
    host = contents / HOST_ROOT
    modules = host / 'node_modules'
    for name in PACKAGES:
        package = modules / name
        manifest = json.loads((package / 'package.json').read_text(encoding='utf-8'))
        if (package.resolve() != package or manifest['name'] != name or manifest['version'] != '0.1.10'):
            raise ValueError(f'expected a local {name}@0.1.10 before macOS staging')
    for name in ('dsh', 'dsh-app-boot', 'dsh-hmr', 'cordis-plugin-loader'):
        package = modules / '@deepseek-ai' / name / 'package.json'
        manifest = json.loads(package.read_text(encoding='utf-8'))
        section = 'peerDependencies' if name == 'cordis-plugin-loader' else 'dependencies'
        if manifest.get(section, {}).get(ENTRY) != '^0.1.9':
            raise ValueError(f'recheck macOS {ENTRY} compatibility with {name}')

    with tempfile.TemporaryDirectory(dir=contents.parent.parent) as tmp:
        work = Path(tmp)
        src, include, api = work / 'native', work / 'include', work / 'api'
        _unpack(inputs, SOURCE + '.tar.gz', SOURCE + '/packages/native/', src)
        _unpack(inputs, HEADERS, 'node-v24.12.0/include/node/', include,
                {'node_api.h', 'node_api_types.h', 'js_native_api.h', 'js_native_api_types.h', 'node_version.h'})
        _unpack(inputs, API + '.tgz', 'package/', api)
        for name in PACKAGES:
            _unpack(inputs, name + '-0.1.9.tgz', 'package/', work / 'node_modules' / name)
        # Use the N-API (not Node ABI) and require-builtin (not internal-loader) branches of binding.gyp.
        binding = json.loads((src / 'binding.gyp').read_text(encoding='utf-8'))['targets'][0]
        napi, product = binding['conditions'][0][2], binding['conditions'][1][1]
        defines = binding['defines'] + napi['defines'] + product['defines']
        target = version_string(MACOS_TARGET)
        binary = work / BINARY
        binary.parent.mkdir()
        run(['/usr/bin/xcrun', '--sdk', 'macosx', 'clang++', '-arch', 'arm64', '-mmacosx-version-min=' + target,
             '-Werror=unguarded-availability-new', '-std=c++17', '-O2', '-fno-exceptions', '-fvisibility=hidden',
             '-bundle', '-undefined', 'dynamic_lookup', '-I', include, '-I', api, *('-D' + d for d in defines),
             *(src / source for source in binding['sources'] + napi['sources']), '-o', binary])
        image = inspect(binary)
        if image is None or image.kind != 'bundle' or image.minos != MACOS_TARGET:
            raise ValueError('require-builtin was not built for macOS arm64 ' + target)
        for name in PACKAGES:
            installed, rebuilt = modules / name, work / 'node_modules' / name
            # Keep the producer's directory and file modes, not the build's umask 077.
            members = {p.relative_to(rebuilt) for p in rebuilt.rglob('*')}
            if members != {p.relative_to(installed) for p in installed.rglob('*')}:
                raise ValueError(f'unexpected file inventory in {name}')
            for member in members:
                old, new = installed / member, rebuilt / member
                if old.is_symlink() or old.is_file() != new.is_file():
                    raise ValueError(f'unexpected package member: {old}')
                if new.is_file():
                    shutil.copymode(old, new)
                    new.replace(old)
        notices = contents / 'Resources/licenses/third-party'
        notices.mkdir(parents=True, exist_ok=True)
        license_file = notices / (API + '-LICENSE.md')
        shutil.copyfile(api / 'LICENSE.md', license_file)
        shutil.copymode(modules / ENTRY / 'LICENSE', license_file)
        index = notices / 'npm-components.json'
        if index.exists():
            rows = json.loads(index.read_text(encoding='utf-8'))
            for row in rows:
                if row['name'] in PACKAGES and row['package'] == 'node_modules/' + row['name']:
                    row['version'] = '0.1.9'
            index.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return {'packages': dict.fromkeys(PACKAGES, '0.1.9'), 'replaces': '0.1.10', 'revision': REVISION,
            'arch': 'arm64', 'minos': target, 'defines': defines, 'inputSha256': INPUTS}
