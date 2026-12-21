#!/usr/bin/env python3
"""Inspect/extract a local GXDE Debian package without installing it."""
from __future__ import annotations

import argparse
import configparser
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shlex
import stat
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
from dependencies import (COMPUTER_USE_PACKAGE, external_computer_use, inspect_elf,
                          require_gxtk7_depends, require_managed_relations, require_portal_media_depends)
from host_profile import (BROWSER_PROFILES, COMPUTER_PROFILES, FOREIGN_PROVIDERS, HOST_PROFILES,
                          PROVIDER_NAME, RELEASE_PROFILES, check_host)
from portal_media import HOST_PATH, inspect_stage

APP = 'gxde-aios-desktop'
ENTRIES = {'chat': ('gxde-aios-desktop.desktop', 'gxde-aios-desktop'),
           'portal': ('gxde-aios-portal.desktop', 'gxde-aios-portal'),
           'todo': ('gxde-aios-todo.desktop', 'gxde-aios-todo')}
NATIVE_HELPER = COMPUTER_USE_PACKAGE
SAFETY_ENTRY = NATIVE_HELPER + '-safety.desktop'
MIN_QT = '6.8.2'


def digest(path, algorithm='sha256'):
    value = hashlib.new(algorithm)
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def run(args):
    return subprocess.check_output(list(map(str, args)), text=True,
                                   env={**os.environ, 'LC_ALL': 'C.UTF-8'})


def local_file(root, relative):
    path = root / relative
    try:
        actual = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError('missing package file: ' + relative) from error
    if not actual.is_relative_to(root) or not actual.is_file():
        raise ValueError('package file leaves its extraction root: ' + relative)
    return path


def desktop_entry(path, mode):
    config = configparser.ConfigParser(interpolation=None, strict=True)
    config.optionxform = str
    config.read_string(path.read_text(encoding='utf-8'))
    sections = config.sections()
    if not sections or sections[0] != 'Desktop Entry':
        raise ValueError('expected Desktop Entry section: ' + path.name)
    entry = config['Desktop Entry']
    declared_actions = [item for item in entry.get('Actions', '').split(';') if item]
    for section in sections[1:]:
        prefix = 'Desktop Action '
        if not section.startswith(prefix) or section[len(prefix):] not in declared_actions:
            raise ValueError('unexpected desktop section: ' + path.name + ': ' + section)
        action = config[section]
        argv = shlex.split(action.get('Exec', ''))
        if not action.get('Name') or len(argv) < 2 or argv[0] != APP or not argv[1].startswith('--'):
            raise ValueError('unexpected formal desktop action: ' + path.name + ': ' + section)
    expected_icon = ENTRIES[mode][1]
    if (entry.get('Type') != 'Application' or not entry.get('Name')
            or entry.get('Terminal') != 'false' or entry.get('TryExec') != APP
            or shlex.split(entry.get('Exec', '')) != [APP, '--' + mode]
            or entry.get('Icon') != expected_icon):
        raise ValueError('unexpected formal desktop entry: ' + path.name)
    return {'id': path.name, 'mode': mode, 'name': entry['Name'], 'exec': entry['Exec'],
            'tryExec': entry['TryExec'], 'icon': expected_icon, 'sha256': digest(path)}


def safety_entry(path):
    config = configparser.ConfigParser(interpolation=None, strict=True)
    config.optionxform = str
    config.read_string(path.read_text(encoding='utf-8'))
    if config.sections() != ['Desktop Entry']:
        raise ValueError('expected one Desktop Entry section: ' + path.name)
    entry = config['Desktop Entry']
    if (entry.get('Type') != 'Application' or not entry.get('Name')
            or entry.get('Terminal') != 'false' or entry.get('TryExec') != NATIVE_HELPER
            or shlex.split(entry.get('Exec', '')) != [NATIVE_HELPER, '--safety']
            or entry.get('OnlyShowIn') or entry.get('NotShowIn')
            or any(entry.get(key, 'false') != 'false'
                   for key in ('Hidden', 'NoDisplay', 'DBusActivatable'))):
        raise ValueError('unexpected local safety desktop entry: ' + path.name)
    return {'id': path.name, 'mode': 'safety', 'name': entry['Name'], 'exec': entry['Exec'],
            'tryExec': entry['TryExec'], 'sha256': digest(path)}


def require_chromium_notices(directory, *, installed=False):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('full release requires Host notices/chromium or --chromium-notices-dir')
    # Pin the complete reviewed tree, including supplemental Rust, Catapult and Android notices.
    inventory = hashlib.sha256()
    for path in sorted(directory.rglob('*'), key=lambda item: item.as_posix()):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError('invalid Chromium notice: ' + str(path))
        if path.is_file():
            if installed and not path.stat().st_mode & 0o004:
                raise ValueError('unreadable Chromium notice: ' + str(path))
            name = path.relative_to(directory).as_posix()
            inventory.update(f'{digest(path)}  {name}\n'.encode())
    if inventory.hexdigest() != '528591c653120e7dfc85da53868e4a8faaa9dc4d97f29a95e4f7e76daa4276f0':
        raise ValueError('incomplete or mismatched Chromium 153.0.8010.12 notices')


def inspect_payload(root, architecture=None, *, external_helper=False, profile=None):
    root = Path(root).resolve(strict=True)
    app = local_file(root, 'usr/bin/' + APP)
    if app.is_symlink() or not app.stat().st_mode & 0o111:
        raise ValueError('the installed application must be an executable regular ELF')
    elf = inspect_elf(app)
    if architecture is not None and elf['architecture'] != architecture:
        raise ValueError('Debian architecture does not match the actual application ELF')
    helper_path = 'usr/bin/' + NATIVE_HELPER
    safety_path = 'usr/share/applications/' + SAFETY_ENTRY
    native_helper = safety = None
    omit_helper = external_helper or profile is not None
    if omit_helper:
        for relative in (helper_path, safety_path):
            if os.path.lexists(root / relative):
                raise ValueError('external gxde-computer-use already owns ' + relative)
    else:
        helper = local_file(root, helper_path)
        if helper.is_symlink() or not helper.stat().st_mode & 0o001:
            raise ValueError('the installed native helper must be an executable regular ELF')
        helper_elf = inspect_elf(helper)
        if helper_elf['type'] not in ('EXEC', 'DYN'):
            raise ValueError('the installed native helper must be an executable regular ELF')
        if helper_elf['architecture'] != elf['architecture']:
            raise ValueError('native helper ELF architecture does not match the application')
        native_helper = {**helper_elf, 'path': helper_path, 'sha256': digest(helper), 'bytes': helper.stat().st_size}
        safety = safety_entry(local_file(root, safety_path))
    entries = []
    for mode, (desktop_id, icon_name) in ENTRIES.items():
        entry = desktop_entry(local_file(root, 'usr/share/applications/' + desktop_id), mode)
        icon = local_file(root, 'usr/share/icons/hicolor/scalable/apps/' + icon_name + '.svg')
        if ET.fromstring(icon.read_bytes()).tag.rsplit('}', 1)[-1] != 'svg':
            raise ValueError('desktop icon is not SVG: ' + icon.name)
        entry['iconFile'] = icon.relative_to(root).as_posix()
        entry['iconSha256'] = digest(icon)
        entries.append(entry)
    files = []
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root).as_posix()
        if omit_helper and path.name in (NATIVE_HELPER, SAFETY_ENTRY):
            raise ValueError('duplicate computer-use payload: ' + relative)
        if profile:
            if path.name == PROVIDER_NAME and (profile not in COMPUTER_PROFILES or
                    relative != HOST_PATH + '/node_modules/' + PROVIDER_NAME):
                raise ValueError('unexpected computer-use provider: ' + relative)
            if path.name in FOREIGN_PROVIDERS or (path.parent.name == '@deepseek-ai'
                                                  and '@deepseek-ai/' + path.name in FOREIGN_PROVIDERS):
                raise ValueError('foreign computer-use provider: ' + relative)
            if (path.name in ('chrome', 'chrome_crashpad_handler', 'chrome_sandbox', 'chrome-headless-shell', 'browsers')
                    or path.name == 'chromium' and not path.is_dir()):
                if profile not in BROWSER_PROFILES or not path.is_relative_to(root / HOST_PATH / 'browsers'):
                    raise ValueError('unexpected managed browser payload: ' + relative)
        if relative == 'DEBIAN' or relative.startswith('DEBIAN/'):
            continue
        if relative.split('/')[0] != 'usr':
            raise ValueError('unexpected Desktop component destination: ' + relative)
        mode = path.lstat().st_mode
        if mode & 0o6000:
            raise ValueError('set-id payload member is not permitted: ' + relative)
        if stat.S_ISDIR(mode) and not mode & stat.S_IXOTH:
            raise ValueError('payload directory not traversable by desktop users: ' + relative)
        if path.is_symlink():
            target = Path(os.readlink(path))
            if target.is_absolute():
                raise ValueError('absolute package symlink: ' + relative)
            actual = path.resolve(strict=True)
            if not actual.is_relative_to(root):
                raise ValueError('package symlink escapes extraction root: ' + relative)
            if actual.is_dir() and path.parent.is_relative_to(actual):
                raise ValueError('package directory link cycle: ' + relative)
        elif not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError('unsupported package member: ' + relative)
        if path.is_file() and not path.is_symlink():
            files.append({'path': relative, 'bytes': path.stat().st_size, 'sha256': digest(path)})
    host_manifest = root / HOST_PATH / 'gxde-host-runtime.json'
    managed_host = None
    if host_manifest.is_file():
        managed_host = {'manifest': json.loads(host_manifest.read_text(encoding='utf-8')),
                        'manifestSha256': digest(host_manifest),
                        'cliPresent': (root / 'usr/bin/gxde-aios-cli').is_file() and
                                      bool((root / 'usr/bin/gxde-aios-cli').stat().st_mode & 0o001)}
    media = inspect_stage(root)
    if profile in RELEASE_PROFILES and not media:
        raise ValueError('release package omitted the required PortalMedia component')
    if profile == 'full':
        if not managed_host or managed_host['manifest'].get('browserTreeSha256') != (
                'dcdbe3e023d063c5e7540e5f888d519e662cd7c33d0023bfeb097f6d7bf772de'):
            raise ValueError('full release Chromium tree does not match the reviewed notices')
        notices = root / HOST_PATH / 'notices/chromium'
        if notices.resolve() != notices:
            raise ValueError('linked Chromium notices')
        require_chromium_notices(notices, installed=True)
    return {'architecture': elf['architecture'], 'elf': {**elf, 'path': 'usr/bin/' + APP,
            'sha256': digest(app), 'bytes': app.stat().st_size},
            'nativeHelper': native_helper, 'externalComputerUse': external_helper,
            'desktopEntries': entries, 'safetyEntry': safety, 'managedHost': managed_host,
            'portalMedia': media,
            'files': files, 'installed': False, 'applicationStarted': False}


def safe_member(member, control=False):
    name = PurePosixPath(member.name)
    if name.is_absolute() or '..' in name.parts:
        raise ValueError('unsafe archive member: ' + member.name)
    if not name.parts:
        if not member.isdir():
            raise ValueError('non-directory archive root')
        return
    if control:
        if member.name.removeprefix('./') not in ('control', 'md5sums') or not member.isfile():
            raise ValueError('unexpected control member or maintainer script: ' + member.name)
    elif name.parts[0] != 'usr':
        raise ValueError('payload is outside usr: ' + member.name)
    if member.uid != 0 or member.gid != 0 or member.mode & 0o6000:
        raise ValueError('payload ownership or set-id mode is not ordinary root-owned packaging')
    if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
        raise ValueError('unsupported archive member: ' + member.name)
    if member.issym() or member.islnk():
        target = PurePosixPath(member.linkname)
        if target.is_absolute():
            raise ValueError('absolute archive link: ' + member.name)
        parts = list(name.parent.parts) if member.issym() else []
        for part in target.parts:
            if part == '..':
                if not parts:
                    raise ValueError('archive link escapes extraction root: ' + member.name)
                parts.pop()
            elif part != '.':
                parts.append(part)


def audit_archive(package, control=False):
    option = '--ctrl-tarfile' if control else '--fsys-tarfile'
    process = subprocess.Popen(['dpkg-deb', option, str(package)], stdout=subprocess.PIPE)
    manifest = {}
    try:
        with tarfile.open(fileobj=process.stdout, mode='r|') as archive:
            for member in archive:
                safe_member(member, control)
                key = str(PurePosixPath(member.name))
                if key in manifest:
                    raise ValueError('duplicate archive member: ' + key)
                entry = {'kind': 'directory' if member.isdir() else 'file' if member.isfile() else 'link'}
                if member.issym() or member.islnk():
                    target = PurePosixPath(member.linkname)
                    entry['target'] = posixpath.normpath(str(PurePosixPath(key).parent / target)
                                                       if member.issym() else str(target))
                    entry['hardlink'] = member.islnk()
                manifest[key] = entry
        while process.stdout.read(65536):
            pass
        if process.wait() != 0:
            raise ValueError('dpkg-deb could not read archive members')
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
        process.wait()
    for key, entry in manifest.items():
        for path in [key] + ([entry['target']] if 'target' in entry else []):
            if any(manifest.get(str(parent), {}).get('kind', 'directory') != 'directory'
                   for parent in PurePosixPath(path).parents):
                raise ValueError('archive member traverses a link or non-directory: ' + path)
        if entry.get('hardlink') and manifest.get(entry['target'], {}).get('kind') != 'file':
            raise ValueError('archive hardlink does not name a regular member: ' + key)
    return len(manifest)


def read_control(package):
    text = run(['dpkg-deb', '--field', package])
    message = Parser().parsestr(text)
    control = dict(message.items())
    if (len(control) != len(message.items()) or control.get('Package') != APP
            or not all(control.get(key) for key in ('Version', 'Architecture', 'Maintainer', 'Depends', 'Description'))):
        raise ValueError('missing, duplicate or unexpected Debian control fields')
    subprocess.run(['dpkg', '--validate-version', control['Version']], check=True)
    core = re.search(r'(?:^|,)\s*libqt6core6(?:t64)?\s*\(\s*>=\s*([^)]*)\)', control['Depends'])
    if not core:
        raise ValueError('Depends must state a versioned Qt Core requirement')
    version = core[1].strip().split(':')[-1]
    if subprocess.run(['dpkg', '--compare-versions', version, 'ge', MIN_QT]).returncode != 0:
        raise ValueError('Depends permits Qt older than ' + MIN_QT)
    require_gxtk7_depends(control['Depends'])
    return control


def verify_package(package, destination, *, build_node=None):
    if build_node is not None:
        build_node = Path(build_node).resolve(strict=True)
    package = Path(package).resolve(strict=True)
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError('extraction destination must be new; nothing was replaced')
    control = read_control(package)
    external = external_computer_use(control['Depends'])
    profile = control.get('X-GXDE-Host-Profile')
    if profile is not None:
        if profile not in HOST_PROFILES or external != (profile in COMPUTER_PROFILES):
            raise ValueError('invalid Debian Host profile or conflicting helper dependency')
        require_managed_relations(control)
    if control.get('X-GXDE-Portal-Media') != ('1' if profile in RELEASE_PROFILES else None):
        raise ValueError('PortalMedia release marker does not match Debian Host profile')
    if ('X-GXDE-Computer-Use-SHA256' in control) != (profile in COMPUTER_PROFILES):
        raise ValueError('helper SHA256 declaration does not match Debian Host profile')
    counts = {'control': audit_archive(package, True), 'payload': audit_archive(package)}
    destination.mkdir(parents=True, mode=0o700)
    subprocess.run(['dpkg-deb', '--extract', str(package), str(destination)], check=True)
    payload = inspect_payload(destination, control['Architecture'], external_helper=external, profile=profile)
    if profile:
        if not payload['managedHost'] or not payload['managedHost']['cliPresent']:
            raise ValueError('managed package requires the Host and gxde-aios-cli')
        binding = check_host(destination / HOST_PATH, profile, payload['architecture'], build_node=build_node)
        if profile in COMPUTER_PROFILES:
            external_computer_use(control['Depends'], bound_version=binding['helperVersion'])
            if control.get('X-GXDE-Computer-Use-SHA256') != binding['helperSha256']:
                raise ValueError('Host helper SHA256 does not match Debian control')
            if any(f['sha256'] == binding['helperSha256'] for f in payload['files']):
                raise ValueError('desktop package must not duplicate the independent helper')
    elif payload['managedHost'] and 'computerUse' in payload['managedHost']['manifest']:
        raise ValueError('managed computer-use binding requires an explicit Debian Host profile')
    if payload['portalMedia']:
        require_portal_media_depends(control['Depends'])
    return {'status': 'passed', 'package': {'path': str(package), 'sha256': digest(package),
            'bytes': package.stat().st_size, 'control': control}, 'archiveMembers': counts,
            'extracted': str(destination.resolve()), 'payload': payload,
            'installationPerformed': False, 'applicationStarted': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--output', required=True, type=Path, help='new private extraction directory')
    parser.add_argument('--build-node', type=Path, help='trusted Node 24 for static Host checks (default: /usr/bin/node)')
    args = parser.parse_args()
    try:
        result = verify_package(args.package, args.output, build_node=args.build_node)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, configparser.Error, ET.ParseError) as error:
        print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
