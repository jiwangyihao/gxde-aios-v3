#!/usr/bin/env python3
"""Stage and statically verify a standalone GXDE Qt desktop .app on an authorized arm64 Mac.

Fresh build (explicit native SDK/dependency prefixes; PREFIX must not exist):
  python3 -B deploy.py --prefix PREFIX --qt QT --gxtk7-prefix SDK --icu ICU --qrencode QR --host-runtime PAYLOAD
Prepare PAYLOAD on the same Mac with the release plugins checkout:
  node scripts/browser-cache.mjs prepare --browser-cache CACHE
  node scripts/package-host.mjs --output PAYLOAD --browser-cache CACHE --computer-use
Deployment defaults to --complete (both inputs). For --slim omit both optional inputs.
For --computer-use-only pass only --computer-use to package-host; for --browser-use-only
pass only --browser-cache CACHE. Each choice requires a matching, freshly prepared PAYLOAD.
The control-only audit requires the release checkout's pinned build-host Node on PATH.
For this profile --notices must contain THIRD-PARTY-NOTICES.txt. The npm-components.json
index is generated from the staged Host, not supplied by the build machine.
Pass --addon-inputs DIR for the pinned macOS 14 require-builtin rebuild (see require_builtin.py).
Reuse a build from this entry without modifying it (pin its trusted executable digest):
  python3 -B deploy.py --prefix PREFIX --qt QT --gxtk7-prefix SDK --icu ICU --qrencode QR --host-runtime PAYLOAD \
      --existing-app INPUT.app --executable-sha256 HEX --qml-source MATCHING_CHECKOUT/qml
The main executable must be a native arm64 macOS executable matching the pinned digest.
SDK is the installed GXTK7/Bernese prefix with its authoritative layout.v1 manifest;
its qml/ import root and lib/cmake/GxdeBerneseQt6 package are separate from the Qt SDK.
Pass --notices DIRECTORY to include additional third-party license texts and the
runtime attribution inventory under Contents/Resources/licenses before signing.

Uses the existing CMake Desktop install component and the selected Qt SDK's macdeployqt.
Never launches the product, installs an SDK, invokes Gatekeeper, uses a signing identity,
or requests notarization. The relocated copy receives a local ad-hoc signature only.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from macho import MACOS_TARGET, bundle_images, inspect, version_string
from require_builtin import BINARY, stage_require_builtin
from managed_apps import add_profile_arguments
from verify import APP, CONTROL_SCRIPTS, HOST_ROOT, PLUGINS, inspect_runtime, verify
from qt_layout import REQUIRED_MODULES
from gxtk7_layout import bundle_path, inspect_install, stage_toolkit_import, stage_toolkit_native


SOURCE = Path(__file__).resolve().parents[2]
ICON_FILE = APP + '.icns'
LIBRARY = re.compile(r'lib(icu(?:uc|data|i18n)|qrencode)(?:\.\d+)*\.dylib\Z')
SYSTEM_CXX = '@rpath/libc++.1.dylib'
FRAMEWORK_RUNPATH = '@executable_path/../Frameworks'


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def required_file(directory, *names):
    for name in names:
        path = directory / name
        if path.is_file():
            return path
    raise ValueError(f'missing input under {directory}: ' + ' or '.join(names))


def inside(path, directory):
    return path.resolve().is_relative_to(directory.resolve())


def require_separate_output(prefix, inputs):
    for input_dir in inputs:
        if input_dir and (inside(prefix, input_dir) or inside(input_dir, prefix)):
            raise ValueError('use a new output prefix outside the source and all SDK/input directories')


def require_qt_version(qt_version, toolkit):
    if not re.fullmatch(r'6\.10\.\d+', qt_version):
        raise ValueError('expected Qt 6.10.x, got ' + qt_version)
    if qt_version != toolkit['document']['qtVersion']:
        raise ValueError('selected Qt SDK version does not match the genuine toolkit layout')


def relative_load(loader, target):
    return '@loader_path/' + Path(os.path.relpath(target, loader.parent)).as_posix()


def snapshot_qml(source, destination):
    """Hash the private tree that the build and import scanner actually consume."""
    shutil.copytree(source, destination, symlinks=True)
    inputs = {}
    for path in destination.rglob('*'):
        if path.is_symlink():
            raise ValueError(f'QML input must not be a symlink: {path.relative_to(destination)}')
        if path.is_file():
            inputs[path.relative_to(destination).as_posix()] = sha(path)
    if 'Main.qml' not in inputs:
        raise ValueError('missing QML input Main.qml')
    manifest = json.dumps(inputs, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return inputs, hashlib.sha256(manifest).hexdigest()


def prepare_build_source(source, work):
    # CMake and macdeployqt use the same private qml/. The rest of the checkout stays read-only.
    view = work / 'source'
    for entry in source.iterdir():
        if entry.name not in ('qml', 'CMakeLists.txt'):
            (view / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())
    # Desktop also configures ../mascot-packs; installing only Desktop still omits that component.
    (view.parent / 'mascot-packs').symlink_to(source.parent / 'mascot-packs', target_is_directory=True)
    # The desktop and Host share the preset license and original upstream NOTICE.
    (view.parent / 'gxde-aios-plugins').symlink_to(source.parent / 'gxde-aios-plugins', target_is_directory=True)
    build = work / 'build'
    build.mkdir()
    # Link the root Desktop target only. The relative input also works in paths with spaces or commas.
    project = view / 'CMakeLists.txt'
    project.write_bytes((source / project.name).read_bytes())
    with project.open('a', encoding='utf-8') as stream:
        stream.write('\nif(NOT GXDE_DSH_MANAGED_RUNTIME\n'
                     '   OR NOT GXDE_DSH_RUNTIME_PLATFORM STREQUAL "darwin"\n'
                     '   OR NOT GXDE_DSH_RUNTIME_RELATIVE_DIR STREQUAL "../Resources/gxde-aios/host")\n'
                     '  message(FATAL_ERROR "macOS deployment requires the bundle-local managed host configuration")\n'
                     'endif()\n')
        # The formal target earns this binding only after genuine SDK discovery, not by staging files.
        stream.write('if(TARGET gxde_kit OR TARGET gxde_kitplugin)\n'
                     '  message(FATAL_ERROR "macOS deployment refuses legacy GxdeKit targets; remove the old linked/imported toolkit")\n'
                     'endif()\n')
        stream.write('if(NOT TARGET GxdeBernese::Qt6)\n'
                     '  message(FATAL_ERROR "macOS deployment requires genuine SDK discovery: GxdeBernese::Qt6")\n'
                     'endif()\n')
        stream.write(f'get_target_property(_gxde_packaged_definitions {APP} COMPILE_DEFINITIONS)\n'
                     'if(NOT "GXDE_DESKTOP_GXTK7" IN_LIST _gxde_packaged_definitions)\n'
                     '  message(FATAL_ERROR "macOS deployment requires genuine Darwin integration: GXDE_DESKTOP_GXTK7 on the desktop target")\n'
                     'endif()\n')
        # find_package may ignore an absent/incompatible _DIR and resolve a different SDK.
        stream.write('if(NOT GxdeBerneseQt6_CONFIG OR NOT EXISTS "${GxdeBerneseQt6_CONFIG}"\n'
                     '   OR NOT GXDE_GXTK7_QML_ROOT)\n'
                     '  message(FATAL_ERROR "macOS deployment requires a resolved Bernese config in the selected GXTK7 SDK")\n'
                     'endif()\n'
                     'file(REAL_PATH "${GxdeBerneseQt6_CONFIG}" _gxde_packaged_bernese_config)\n'
                     'get_filename_component(_gxde_packaged_bernese_dir "${_gxde_packaged_bernese_config}" DIRECTORY)\n'
                     'file(REAL_PATH "${GXDE_GXTK7_QML_ROOT}/../lib/cmake/GxdeBerneseQt6" _gxde_packaged_expected_bernese_dir)\n'
                     'if(NOT _gxde_packaged_bernese_dir STREQUAL _gxde_packaged_expected_bernese_dir)\n'
                     '  message(FATAL_ERROR "macOS deployment refuses a Bernese package outside the selected GXTK7 SDK")\n'
                     'endif()\n')


def check_existing_main(main, expected_sha):
    if sha(main) != expected_sha.lower():
        raise ValueError('existing app main executable SHA-256 does not match the expected input')
    image = inspect(main)
    if image is None or image.kind != 'execute':
        raise ValueError('missing native arm64 main executable')


def select_host(root, work):
    """Keep node-pty's Darwin prebuild without modifying the frozen producer output."""
    pty = root / 'node_modules/node-pty'
    prebuilds = pty / 'prebuilds'
    if not prebuilds.is_dir():
        return root
    native = prebuilds / 'darwin-arm64'
    for name in ('pty.node', 'spawn-helper'):
        required_file(native, name)
    # node-pty ships its Linux, Windows and Intel builds in the same npm archive.
    # Do not ignore foreign binaries elsewhere: they must still fail the Mach-O walk.
    def skip(directory, names):
        if Path(directory) == prebuilds:
            return [name for name in names if name.startswith(('linux-', 'win32-', 'darwin-x64'))]
        return ['conpty'] if Path(directory) == pty / 'third_party' else []
    return shutil.copytree(root, work / 'host', symlinks=True, ignore=skip)


def stage_icon(contents):
    icon_source = SOURCE / 'app' / ICON_FILE
    if not icon_source.is_file():
        raise ValueError(f'missing macOS bundle icon: {icon_source}')
    with icon_source.open('rb') as stream:
        if stream.read(4) != b'icns':
            raise ValueError(f'invalid macOS bundle icon (expected icns): {icon_source}')
    destination = contents / 'Resources' / ICON_FILE
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(icon_source, destination)
    return destination


def set_bundle_identity(contents):
    # The default CMake plist uses com.yourcompany and drops the patch version.
    path = contents / 'Info.plist'
    if path.is_symlink():
        raise ValueError('expected a local Contents/Info.plist')
    info = plistlib.loads(path.read_bytes())
    version = info.get('CFBundleVersion')
    if not isinstance(version, str) or not version:
        raise ValueError('missing CFBundleVersion in the desktop bundle')
    info.update(CFBundleIdentifier='org.gxde.' + APP, CFBundleName='GXDE AIOS',
                CFBundleDisplayName='GXDE AIOS', CFBundleShortVersionString=version,
                CFBundleIconFile=ICON_FILE, LSMinimumSystemVersion=version_string(MACOS_TARGET))
    path.write_bytes(plistlib.dumps(info))


def stage_notices(source, contents):
    destination = contents / 'Resources/licenses/third-party'
    for item in sorted(source.rglob('*')):
        if item.is_symlink() or not (item.is_dir() or item.is_file()):
            raise ValueError(f'expected regular local notice: {item}')
        if item.is_file():
            text = item.read_text(encoding='utf-8')
            if not text.strip() or '\0' in text:
                raise ValueError(f'expected non-empty UTF-8 notice: {item}')
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)


def _control_notices(contents, cua):
    host = contents / HOST_ROOT
    notices = contents / 'Resources/licenses/third-party'
    for path in (notices / 'THIRD-PARTY-NOTICES.txt', host / 'node_modules/node/LICENSE',
                 host / 'node_modules/@deepseek-ai/dsh-cua/LICENSE',
                 host / 'node_modules/@deepseek-ai/dsh-cua-bundle/LICENSE',
                 cua / 'Contents/Resources/LICENSE.cua-driver',
                 cua / 'Contents/Resources/LICENSE.computer-use-icon'):
        if path.is_symlink() or not path.is_file() or not path.read_text(encoding='utf-8').strip():
            raise ValueError(f'missing redistribution notice: {path.relative_to(contents)}')

    rows = []
    for directory, _, files in os.walk(host):
        if 'package.json' not in files:
            continue
        package = Path(directory)
        parent = package.parent
        if parent.name.startswith('@'):
            parent = parent.parent
        if parent.name != 'node_modules' and parent != host / 'packages':
            continue
        manifest = json.loads((package / 'package.json').read_text(encoding='utf-8'))
        rows.append({'package': package.relative_to(host).as_posix(), 'name': manifest['name'],
                     'version': manifest['version'], 'license': manifest.get('license'),
                     'notices': sorted(f for f in files if f.lower().startswith(
                         ('license', 'notice', 'copying', 'copyright')))})
    rows.sort(key=lambda row: row['package'])
    (notices / 'npm-components.json').write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def configure_args(cmake, work, qt, icu, qr, runtime, toolkit):
    # Temporary discovery rpaths are confined to staging and removed before verification.
    libdirs = list(map(str, (qt / 'lib', *toolkit['library_dirs'], icu / 'lib', qr / 'lib'))) + ['/usr/lib']
    return [cmake, '-S', work / 'source', '-B', work / 'build', '-G', 'Unix Makefiles',
            '-DGXDE_PLATFORM_SOURCE_DIR=' + str(SOURCE.parent / 'gxde-aios-platform'),
            '-DGXDE_CONTRACTS_DIR=' + str(SOURCE.parent / 'contracts'),
            '-DGXDE_DSH_RUNTIME_DIR=' + str(runtime),
            '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_OSX_ARCHITECTURES=arm64',
            '-DCMAKE_OSX_DEPLOYMENT_TARGET=' + version_string(MACOS_TARGET),
            '-DGXDE_GXTK7_QML_ROOT=' + str(toolkit['root'] / 'qml'),
            '-DGxdeBerneseQt6_DIR=' + str(toolkit['root'] / 'lib/cmake/GxdeBerneseQt6'),
            '-DCMAKE_PREFIX_PATH=' + ';'.join(map(str, (toolkit['root'], qt, icu, qr))), '-DICU_ROOT=' + str(icu),
            '-DCMAKE_FIND_USE_PACKAGE_REGISTRY=OFF', '-DCMAKE_FIND_USE_SYSTEM_PACKAGE_REGISTRY=OFF',
            '-DQRENCODE_INCLUDE_DIR=' + str(qr / 'include'),
            '-DQRENCODE_LIBRARY=' + str(required_file(qr / 'lib', 'libqrencode.dylib')),
            '-DGXDE_ABOUT_QTPATHS=' + str(required_file(qt, 'bin/qtpaths', 'bin/qtpaths6')),
            '-DGXDE_ABOUT_LRELEASE=' + str(required_file(qt, 'bin/lrelease', 'bin/lrelease6', 'libexec/lrelease')),
            '-DCMAKE_CXX_FLAGS=-include arm_acle.h', '-DCMAKE_OBJCXX_FLAGS=-include arm_acle.h',
            '-DCMAKE_EXE_LINKER_FLAGS=-Wl,-headerpad_max_install_names',
            '-DCMAKE_INSTALL_PREFIX=' + str(work / 'install'), '-DCMAKE_BUILD_RPATH=' + ';'.join(libdirs),
            '-DCMAKE_INSTALL_RPATH=' + ';'.join(libdirs), '-DFETCHCONTENT_FULLY_DISCONNECTED=ON',
            '-DBUILD_TESTING=OFF', '-DGXDE_BUILD_TESTS=OFF', '-DGXDE_BUILD_COMPUTER_USE=OFF']


def stage_libraries(contents, icu, qr, run):
    """Close only actually imported third-party edges, from the declared SDKs, inside the copy."""
    frameworks = contents / 'Frameworks'
    frameworks.mkdir(exist_ok=True)
    pending = list(bundle_images(contents)); seen = set(); copied = {}
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        image = inspect(path)
        changes = []
        for ref in dict.fromkeys(image.loads):
            if ref == SYSTEM_CXX:
                changes.extend(['-change', ref, '/usr/lib/libc++.1.dylib'])
                continue
            if ref.startswith(('/usr/lib/', '/System/Library/')):
                continue
            leaf = Path(ref).name
            family = LIBRARY.fullmatch(leaf)
            if not family:
                continue
            libdir = (qr if family[1] == 'qrencode' else icu) / 'lib'
            src = required_file(libdir, leaf).resolve(strict=True)
            if not inside(src, libdir):
                raise ValueError(f'{leaf} resolves outside its declared native library prefix')
            native = inspect(src)
            if not native or native.kind != 'dylib' or not native.install_id:
                raise ValueError(f'{leaf}: not an arm64 macOS dylib with an install ID')
            canonical = Path(native.install_id).name
            if not LIBRARY.fullmatch(canonical) or LIBRARY.fullmatch(canonical)[1] != family[1]:
                raise ValueError(f'{leaf}: unexpected native install ID {native.install_id}')
            target = frameworks / canonical
            if not inside(target, frameworks):
                raise ValueError(f'{canonical}: Frameworks destination escapes the bundle')
            if not target.exists():
                shutil.copy2(src, target)
                target.chmod(target.stat().st_mode | 0o200)
                copied[canonical] = sha(src)
            pending.append(target.resolve(strict=True))
            new_ref = relative_load(path, target)
            if ref != new_ref:
                changes.extend(['-change', ref, new_ref])
        if changes:
            run(['/usr/bin/install_name_tool', *changes, path])
    return copied


def toolkit_edges(contents, toolkit, run):
    """Bind declared toolkit loads to the selected installed payload, never a basename search."""
    replacements = {}

    def bind(identity, target):
        if identity in replacements and replacements[identity] != target:
            raise ValueError('ambiguous toolkit native load identity: ' + identity)
        replacements[identity] = target

    for role in ('plugin', 'backing', 'bernese'):
        source = toolkit['paths'][role]
        target = contents / bundle_path(toolkit['roles'][role]['path'], role)
        image = inspect(source)
        bind(str(source), target)
        if image.install_id:
            bind(image.install_id, target)
        for alias in toolkit['document']['links']:
            if alias['role'] == role:
                bind(str(toolkit['root'] / alias['path']), target)
                bind('@rpath/' + Path(alias['path']).name, target)
    for path, image in bundle_images(contents).items():
        changes = []
        for ref in dict.fromkeys(image.loads):
            if ref in replacements:
                new_ref = relative_load(path, replacements[ref])
                if ref != new_ref:
                    changes += ['-change', ref, new_ref]
        if changes:
            run(['/usr/bin/install_name_tool', *changes, path])


def bundle_paths(contents, qt, run):
    """Drop SDK/build runpaths only in staged images; leave verification to an independent walk."""
    frameworks = contents / 'Frameworks'; main_dir = contents / 'MacOS'
    images = bundle_images(contents)
    for path, image in images.items():
        args = []
        if image.install_id:
            desired = ('@rpath/' + path.relative_to(frameworks).as_posix()
                       if path.is_relative_to(frameworks) else '@loader_path/' + path.name)
            if desired != image.install_id:
                args += ['-id', desired]
        for ref in dict.fromkeys(image.loads):
            if not ref.startswith('/') or ref.startswith(('/System/Library/', '/usr/lib/')):
                continue
            source = Path(ref)
            if source.is_relative_to(qt / 'lib'):
                suffix = source.relative_to(qt / 'lib')
                if not (frameworks / suffix).is_file():
                    raise ValueError(f'{path.relative_to(contents)}: Qt dependency not deployed: {ref}')
                args += ['-change', ref, '@rpath/' + suffix.as_posix()]
            elif source.is_relative_to(contents) and source.is_file():
                args += ['-change', ref, relative_load(path, source)]
        for ref in dict.fromkeys(image.rpaths):
            token, _, suffix = ref.partition('/')
            if token == '@executable_path' and image.kind != 'execute':
                continue  # The independent audit checks the actual consumer's executable context.
            anchor = {'@loader_path': path.parent, '@executable_path': path.parent}.get(token)
            if anchor is None or not inside(anchor / suffix, contents):
                args += ['-delete_rpath', ref]
        # Standalone Node helpers (e.g. ripgrep) do not load Qt and may have no header padding.
        if image.kind == 'execute' and not path.is_relative_to(contents / HOST_ROOT):
            framework_path = FRAMEWORK_RUNPATH if path == main_dir / APP else relative_load(path, frameworks)
            if framework_path not in image.rpaths:
                args += ['-add_rpath', framework_path]
        if args:
            run(['/usr/bin/install_name_tool', *args, path])
    return images


def sign_copy(bundle, images, run):
    # Sign nested code before its container. --deep is for verification, never for signing.
    containers = {bundle}
    for image in images:
        containers.update(parent for parent in image.parents if parent.is_relative_to(bundle)
                          and parent.suffix in ('.framework', '.app', '.bundle', '.xpc'))
    def sign(path):
        run(['/usr/bin/codesign', '--force', '--sign', '-', '--timestamp=none', path])
    for path in sorted(images):
        sign(path)
    for path in sorted(containers, key=lambda p: (-len(p.parts), str(p))):
        sign(path)
    run(['/usr/bin/codesign', '--verify', '--deep', '--strict', bundle])


def control_auditor(root, payload_node):
    # Neither the Node executable nor the verifier may come from the payload being admitted.
    found = shutil.which('node')
    node = Path(found).resolve(strict=True) if found else None
    if node is None or node.is_relative_to(root.resolve()) or node.samefile(payload_node):
        raise ValueError('--computer-use-only requires an external build-host Node on PATH')
    source = PLUGINS / 'scripts/runtime-manifest.mjs'
    if inside(source, root) or any((PLUGINS / name).resolve(strict=True) != PLUGINS / name
                                   for name in ('package.json', *CONTROL_SCRIPTS)):
        raise ValueError('control-only verifier must use canonical sources outside the managed payload')
    version = json.loads((PLUGINS / 'package.json').read_text(encoding='utf-8'))['dependencies']['node']
    return [node, '--input-type=module', '--eval',
            'const gate = await import(process.argv[1]);'
            'const runtime = gate.installedRuntime(process.argv[3]);'
            'if (process.versions.node !== process.argv[2] || runtime.manifest.versions.node !== process.argv[2]) '
            'throw new Error(`Control-only audit requires build and payload Node ${process.argv[2]}`);'
            'gate.requireInstalledPackages(runtime);'
            'gate.requireControlOnlyPayload(runtime);', source.as_uri(), version]


def verify_upstream(apps, run):
    if 'computerUse' in apps:
        # Chrome for Testing is linker-signed, not an independently sealed .app. Its full
        # byte/link tree is verified against the source pins before and after deployment.
        run(['/usr/bin/codesign', '--verify', '--deep', '--strict', apps['computerUse']])


def verify_chromium_images(contents, browser, images, run):
    # On an executable inside .app, codesign validates the whole bundle instead of
    # the linker's signature. A temporary hard link on the staging volume checks
    # the exact image without copying it or changing upstream code or resources.
    checked = 0
    with tempfile.TemporaryDirectory(dir=contents.parent.parent) as temp:
        standalone = Path(temp) / 'image'
        for name in images:
            path = contents / name
            if path.is_relative_to(browser):
                os.link(path, standalone)
                run(['/usr/bin/codesign', '--verify', '--strict', standalone])
                standalone.unlink()
                checked += 1
    if not checked:
        raise ValueError('no Chromium images found for signature verification')
    return checked


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for flag in ('prefix', 'qt', 'gxtk7-prefix', 'icu', 'qrencode', 'host-runtime'):
        parser.add_argument('--' + flag, required=True, type=Path)
    parser.add_argument('--notices', type=Path, help='additional redistribution notices (UTF-8 files)')
    add_profile_arguments(parser, default='complete')
    parser.add_argument('--addon-inputs', type=Path, help='pinned macOS require-builtin sources (see require_builtin.py)')
    parser.add_argument('--cmake', help='path to CMake, default: current PATH (only for a fresh build)')
    parser.add_argument('--existing-app', type=Path, help='copy an existing development bundle instead of building')
    parser.add_argument('--executable-sha256', help='required expected digest of the existing main executable')
    parser.add_argument('--qml-source', type=Path, help='QML tree to scan with macdeployqt for the existing app')
    args = parser.parse_args(argv)
    reuse = (args.existing_app, args.executable_sha256, args.qml_source)
    if any(value is not None for value in reuse) and any(value is None for value in reuse):
        parser.error('reuse requires --existing-app, --executable-sha256 and its corresponding --qml-source')
    if args.executable_sha256 and not re.fullmatch('[0-9a-fA-F]{64}', args.executable_sha256):
        parser.error('--executable-sha256 must be 64 hexadecimal digits')
    return args


def deploy(args):
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise ValueError('native arm64 macOS is required for deployment; use verify.py for a read-only audit on any host')
    qt, icu, qr = [v.resolve(strict=True) for v in (args.qt, args.icu, args.qrencode)]
    toolkit = inspect_install(args.gxtk7_prefix)
    qt_tool = required_file(qt / 'bin', 'macdeployqt')
    qtpaths = required_file(qt / 'bin', 'qtpaths', 'qtpaths6')
    required_file(qt, 'libexec/qmlimportscanner', 'bin/qmlimportscanner')
    svg = required_file(qt / 'plugins/imageformats', 'libqsvg.dylib')
    required_file(qt / 'plugins/platforms', 'libqcocoa.dylib')
    existing = args.existing_app.resolve(strict=True) if args.existing_app else None
    qml_input = (args.qml_source if existing else SOURCE / 'qml').resolve(strict=True)
    runtime = inspect_runtime(args.host_runtime, 'arm64', profile=args.profile)
    third_party = args.notices.resolve(strict=True) if args.notices else None
    if args.profile == 'computer-use-only' and not (third_party and (third_party / 'THIRD-PARTY-NOTICES.txt').is_file()):
        raise ValueError('--computer-use-only requires --notices containing THIRD-PARTY-NOTICES.txt')
    # /tmp and /var are symlinks on macOS; all catalog keys must use the same canonical parent.
    prefix = args.prefix.parent.resolve(strict=True) / args.prefix.name
    require_separate_output(prefix, (SOURCE, qt, toolkit['root'], icu, qr, existing, qml_input, runtime['root'], third_party))
    if existing and (existing.suffix != '.app' or not existing.is_dir()):
        raise ValueError('--existing-app must be a development .app directory')
    cmake = (shutil.which(args.cmake or 'cmake') if not existing else None)
    if not existing and not cmake:
        raise ValueError('CMake not found; use --cmake /absolute/path/to/cmake')
    prefix.mkdir(mode=0o700)  # Refuse an existing prefix, even if empty; never overwrite a previous package.
    result = {'status': 'failed', 'appLaunched': False, 'notarized': False, 'signing': 'not yet signed',
              'profile': args.profile,
              'source': 'existing managed developer bundle' if existing else 'native CMake Desktop install',
              'hostInputManifestSha256': sha(runtime['manifest']), 'hostVersions': runtime['metadata']['versions']}
    try:
        with tempfile.TemporaryDirectory(prefix='.stage-', dir=prefix) as tmp:
            work = Path(tmp); env = {'PATH': os.pathsep.join([str(qt/'bin'), '/usr/bin', '/bin', '/usr/sbin', '/sbin']),
                                     'LANG': 'C', 'LC_ALL': 'C'}
            if cmake:
                env['PATH'] = str(Path(cmake).parent) + os.pathsep + env['PATH']
            if os.environ.get('DEVELOPER_DIR'):
                env['DEVELOPER_DIR'] = os.environ['DEVELOPER_DIR']
            for key in ('HOME', 'TMPDIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME',
                        'CLANG_MODULE_CACHE_PATH', 'SWIFT_MODULECACHE_PATH'):
                location = work / key.lower(); location.mkdir(mode=0o700); env[key] = str(location)
            env['CFFIXED_USER_HOME'] = env['HOME']
            def run(argv):
                subprocess.run(list(map(str, argv)), cwd=work, env=env, check=True, stdout=sys.stderr)
            qt_version = subprocess.check_output([qtpaths, '--query', 'QT_VERSION'], cwd=work, env=env, text=True).strip()
            require_qt_version(qt_version, toolkit)
            result['qtVersion'] = qt_version
            if args.profile == 'computer-use-only':
                auditor = control_auditor(runtime['root'], runtime['node'])
                run([*auditor, runtime['root']])
            verify_upstream(runtime['apps'], run)
            selected_host = select_host(runtime['root'], work)
            bundle_images(selected_host)  # Reject invalid native code/links before CMake copies the payload.
            result['gxtk7InputFingerprint'] = toolkit['fingerprint']
            qml = work / 'source' / 'qml'
            result['qmlInputs'], fingerprint = snapshot_qml(qml_input, qml)
            result['qmlInputsSha256'] = fingerprint
            install = work / 'install'; install.mkdir(); app = install / (APP + '.app'); contents = app / 'Contents'
            if existing:
                check_existing_main(existing / 'Contents/MacOS' / APP, args.executable_sha256)
                run(['/usr/bin/ditto', existing, app])
            else:
                prepare_build_source(SOURCE, work)
                run(configure_args(cmake, work, qt, icu, qr, selected_host, toolkit))
                run([cmake, '--build', work/'build', '--config', 'Release', '--target', APP, '--parallel', str(os.cpu_count() or 4)])
                run([cmake, '--install', work/'build', '--prefix', install, '--config', 'Release', '--component', 'Desktop'])
            images = bundle_images(contents)  # Check staged links before invoking any mutating tools.
            main = contents / 'MacOS' / APP
            main_image = images.get(main)
            if main_image is None or main_image.kind != 'execute':
                raise ValueError('missing native arm64 main executable')
            # Pin the copied/installed main before toolkit_edges or any other Mach-O mutation.
            result['inputExecutableSha256'] = sha(main)
            if existing and result['inputExecutableSha256'] != args.executable_sha256.lower():
                raise ValueError('staged executable no longer matches input digest')
            qml_inventory = contents / 'Resources/gxde-aios/qml-inputs.json'
            qml_inventory.parent.mkdir(parents=True, exist_ok=True)
            qml_inventory.write_text(json.dumps(result['qmlInputs'], sort_keys=True) + '\n', encoding='utf-8')
            stage_toolkit_native(toolkit, contents)
            if existing:
                host = contents / HOST_ROOT
                if host.is_symlink():
                    host.unlink()
                elif host.exists():
                    shutil.rmtree(host)
                host.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(selected_host, host, symlinks=True)
                # Existing development bundles bypass CMake's Desktop notice install.
                notices = contents / 'Resources/licenses/alibaba-presets'
                notices.mkdir(parents=True, exist_ok=True)
                for name in ('LICENSE-alibaba-presets.txt', 'NOTICE-alibaba-presets-upstream.txt', 'NOTICE-alibaba-presets.txt'):
                    shutil.copy2(SOURCE.parent / 'gxde-aios-plugins/packages/workspace' / name, notices / name)
            if third_party:
                stage_notices(third_party, contents)
            staged_runtime = inspect_runtime(contents / HOST_ROOT, 'arm64', profile=args.profile)
            if sha(staged_runtime['manifest']) != result['hostInputManifestSha256']:
                raise ValueError('staged managed-host manifest does not match the selected payload')
            if args.profile == 'computer-use-only':
                _control_notices(contents, staged_runtime['apps']['computerUse'])
            # Keep selected upstream signatures out of Qt deployment, rewriting and lipo.
            for role, path in staged_runtime['apps'].items():
                path.rename(work / role)
            toolkit_edges(contents, toolkit, run)
            if args.addon_inputs:
                result['requireBuiltin'] = stage_require_builtin(contents, args.addon_inputs, run)
            # macdeployqt only includes the SVG image handler when it sees a link to QtSvg.
            # GXDE loads its SVG resources dynamically: seed the real SDK handler as an additional binary.
            svg_out = contents/'PlugIns/imageformats'/svg.name
            svg_out.parent.mkdir(parents=True, exist_ok=True)
            if not svg_out.exists():
                shutil.copy2(svg, svg_out)
            result['copiedThirdPartyInputs'] = stage_libraries(contents, icu, qr, run)
            if str(qt/'lib') not in images[main].rpaths:
                run(['/usr/bin/install_name_tool', '-add_rpath', qt/'lib', main])
            scan = work/'style-import'; scan.mkdir()
            (scan/'RuntimeStyle.qml').write_text(''.join('import ' + uri + '\n' for uri in REQUIRED_MODULES)
                                               + 'Item {}\n', encoding='utf-8')
            toolkit_binaries = [contents / bundle_path(toolkit['roles'][role]['path'], role)
                                for role in ('plugin', 'backing', 'bernese')]
            stage_icon(contents)
            set_bundle_identity(contents)
            run([qt_tool, app, '-no-strip', '-appstore-compliant', '-verbose=1',
                 '-qmldir=' + str(qml), '-qmldir=' + str(scan),
                 # Gxde is installed from its bound SDK below, not as a separately sorted Qt import.
                 '-qmlimport=' + str(qt / 'qml'),
                 *['-libpath=' + str(path) for path in toolkit['library_dirs']], '-libpath=' + str(qt / 'lib'),
                 '-libpath=' + str(icu / 'lib'), '-libpath=' + str(qr / 'lib'),
                 *['-executable=' + str(path) for path in (svg_out, *toolkit_binaries)]])
            # QML LocalStorage uses SQLite. Qt's app-store option excludes ODBC and
            # PostgreSQL but still deploys Mimer, which requires /usr/local/lib/libmimerapi.
            (contents / 'PlugIns/sqldrivers/libqsqlmimer.dylib').unlink(missing_ok=True)
            stage_toolkit_import(toolkit, contents)
            toolkit_edges(contents, toolkit, run)
            result['copiedThirdPartyInputs'].update(stage_libraries(contents, icu, qr, run))
            # W9's Qt SDK is universal but its non-Qt libraries are arm64. Ship only the slice we audit.
            for path, image in bundle_images(contents).items():
                if len(image.architectures) > 1:
                    with tempfile.TemporaryDirectory(dir=path.parent) as thin:
                        target = Path(thin)/path.name
                        run(['/usr/bin/lipo', path, '-thin', 'arm64', '-output', target])
                        shutil.copymode(path, target); os.replace(target, path)
            images = bundle_paths(contents, qt, run)
            # Sign only the images we deployed. Restore the sealed applications as resources
            # before signing the parent so its resource envelope covers every original byte.
            for role, path in staged_runtime['apps'].items():
                (work / role).rename(path)
            sign_copy(app, images, run)
            result['signing'] = 'ad hoc (-), verified locally; no Developer ID or notarization'
            # Relocate under a different parent before checking. Publish the whole bundle only after the audit.
            relocated = work/'relocated package'/'GXDE AIOS moved.app'; relocated.parent.mkdir(); app.rename(relocated)
            result['audit'] = verify(relocated, profile=args.profile)
            if args.profile == 'computer-use-only':
                run([*auditor, relocated / 'Contents' / HOST_ROOT])
                result['controlOnlyVerifierSha256'] = sha(PLUGINS / 'scripts/runtime-manifest.mjs')
            apps = result['audit']['managedHost']['applications']
            verify_upstream({role: relocated / 'Contents' / path for role, path in apps.items()}, run)
            if 'computerUse' in apps:
                result['computerUseSignatureVerified'] = True
            if 'chromium' in apps:
                result['chromiumImageSignaturesVerified'] = verify_chromium_images(
                    relocated / 'Contents', relocated / 'Contents' / apps['chromium'],
                    result['audit']['machO']['images'], run)
            run(['/usr/bin/codesign', '--verify', '--deep', '--strict', relocated])
            result['signatureVerifiedAfterRelocation'] = True
            if args.addon_inputs:
                result['requireBuiltin']['signedSha256'] = sha(relocated / 'Contents' / HOST_ROOT / BINARY)
            result['executableSha256'] = sha(relocated/'Contents/MacOS'/APP)
            relocated.rename(prefix/app.name); result.update(status='passed', bundle=app.name)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, plistlib.InvalidFileException) as error:
        result['error'] = str(error)
        raise
    finally:
        (prefix/'deployment.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(prefix / result['bundle'])


if __name__ == '__main__':
    os.umask(0o077)
    try:
        deploy(arguments())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, plistlib.InvalidFileException) as error:
        sys.exit('macOS deployment: ' + str(error))
