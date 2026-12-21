#!/usr/bin/env python3
"""Build a local Debian package from the existing CMake Desktop component.

No package is installed into the host. No Qt/DSH runtime is downloaded or invented.
Use a new output directory and a private build directory outside the source checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from dependencies import analyze, external_computer_use, preflight_gxtk7
from host_profile import BROWSER_PROFILES, COMPUTER_PROFILES, RELEASE_PROFILES, check_host
from verify import APP, MIN_QT, digest, inspect_payload, verify_package, require_chromium_notices
from portal_media import HOST_PATH, inspect_media

SOURCE = Path(__file__).resolve().parents[2]
DEFAULT_MAINTAINER = 'Local Build <local-build@example.invalid>'
PROJECT_MAINTAINER = 'GXDE AIOS contributors <jiwangyihao@users.noreply.github.com>'


def one_line(value, label):
    if not value or any(ch in value for ch in ('\n', '\r', '\0')):
        raise ValueError(label + ' must be a nonempty single line')
    return value


def validate_identity(version, maintainer):
    one_line(version, 'version')
    one_line(maintainer, 'maintainer')
    if not re.fullmatch(r'[^<>]+ <[^<>\s@]+@[^<>\s@]+>', maintainer):
        raise ValueError('maintainer must be an explicitly authorized Name <email>, or the local-build default')
    subprocess.run(['dpkg', '--validate-version', version], check=True)


def cache_values(path):
    values = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.startswith(('#', '//')) or '=' not in line:
            continue
        key, value = line.split('=', 1)
        values[key.split(':', 1)[0]] = value
    return values


def validate_cache(build, toolkit, *, external_helper=False):
    cache = cache_values(build / 'CMakeCache.txt')
    if Path(cache.get('CMAKE_HOME_DIRECTORY', '')).resolve() != SOURCE:
        raise ValueError('build directory belongs to another source tree')
    for key, value in {'CMAKE_BUILD_TYPE': 'Release', 'CMAKE_INSTALL_PREFIX': '/usr',
                       'CMAKE_INSTALL_BINDIR': 'bin', 'CMAKE_INSTALL_DATADIR': 'share',
                       'GXDE_BUILD_COMPUTER_USE': 'OFF' if external_helper else 'ON',
                       'CMAKE_INSTALL_LIBEXECDIR': 'libexec'}.items():
        if cache.get(key) != value:
            raise ValueError('Debian Desktop staging requires ' + key + '=' + value)
    if cache.get('GXDE_GXTK7_QML_ROOT') != toolkit['qml_root']:
        raise ValueError('build GXDE_GXTK7_QML_ROOT does not match the package-owned native module root')
    return cache


def parallel_jobs():
    return str(max(1, os.cpu_count() or 1))


def environment(work):
    jobs = parallel_jobs()
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'CMAKE_BUILD_PARALLEL_LEVEL': jobs, 'CMAKE_AUTOGEN_PARALLEL': jobs,
           'DPKG_DEB_THREADS_MAX': jobs,
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_TERMINAL_PROMPT': '0',
           'PYTHONDONTWRITEBYTECODE': '1', 'OTEL_SDK_DISABLED': 'true', 'CI': 'true'}
    for key in ('HOME', 'TMPDIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME',
                'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR', 'CCACHE_DIR'):
        folder = work / key.lower(); folder.mkdir(mode=0o700)
        env[key] = str(folder)
    env['M9_TEST_HOME'] = env['HOME']
    epoch = os.environ.get('SOURCE_DATE_EPOCH')
    if epoch is not None and not epoch.isdecimal():
        raise ValueError('SOURCE_DATE_EPOCH must be an integer timestamp')
    env['SOURCE_DATE_EPOCH'] = epoch or str(int(time.time()))
    return env


def write_documentation(stage, dependencies, *, profile=None):
    doc = stage / 'usr/share/doc' / APP
    doc.mkdir(parents=True, exist_ok=True)
    for path in (stage / 'usr/share/doc', doc):
        path.chmod(0o755)
    target = dependencies['target']
    project_release = profile in RELEASE_PROFILES
    if project_release:
        text = ('GXDE AIOS desktop — independent project release, not an official OS package.\n\n'
                'Chat, Portal and Todo use system Qt and GXTK7. Install their dependencies with APT.\n'
                'The managed Node/DSH host is in /usr/libexec/gxde-aios/host; start the local engine\n'
                'from desktop settings. Installation does not start the host or enable autostart.\n')
        text += ('Browser Use uses only the matching packaged Chromium.\n' if profile in BROWSER_PROFILES else
                 'Browser Use is unavailable. A system browser cannot enable it.\n')
        if profile in COMPUTER_PROFILES:
            text += ('Computer Use requires the exact gxde-computer-use version in Depends.\n'
                     'Install both packages in the same APT transaction. The separate package owns the\n'
                     'helper and safety center; installation grants no access.\n'
                     'apt remove gxde-aios-desktop removes the desktop and its host, not the independently\n'
                     'installed helper. Remove gxde-computer-use separately only when no longer needed.\n')
        else:
            text += 'Computer Use is unavailable. Installing a separate helper cannot enable it.\n'
    elif profile == 'slim':
        text = ('GXDE AIOS desktop — slim managed Host, without Browser Use or Computer Use.\n'
                'Installing a system browser or separate helper does not enable these capabilities.\n')
    else:
        text = ('GXDE AIOS desktop — local Debian build\n\n'
                'This is a local verification artifact, not an official GXDE or distribution release.\n'
                'Only the existing CMake Desktop component is packaged: Chat, Portal and Todo entries/icons.\n'
                'No host installer, runtime downloader, autostart action or maintainer script is added.\n'
                'DSH must be connected/configured through its existing supported entry; an explicitly prepared\n'
                'CMake managed payload is reused only if the supplied build already configured one.\n'
                'An opt-in ordinary-user GXDE K9 task is included; installation does not enable it or start K9.\n'
                'Extraction and private-window startup are not proof of a clean native package-install transaction.\n')
    if profile:
        text += ('Normal startup needs neither capability. Available capabilities require explicit selection.\n'
                 'Explicit Host requests for missing or inconsistent components fail.\n')
    text += ('Build environment: ' + target['id'] + ' ' + target['version_id'] + '.\n'
             'Qt runtime minimum: ' + MIN_QT + '; the binary control Depends field is authoritative.\n'
             'Older stock Qt does not satisfy this package. Availability in other releases or repositories is not implied.\n')
    (doc / 'README.Debian').write_text(text, encoding='utf-8')
    control_notice = ''
    if profile in COMPUTER_PROFILES:
        control_notice = (
            '\nLinux Computer Use: https://github.com/jiwangyihao/dsh-computer-use-gxde\n'
            'The original provider and helper are covered by the Mozilla Public License 2.0.\n'
            'Provider source: workspace/gxde-aios-platform/provider in the matching desktop source archive.\n'
            'The separate helper package supplies /usr/share/doc/gxde-computer-use/LICENSE,\n'
            'NOTICE.md and source.tar.gz (corresponding Linux helper source).\n')
    browser_notice = ''
    if profile in BROWSER_PROFILES:
        browser_notice = '\n' + Path(__file__).with_name('NOTICE-chromium-rust.txt').read_text(encoding='utf-8')
    if profile == 'full':
        recipe = Path(__file__).with_name('chromium-source.sh')
        shutil.copyfile(recipe, doc / recipe.name)
        browser_notice += (
            '\nChromium and shared FFmpeg corresponding source (Linux x64):\n'
            'In an empty writable directory as a regular user, run:\n'
            '  bash /usr/share/doc/gxde-aios-desktop/chromium-source.sh\n'
            'The recipe includes the public archive URL, hashes, offline option and build instructions.\n')
        browser_notice += '\n' + Path(__file__).with_name('NOTICE-chrome-link.txt').read_text(encoding='utf-8')
    (doc / 'copyright').write_text(
        ('Project release' if project_release else 'Local build') + ' provenance notice; not a new license grant.\n'
        'Source: https://github.com/jiwangyihao/gxde-aios-v3\n'
        'Copyright and licensing remain those stated in the source and third-party notices.\n'
        'No OS distribution endorsement is implied.\n'
        'Shared system libraries are not copied; their licenses are supplied by their respective packages.\n'
        + control_notice + browser_notice, encoding='utf-8')
    for path in doc.iterdir():
        if path.is_file():
            path.chmod(0o644)


def write_control(stage, version, maintainer, dependencies, *, profile=None):
    control = stage / 'DEBIAN'; control.mkdir(mode=0o755); control.chmod(0o755)
    target = dependencies['target']
    depends = one_line(dependencies['depends'], 'Depends')
    architecture = one_line(dependencies['architecture'], 'Architecture')
    target_name = one_line(target['id'] + ':' + target['version_id'], 'target system')
    size = sum(path.stat().st_size for path in stage.rglob('*')
               if path.is_file() and not path.is_symlink() and not path.is_relative_to(control))
    description = 'GXDE AIOS native desktop with Chat, Portal and Todo entries\n'
    if profile in RELEASE_PROFILES:
        description += (' Independent project release using system Qt and GXTK7.\n'
                        ' Includes the Node/DSH host in /usr/libexec/gxde-aios/host.\n')
        description += ' Includes managed Chromium.\n' if profile in BROWSER_PROFILES else ' No Browser Use.\n'
        description += (' The helper and safety center are provided separately by gxde-computer-use.'
                        if profile in COMPUTER_PROFILES else ' No Computer Use.')
    elif profile == 'slim':
        description += ' Slim managed Host without Browser Use or Computer Use.'
    else:
        description += (' Local build using system Qt libraries and QML modules.\n'
                        ' Optional local speech uses eSpeak NG, or FFplay with the Flite filter.\n'
                        ' Not an official distribution package or a bundled DSH installer.')
    fields = [('Package', APP), ('Version', version), ('Section', 'utils'), ('Priority', 'optional'),
              ('Architecture', architecture), ('Maintainer', maintainer), ('Depends', depends),
              ('Recommends', 'espeak-ng'), ('Suggests', 'ffmpeg'),
              ('Installed-Size', str((size + 1023) // 1024)),
              ('Homepage', 'https://github.com/jiwangyihao/gxde-aios-v3'),
              ('X-GXDE-Target-System', target_name), ('X-GXDE-Minimum-Qt', MIN_QT),
              ('Description', description)]
    if profile:
        fields.append(('X-GXDE-Host-Profile', profile))
        if profile in RELEASE_PROFILES:
            fields.append(('X-GXDE-Portal-Media', '1'))
        if profile in COMPUTER_PROFILES:
            fields.append(('X-GXDE-Computer-Use-SHA256', dependencies['helper_binding']['helperSha256']))
    elif not external_computer_use(depends):
        fields.append(('Conflicts', 'gxde-computer-use'))
    (control / 'control').write_text(''.join(key + ': ' + value + '\n' for key, value in fields), encoding='utf-8')
    sums = []
    for path in sorted(stage.rglob('*')):
        if path.is_file() and not path.is_symlink() and not path.is_relative_to(control):
            sums.append(digest(path, 'md5') + '  ' + path.relative_to(stage).as_posix())
    (control / 'md5sums').write_text('\n'.join(sums) + '\n', encoding='utf-8')
    for path in control.iterdir():
        path.chmod(0o644)


def build_package(args):
    if sys.platform != 'linux':
        raise ValueError('Linux and the target Debian-family system package database are required')
    profile = args.profile
    release = profile in RELEASE_PROFILES
    option = '--project-release' if profile == 'full' else '--' + profile if profile else None
    if profile and args.dsh_runtime_dir is None:
        raise ValueError(option + ' requires --dsh-runtime-dir')
    if release and args.portal_media_dir is None:
        raise ValueError(option + ' requires --portal-media-dir')
    if profile and profile not in COMPUTER_PROFILES and args.external_computer_use:
        raise ValueError(option + ' cannot be combined with --external-computer-use')
    notices = args.chromium_notices_dir
    if profile == 'full':
        prepared = args.dsh_runtime_dir / 'notices/chromium'
        if notices is not None and os.path.lexists(prepared):
            raise ValueError('supply Chromium notices either in the Host or via --chromium-notices-dir, not both')
        require_chromium_notices(notices or prepared)
    elif notices is not None:
        raise ValueError('--chromium-notices-dir requires --project-release')
    binding = check_host(args.dsh_runtime_dir, profile, build_node=args.build_node) if profile else None
    if args.portal_media_dir is not None:
        if args.dsh_runtime_dir is None:
            raise ValueError('--portal-media-dir requires --dsh-runtime-dir')
        inspect_media(args.portal_media_dir, args.dsh_runtime_dir, required=True)
    maintainer = args.maintainer if args.maintainer is not None else (PROJECT_MAINTAINER if release else DEFAULT_MAINTAINER)
    validate_identity(args.version, maintainer)
    output = args.output.parent.resolve(strict=True) / args.output.name
    build = args.build_dir.resolve()
    if output.is_relative_to(SOURCE) or build.is_relative_to(SOURCE) or output == build:
        raise ValueError('use private output/build directories outside the source checkout')
    if output.exists() or output.is_symlink():
        raise ValueError('output directory must be new; nothing was replaced')
    if build.exists() and (not build.is_dir() or not (build / 'CMakeCache.txt').is_file()):
        raise ValueError('existing build directory must be a configured CMake tree')
    output.mkdir(mode=0o700)
    checks = output / 'checks'; checks.mkdir(mode=0o700)
    report = {'schema': 'gxde.linux.deb-build.v1', 'status': 'failed', 'source': str(SOURCE),
              'build': str(build), 'version': args.version, 'maintainer': maintainer, 'projectRelease': release,
              'hostProfile': profile,
              'officialDistribution': False, 'installationPerformed': False,
              'applicationStarted': False, 'uploaded': False, 'commands': []}
    try:
        toolkit = report['gxtk7Preflight'] = preflight_gxtk7()
        with tempfile.TemporaryDirectory(prefix='.stage-', dir=output) as temporary:
            work = Path(temporary); env = environment(work)
            def command(name, argv, extra=None, *, umask=-1):
                argv = list(map(str, argv))
                (checks / (name + '.command.json')).write_text(json.dumps(argv, ensure_ascii=False, indent=2) + '\n')
                with (checks / (name + '.log')).open('wb') as stream:
                    result = subprocess.run(argv, cwd=work, env={**env, **(extra or {})}, umask=umask,
                                            stdout=stream, stderr=subprocess.STDOUT)
                (checks / (name + '.exit')).write_text(str(result.returncode) + '\n')
                report['commands'].append({'name': name, 'argv': argv, 'exitCode': result.returncode,
                                           'log': 'checks/' + name + '.log'})
                if result.returncode:
                    raise ValueError(name + ' failed; inspect ' + str(checks / (name + '.log')))
            jobs = parallel_jobs()
            dsh_runtime = args.dsh_runtime_dir
            external = binding is not None or args.external_computer_use
            omit_helper = external or profile is not None
            if not (build / 'CMakeCache.txt').exists():
                configure = ['cmake', '-S', SOURCE, '-B', build, '-G', 'Ninja',
                             '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_INSTALL_PREFIX=/usr',
                             '-DCMAKE_INSTALL_BINDIR=bin', '-DCMAKE_INSTALL_DATADIR=share',
                             '-DCMAKE_INSTALL_LIBEXECDIR=libexec', '-DBUILD_TESTING=OFF',
                             '-DGXDE_BUILD_COMPUTER_USE=' + ('OFF' if omit_helper else 'ON'),
                             '-DCMAKE_AUTOGEN_PARALLEL=' + jobs,
                             '-DGXDE_GXTK7_QML_ROOT=' + toolkit['qml_root'],
                             '-DCMAKE_PREFIX_PATH=' + toolkit['bernese_prefix']]
                if dsh_runtime is not None:
                    configure.append('-DGXDE_DSH_RUNTIME_DIR=' + str(dsh_runtime.resolve(strict=True)))
                if args.portal_media_dir is not None:
                    configure.append('-DGXDE_PORTAL_MEDIA_RUNTIME_DIR=' + str(args.portal_media_dir.resolve(strict=True)))
                if args.build_node is not None:
                    configure.append('-DGXDE_BUILD_NODE=' + str(args.build_node.resolve(strict=True)))
                command('configure', configure)
            cache = validate_cache(build, toolkit, external_helper=omit_helper)
            if args.build_node is not None and cache.get('GXDE_BUILD_NODE') != str(args.build_node.resolve(strict=True)):
                raise ValueError('build GXDE_BUILD_NODE does not match --build-node')
            if dsh_runtime is not None:
                expected_host = dsh_runtime.resolve(strict=True)
                configured_host = cache.get('GXDE_DSH_RUNTIME_DIR', '')
                if not configured_host or Path(configured_host).resolve() != expected_host:
                    raise ValueError('build GXDE_DSH_RUNTIME_DIR does not match --dsh-runtime-dir')
            configured_media = cache.get('GXDE_PORTAL_MEDIA_RUNTIME_DIR', '')
            if args.portal_media_dir is not None:
                if not configured_media or Path(configured_media).resolve() != args.portal_media_dir.resolve(strict=True):
                    raise ValueError('build GXDE_PORTAL_MEDIA_RUNTIME_DIR does not match --portal-media-dir')
            report['managedRuntimeConfigured'] = bool(cache.get('GXDE_DSH_RUNTIME_DIR'))
            command('build', ['cmake', '--build', build, '--config', 'Release', '--target', APP, '--parallel', jobs])
            stage = work / 'payload'; stage.mkdir(mode=0o755); stage.chmod(0o755)
            # Implicit parent directories in the installed tree must be traversable by desktop users.
            command('install-desktop', ['cmake', '--install', build, '--prefix', '/usr', '--config', 'Release',
                    '--component', 'Desktop'], {'DESTDIR': str(stage)}, umask=0o022)
            if configured_media:
                command('install-portal-media', ['cmake', '--install', build, '--prefix', '/usr', '--config', 'Release',
                        '--component', 'PortalMedia'], {'DESTDIR': str(stage)}, umask=0o022)
            if notices is not None:
                parent = stage / HOST_PATH / 'notices'
                if parent.resolve() != parent:
                    raise ValueError('linked Host notices directory')
                parent.mkdir(exist_ok=True)
                parent.chmod(0o755)
                destination = parent / 'chromium'
                shutil.copytree(notices, destination, symlinks=True)
                destination.chmod(0o755)
                for path in destination.rglob('*'):
                    if path.is_symlink():
                        raise ValueError('linked Chromium notice: ' + str(path))
                    path.chmod(0o755 if path.is_dir() else 0o644)
            staged = inspect_payload(stage, external_helper=external, profile=profile)
            if profile and not (staged['managedHost'] and staged['managedHost']['cliPresent']):
                raise ValueError('managed package requires the Host and gxde-aios-cli')
            audit = output / 'dependency-audit'; audit.mkdir(mode=0o700)
            dependencies = analyze(stage, SOURCE / 'qml', audit, external_helper=external, helper_binding=binding)
            if dependencies['architecture'] != staged['architecture']:
                raise ValueError('system package architecture does not match the staged application')
            target = dependencies['target']['id'] + ':' + dependencies['target']['version_id']
            if args.expect_system and args.expect_system != target:
                raise ValueError('native build system is ' + target + ', not requested ' + args.expect_system)
            report['dependencies'] = dependencies
            write_documentation(stage, dependencies, profile=profile)
            write_control(stage, args.version, maintainer, dependencies, profile=profile)
            name = APP + '_' + args.version + '_' + dependencies['architecture'] + '.deb'
            candidate = work / name
            command('dpkg-deb', ['dpkg-deb', '--root-owner-group', '--uniform-compression', '-Zzstd',
                                 '--build', stage, candidate])
            verified = verify_package(candidate, work / 'extracted check', build_node=args.build_node)
            for key in ('elf', 'nativeHelper', 'desktopEntries', 'safetyEntry', 'managedHost', 'portalMedia'):
                if verified['payload'][key] != staged[key]:
                    raise ValueError('packaged payload differs from CMake Desktop staging: ' + key)
            destination = output / name
            candidate.rename(destination)
            report['package'] = {**verified['package'], 'path': str(destination)}
            report['payload'] = verified['payload']
            report['verification'] = {'archiveMembers': verified['archiveMembers'],
                                      'temporaryExtractionMatchedStage': True,
                                      'installationPerformed': False, 'applicationStarted': False}
            report['status'] = 'passed'
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        report['error'] = str(error)
        raise
    finally:
        (output / 'package-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--build-dir', required=True, type=Path, help='new or matching private Release build directory')
    parser.add_argument('--output', required=True, type=Path, help='new directory for the deb and retained checks')
    parser.add_argument('--version', required=True, help='Debian version; use an explicitly local suffix for evaluation builds')
    parser.add_argument('--maintainer', help='authorized identity; defaults to the local or project build identity')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--project-release', '--complete', dest='profile', action='store_const', const='full',
                       help='require managed Chromium and the exact independently packaged computer-use helper')
    modes.add_argument('--computer-use-only', dest='profile', action='store_const', const='computer-use-only',
                       help='require the bound independent helper and Linux provider, without managed Chromium')
    modes.add_argument('--browser-use-only', dest='profile', action='store_const', const='browser-use-only',
                       help='require managed Chromium, without a computer-use provider or helper dependency')
    modes.add_argument('--slim', dest='profile', action='store_const', const='slim',
                       help='require a managed Host prepared without Browser Use and Computer Use; omit the helper')
    parser.add_argument('--expect-system', help='optional native-system assertion such as ubuntu:26.04; not a cross-build label')
    parser.add_argument('--dsh-runtime-dir', type=Path, help='optional prepared managed DSH runtime payload directory')
    parser.add_argument('--build-node', type=Path, help='trusted build Node 24 for CMake and offline Host checks')
    parser.add_argument('--chromium-notices-dir', type=Path,
                        help='full release Chromium notices root if not already in Host notices/chromium')
    parser.add_argument('--portal-media-dir', type=Path, help='prepared PortalMedia capsule; required for project releases')
    parser.add_argument('--external-computer-use', action='store_true',
                        help='depend on the installed gxde-computer-use package instead of shipping its files')
    args = parser.parse_args()
    try:
        report = build_package(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('Linux Debian packaging: ' + str(error), file=sys.stderr)
        return 1
    print(json.dumps({'status': 'passed', 'package': report['package'],
                      'report': str(args.output / 'package-report.json'), 'installationPerformed': False}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(main())
