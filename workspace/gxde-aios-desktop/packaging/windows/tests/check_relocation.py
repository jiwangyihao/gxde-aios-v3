#!/usr/bin/env python3
"""Test the production verifier on a copy of an actual staged Release, never on an SDK.

    python -B tests/check_relocation.py --arch arm64 "path/to/release"

The original directory is read-only. No target binary is executed.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

VERIFY = Path(__file__).resolve().parents[1] / 'verify.py'


def verify_in_process(root, cwd, architecture, missing=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('QT', 'QML', 'PYTHON'))}
    # Only the explicitly named host Python is launched. A verifier cannot
    # silently consult qmake, objdump, the compiler or a developer Qt on PATH.
    env['PATH'] = ''
    result = subprocess.run([sys.executable, '-E', '-s', '-B', str(VERIFY), '--arch', architecture, str(root)],
                            cwd=cwd, env=env, capture_output=True, text=True)
    if missing is None:
        if result.returncode:
            raise ValueError(result.stderr.strip())
        audit = json.loads(result.stdout)
        if audit.get('status') != 'passed' or audit.get('appLaunched') is not False:
            raise ValueError('invalid static verification receipt')
        return audit
    error = result.stderr.strip()
    if not result.returncode or not any(hint.casefold() in error.casefold() for hint in missing):
        raise ValueError(f'expected failure identifying {missing}, got {result.returncode}: {error}')
    return {'exitCode': result.returncode, 'diagnostic': error}


def relocation(release, work, architecture):
    release = release.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='gxde-stage-proof-', dir=work) as scratch:
        scratch = Path(scratch)
        staged, moved = scratch / 'first', scratch / 'Relocated GXDE Desktop'
        # Files are never edited in place. Prefer hard links within the same volume.
        def link_or_copy(src, dst):
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
        verify_in_process(release, scratch, architecture)
        shutil.copytree(release, staged, copy_function=link_or_copy)
        staged.rename(moved)
        positive = verify_in_process(moved, scratch, architecture)
        failures = {}
        cases = [('plugins/platforms/qwindows.dll', ('qwindows', 'platforms')),
                 ('qml/QtQuick/Controls/Basic/qmldir', ('Basic',)),
                 ('qml/QtQuick/Shapes/qmldir', ('Shapes',))]
        cases.append((positive['gxtk7']['manifest'], ('layout.json',)))
        cases.extend((member['path'], (Path(member['path']).name,))
                     for member in positive['gxtk7']['files']
                     if member['role'] in ('plugin', 'backing', 'bernese', 'qmldir', 'gxtk7-license'))
        cases.extend((name, (Path(name).parent.name, 'qmldir')) for name in (
            'qml/QtQuick/Dialogs/qmldir',
            'qml/QtQuick/Dialogs/quickimpl/qmldir',
            'qml/Qt/labs/folderlistmodel/qmldir',
        ))
        cases.extend((name, (Path(name).name,))
                     for name in positive['qt']['modules']['Qt.labs.folderlistmodel']['plugins'])
        for name, hints in cases:
            required, held = moved / name, scratch / 'withheld'
            required.rename(held)
            try:
                failures[name] = verify_in_process(moved, scratch, architecture, hints)
            finally:
                held.rename(required)
        return {'status': 'passed', 'relocatedName': moved.name, 'positive': positive,
                'missingFiles': failures, 'appLaunched': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('--arch', choices=('x64', 'arm64'), required=True)
    parser.add_argument('--work', type=Path, help='private scratch parent; never use a directory inside Release')
    args = parser.parse_args()
    if args.work and args.work.resolve().is_relative_to(args.release.resolve()):
        parser.error('--work must be outside Release')
    try:
        print(json.dumps(relocation(args.release, args.work, args.arch), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f'relocation check: {error}\n')


if __name__ == '__main__':
    main()
