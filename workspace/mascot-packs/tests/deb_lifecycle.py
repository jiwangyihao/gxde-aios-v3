#!/usr/bin/env python3
"""Exercise a pinned, already-built Sparky DEB. Never target the host dpkg database."""

import argparse
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import subprocess
import tarfile
import tempfile


SOURCE = Path(__file__).resolve().parents[1]
PACKAGE = 'gxde-aios-mascot-sparky'
SPARKY = 'spark.sparky'
USER = 'user.lifecycle'
SHARE = Path('usr/share')
PACKS = SHARE / 'gxde-aios/mascots'
PACK = PACKS / SPARKY
POLICY = SHARE / 'gxde-aios/mascot-approvals' / f'{SPARKY}.json'
NOTICE = 'licenses/ATTRIBUTION.txt'
COPYRIGHT = SHARE / 'doc' / PACKAGE / 'copyright'


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(256 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def run(args, env):
    result = subprocess.run(list(map(str, args)), env=env, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f'{args[0]} exited {result.returncode}: {result.stderr.strip()}')
    return result.stdout


def archive_files(package, flag, files, env):
    """Only the known regular data/control files and their directories may reach dpkg."""
    directories = {parent for file in files for parent in file.parents}
    seen = set()
    with subprocess.Popen(['dpkg-deb', flag, package], stdout=subprocess.PIPE, env=env) as proc:
        with proc.stdout as output:
            with tarfile.open(fileobj=output, mode='r|') as archive:
                for member in archive:
                    path = PurePosixPath(member.name)
                    is_data = member.isfile() and path in files and not member.mode & 0o111
                    require(path not in seen and member.uid == member.gid == 0 and not member.mode & 0o7000 and
                            ((member.isdir() and path in directories) or is_data),
                            f'unexpected {flag} member: {path}')
                    seen.add(path)
            while output.read(65536):
                pass
        require(proc.wait() == 0 and files <= seen, f'incomplete {flag} archive')


def lifecycle(package, expected_deb_hash, work):
    require(digest(package) == expected_deb_hash, 'DEB differs from the supplied SHA-256')
    root, home = work / 'root', work / 'home'
    admin = root / 'var/lib/dpkg'
    admin.mkdir(parents=True)
    (admin / 'status').touch()
    home.mkdir()
    env = {k: os.environ[k] for k in ('PATH', 'CXX', 'PKG_CONFIG_PATH', 'LD_LIBRARY_PATH', 'TMPDIR') if k in os.environ}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / 'config'), XDG_CONFIG_DIRS=str(home / 'system-config'),
               XDG_DATA_HOME=str(home / 'data'), XDG_CACHE_HOME=str(home / 'cache'),
               LC_ALL='C', DPKG_COLORS='never', QT_QPA_PLATFORM='offscreen')
    # The program has no user-supplied root or admin path; even an accidental sudo uses work/.
    log = work / 'dpkg.log'
    dpkg = ['dpkg', f'--root={root}', f'--admindir={admin}', f'--log={log}', '--no-triggers']
    if os.geteuid() != 0:
        dpkg.append('--force-not-root')
    query = ['dpkg-query', f'--admindir={admin}']
    control = Parser().parsestr(run(['dpkg-deb', '--field', package], env))
    require(control['Package'] == PACKAGE and control['Architecture'] == 'all', 'not the Sparky data package')
    version = control['Version']
    approval = SOURCE / f'{SPARKY}.approval.json'
    policy = json.loads(approval.read_bytes())
    files = policy['files']
    require(set(files) == {NOTICE, 'art/figure.png', 'art/figure-dark.png'}, 'unexpected approved file set')
    expected = {PACK / name: pin for name, pin in files.items()}
    expected.update({POLICY: digest(approval), PACK / 'mascot.json': policy['manifestSha256'], COPYRIGHT: files[NOTICE]})
    for name in ('originals/figure.png', 'originals/figure-dark.png'):
        expected[PACK / name] = digest(SOURCE / SPARKY / name)
    archive_files(package, '--ctrl-tarfile', {Path('control'), Path('md5sums')}, env)
    archive_files(package, '--fsys-tarfile', set(expected), env)

    loader = SOURCE.parent / 'gxde-aios-desktop/src/extensions'
    probe = work / 'selected-pack'
    flags = shlex.split(run(['pkg-config', '--cflags', '--libs', 'Qt6Core', 'Qt6Gui'], env))
    run([*shlex.split(env.get('CXX', 'c++')), '-std=c++17', '-fPIC', '-I' + str(loader),
         Path(__file__).with_name('selected_pack.cpp'), loader / 'MascotPacks.cpp', *flags, '-o', probe], env)

    def settings(profile, *choice):
        return json.loads(run([probe, root / PACKS, *choice], dict(env, XDG_CONFIG_HOME=str(home / profile))))

    def installed():
        result = run([*query, '-W', '-f=${db:Status-Status} ${Version}', PACKAGE], env)
        require(result == 'installed ' + version, f'unexpected dpkg status: {result}')
        listed = {Path(p.lstrip('/')) for p in run([*query, '-L', PACKAGE], env).splitlines()}
        require({p for p in listed if (root / p).is_file()} == set(expected), 'dpkg file ownership differs')
        for p, sha in expected.items():
            require((root / p).is_file() and not (root / p).is_symlink() and digest(root / p) == sha,
                    f'installed bytes differ: {p}')

    def check_themes(observation, manifest):
        require(set(observation['themes']) == {'light', 'dark'}, 'selected pack did not load both themes')
        for theme, art in manifest['assets'].items():
            result = observation['themes'][theme]
            require(result['image'] == files[art['path']] and result['notice'] == files[NOTICE] and
                    all(text in result['credit'] for text in (art['source'], art['path'], '钛山 Tyson Tan',
                        'CC BY-SA（仅原始设定稿；版本未注明）')), f'wrong image, notice or credit for {theme}')

    require(not (root / 'usr').exists() and not (admin / 'status').read_bytes(), 'prefix was not empty')
    run([*dpkg, '--install', package], env)
    installed()
    vendor, user = root / PACK, root / PACKS / USER
    manifest = json.loads((vendor / 'mascot.json').read_bytes())
    check_themes(settings('vendor-check', SPARKY, 'on'), manifest)
    # Independent, user-maintained pack and files; reverse the two *approved* works,
    # preserving each work's own attribution. No third-party art or links into the DEB.
    shutil.copytree(vendor, user)
    personal = dict(manifest, id=USER, name='User-selected themes',
                    assets={'light': manifest['assets']['dark'], 'dark': manifest['assets']['light']})
    (user / 'mascot.json').write_text(json.dumps(personal, ensure_ascii=False), encoding='utf-8')
    require(not (user / 'art/figure.png').samefile(vendor / 'art/figure.png'), 'user pack aliases package file')
    chosen, off = settings('chosen', USER, 'on'), settings('off', SPARKY, 'off')
    require(chosen['selected'] == USER and chosen['enabled'] and chosen['rootMatches'], 'user choice not saved')
    require(off['selected'] == SPARKY and not off['enabled'] and not off['themes'], 'Off not saved')
    check_themes(chosen, personal)
    extra = vendor / 'user-note.txt'
    extra.write_text('This unowned file must survive removal.\n', encoding='utf-8')
    pref_files = [Path(x['settingsFile']) for x in (chosen, off)]
    require(all(p.resolve().is_relative_to(home) for p in pref_files), 'QSettings escaped isolated HOME')
    keep = [extra, *pref_files, *(p for p in user.rglob('*') if p.is_file())]
    before = {p: (digest(p), p.stat().st_mode) for p in keep}

    def preserved(installed_ids):
        require(all(p.is_file() and (digest(p), p.stat().st_mode) == state for p, state in before.items()),
                'user data or preferences were removed/modified')
        for profile, saved in [('chosen', chosen), ('off', off)]:
            actual = settings(profile)
            require(set(actual.pop('ids')) == installed_ids, 'unexpected pack discovery set')
            require(actual == {k: v for k, v in saved.items() if k != 'ids'}, f'{profile} selection/credits changed')

    # Same bytes/version twice: prove it is a dpkg overwrite, not an extraction or a no-op.
    (vendor / NOTICE).unlink()
    run([*dpkg, '--install', package], env)
    installed()
    check_themes(settings('vendor-check'), manifest)
    preserved({USER, SPARKY})
    run([*dpkg, '--remove', PACKAGE], env)
    status = subprocess.run([*query, '-W', '-f=${db:Status-Status}', PACKAGE], env=env, capture_output=True, text=True)
    final_status = 'absent' if status.returncode == 1 else status.stdout.strip()
    require(status.returncode in (0, 1) and final_status in ('absent', 'not-installed', 'config-files'),
            'unexpected post-remove dpkg state: ' + final_status)
    require(all(not (root / p).exists() for p in expected), 'package-owned payload survived removal')
    preserved({USER})
    require({p for p in (root / 'usr').rglob('*') if p.is_file()} == {p for p in keep if p.is_relative_to(root)},
            'unexpected retained payload or missing unowned file')
    records = [line.split()[2:] for line in log.read_text().splitlines()
               if len(line.split()) >= 4 and line.split()[2] in {'install', 'upgrade', 'remove'}]
    pkg = PACKAGE + ':all'
    require(records == [['install', pkg, '<none>', version], ['upgrade', pkg, version, version],
                        ['remove', pkg, version, '<none>']], 'wrong dpkg transaction sequence')
    return {'package': PACKAGE, 'version': version, 'bytes': package.stat().st_size, 'sha256': expected_deb_hash,
            'owned_files_verified_then_removed': len(expected), 'actions': records, 'restored_notice': files[NOTICE],
            'remaining_pack': USER, 'user_files_and_settings_preserved': len(keep),
            'dpkg_state_after_remove': final_status,
            'settings_before_after_sha256': {key: before[path][0] for key, path in zip(('chosen', 'off'), pref_files)},
            'explicitly_disabled_selection_retained': off['selected'], 'cross_version_upgrade_tested': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('deb', type=Path)
    parser.add_argument('--sha256', required=True, help='expected SHA-256 of the reviewed DEB')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='sparky-dpkg-') as temporary:
        result = lifecycle(args.deb.resolve(strict=True), args.sha256, Path(temporary).resolve())
    print(json.dumps(result, indent=2))
