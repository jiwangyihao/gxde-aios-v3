#!/usr/bin/env python3
"""Stage and statically verify a standalone GXDE Qt desktop .app on an authorized arm64 Mac.

Fresh build (explicit native SDK/dependency prefixes; PREFIX must not exist):
  python3 -B deploy.py --prefix PREFIX --qt QT --icu ICU --qrencode QR --host-runtime PAYLOAD
Reuse a build from this entry without modifying it (pin its trusted executable digest):
  python3 -B deploy.py --prefix PREFIX --qt QT --icu ICU --qrencode QR --host-runtime PAYLOAD \
      --existing-app INPUT.app --executable-sha256 HEX --qml-source MATCHING_CHECKOUT/qml
The main executable must contain the QML fingerprint and managed-host build marker. All
relative QML names and contents must match; old unmanaged binaries require a fresh build.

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
from macho import HOST_MARKER, HOST_SECTION, QML_SECTION, bundle_images, inspect
from verify import APP, HOST_ROOT, inspect_runtime, verify
from qt_layout import REQUIRED_MODULES


SOURCE = Path(__file__).resolve().parents[2]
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


def prepare_build_source(source, work, fingerprint):
    # CMake and macdeployqt use the same private qml/. The rest of the checkout stays read-only.
    view = work / 'source'
    for entry in source.iterdir():
        if entry.name not in ('qml', 'CMakeLists.txt'):
            (view / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())
    build = work / 'build'
    build.mkdir()
    marker = build / 'gxde-qml-v1.bin'
    marker.write_bytes(bytes.fromhex(fingerprint))
    host_marker = build / 'gxde-host-v1.bin'
    host_marker.write_bytes(HOST_MARKER)
    # Link the root Desktop target only. The relative input also works in paths with spaces or commas.
    project = view / 'CMakeLists.txt'
    project.write_bytes((source / project.name).read_bytes())
    with project.open('a', encoding='utf-8') as stream:
        stream.write('\nif(NOT GXDE_DSH_MANAGED_RUNTIME\n'
                     '   OR NOT GXDE_DSH_RUNTIME_PLATFORM STREQUAL "darwin"\n'
                     '   OR NOT GXDE_DSH_RUNTIME_RELATIVE_DIR STREQUAL "../Resources/gxde-aios/host")\n'
                     '  message(FATAL_ERROR "macOS deployment requires the bundle-local managed host configuration")\n'
                     'endif()\n')
        stream.write(f'target_link_options({APP} PRIVATE '
                     f'"LINKER:-sectcreate,__TEXT,{QML_SECTION},{marker.name}" '
                     f'"LINKER:-sectcreate,__TEXT,{HOST_SECTION},{host_marker.name}")\n')


def require_qml_binding(image, fingerprint):
    if image is None or image.kind != 'execute':
        raise ValueError('missing native arm64 main executable')
    if not image.qml_fingerprint:
        raise ValueError('main executable has no build-time QML fingerprint; use a fresh build')
    if image.qml_fingerprint != fingerprint:
        raise ValueError('QML inputs do not match the executable build-time fingerprint; use a fresh build')

def require_managed_binding(image):
    if image is None or image.kind != 'execute' or not image.managed_host:
        raise ValueError('main executable has no managed-host build binding; use a fresh build')



def check_existing_main(main, expected_sha, fingerprint):
    if sha(main) != expected_sha.lower():
        raise ValueError('existing app main executable SHA-256 does not match the expected input')
    image = inspect(main)
    require_qml_binding(image, fingerprint)
    require_managed_binding(image)


def configure_args(cmake, work, qt, icu, qr, runtime):
    # Temporary discovery rpaths are confined to staging and removed before verification.
    libdirs = [str(prefix / 'lib') for prefix in (qt, icu, qr)] + ['/usr/lib']
    return [cmake, '-S', work / 'source', '-B', work / 'build', '-G', 'Unix Makefiles',
            '-DGXDE_PLATFORM_SOURCE_DIR=' + str(SOURCE.parent / 'gxde-aios-platform'),
            '-DGXDE_CONTRACTS_DIR=' + str(SOURCE.parent / 'contracts'),
            '-DGXDE_DSH_RUNTIME_DIR=' + str(runtime),
            '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_OSX_ARCHITECTURES=arm64',
            '-DCMAKE_PREFIX_PATH=' + ';'.join(map(str, (qt, icu, qr))), '-DICU_ROOT=' + str(icu),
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
        framework_path = FRAMEWORK_RUNPATH if path == main_dir / APP else relative_load(path, frameworks)
        if image.kind == 'execute' and framework_path not in image.rpaths:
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


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for flag in ('prefix', 'qt', 'icu', 'qrencode', 'host-runtime'):
        parser.add_argument('--' + flag, required=True, type=Path)
    parser.add_argument('--cmake', help='path to CMake, default: current PATH (only for a fresh build)')
    parser.add_argument('--existing-app', type=Path, help='copy an existing development bundle instead of building')
    parser.add_argument('--executable-sha256', help='required expected digest of the existing main executable')
    parser.add_argument('--qml-source', type=Path, help='QML tree to compare to the fingerprint linked into the existing main')
    args = parser.parse_args()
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
    qt_tool = required_file(qt / 'bin', 'macdeployqt')
    qtpaths = required_file(qt / 'bin', 'qtpaths', 'qtpaths6')
    required_file(qt, 'libexec/qmlimportscanner', 'bin/qmlimportscanner')
    svg = required_file(qt / 'plugins/imageformats', 'libqsvg.dylib')
    required_file(qt / 'plugins/platforms', 'libqcocoa.dylib')
    existing = args.existing_app.resolve(strict=True) if args.existing_app else None
    qml_input = (args.qml_source if existing else SOURCE / 'qml').resolve(strict=True)
    runtime = inspect_runtime(args.host_runtime, 'arm64')
    bundle_images(runtime['root'])  # Reject invalid native code/links before CMake copies the payload.
    # /tmp and /var are symlinks on macOS; all catalog keys must use the same canonical parent.
    prefix = args.prefix.parent.resolve(strict=True) / args.prefix.name
    for input_dir in (SOURCE, qt, icu, qr, existing, qml_input, runtime['root']):
        if input_dir and inside(prefix, input_dir):
            raise ValueError('use a new output prefix outside the source and all SDK/input directories')
    if existing and (existing.suffix != '.app' or not existing.is_dir()):
        raise ValueError('--existing-app must be a development .app directory')
    cmake = (shutil.which(args.cmake or 'cmake') if not existing else None)
    if not existing and not cmake:
        raise ValueError('CMake not found; use --cmake /absolute/path/to/cmake')
    prefix.mkdir(mode=0o700)  # Refuse an existing prefix, even if empty; never overwrite a previous package.
    result = {'status': 'failed', 'appLaunched': False, 'notarized': False, 'signing': 'not yet signed',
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
            if not re.fullmatch(r'6\.10\.\d+', qt_version):
                raise ValueError('expected Qt 6.10.x, got ' + qt_version)
            result['qtVersion'] = qt_version
            qml = work / 'source' / 'qml'
            result['qmlInputs'], fingerprint = snapshot_qml(qml_input, qml)
            result['qmlInputsSha256'] = fingerprint
            install = work / 'install'; install.mkdir(); app = install / (APP + '.app'); contents = app / 'Contents'
            if existing:
                check_existing_main(existing / 'Contents/MacOS' / APP, args.executable_sha256, fingerprint)
                run(['/usr/bin/ditto', existing, app])
            else:
                prepare_build_source(SOURCE, work, fingerprint)
                run(configure_args(cmake, work, qt, icu, qr, runtime['root']))
                run([cmake, '--build', work/'build', '--config', 'Release', '--target', APP, '--parallel', '2'])
                run([cmake, '--install', work/'build', '--prefix', install, '--config', 'Release', '--component', 'Desktop'])
            images = bundle_images(contents)  # Check staged links before invoking any mutating tools.
            main = contents / 'MacOS' / APP
            require_qml_binding(images.get(main), fingerprint)
            require_managed_binding(images.get(main))
            if existing:
                host = contents / HOST_ROOT
                if host.is_symlink():
                    host.unlink()
                elif host.exists():
                    shutil.rmtree(host)
                host.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(runtime['root'], host, symlinks=True)
            staged_runtime = inspect_runtime(contents / HOST_ROOT, 'arm64')
            if sha(staged_runtime['manifest']) != result['hostInputManifestSha256']:
                raise ValueError('staged managed-host manifest does not match the selected payload')
            result['inputExecutableSha256'] = sha(main)
            if existing and result['inputExecutableSha256'] != args.executable_sha256.lower():
                raise ValueError('staged executable no longer matches input digest')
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
            run([qt_tool, app, '-no-strip', '-verbose=1', '-qmldir=' + str(qml), '-qmldir=' + str(scan),
                 '-qmlimport=' + str(qt/'qml'), '-libpath=' + str(qt/'lib'), '-libpath=' + str(icu/'lib'),
                 '-libpath=' + str(qr/'lib'), '-executable=' + str(svg_out)])
            result['copiedThirdPartyInputs'].update(stage_libraries(contents, icu, qr, run))
            # W9's Qt SDK is universal but its non-Qt libraries are arm64. Ship only the slice we audit.
            for path, image in bundle_images(contents).items():
                if len(image.architectures) > 1:
                    with tempfile.TemporaryDirectory(dir=path.parent) as thin:
                        target = Path(thin)/path.name
                        run(['/usr/bin/lipo', path, '-thin', 'arm64', '-output', target])
                        shutil.copymode(path, target); os.replace(target, path)
            images = bundle_paths(contents, qt, run)
            sign_copy(app, images, run)
            result['signing'] = 'ad hoc (-), verified locally; no Developer ID or notarization'
            # Relocate under a different parent before checking. Publish the whole bundle only after the audit.
            relocated = work/'relocated package'/'GXDE AIOS moved.app'; relocated.parent.mkdir(); app.rename(relocated)
            result['audit'] = verify(relocated)
            require_qml_binding(inspect(relocated / 'Contents/MacOS' / APP), fingerprint)
            run(['/usr/bin/codesign', '--verify', '--deep', '--strict', relocated])
            result['signatureVerifiedAfterRelocation'] = True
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
