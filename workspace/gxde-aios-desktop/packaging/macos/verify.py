#!/usr/bin/env python3
"""Statically audit a GXDE macOS bundle, including after moving it away from its SDK.

Usage: python3 -B verify.py /path/to/gxde-aios-desktop.app
Prints one JSON receipt. No Qt, Apple tools, GUI, certificate or network required.
"""
import argparse
import json
from pathlib import Path
import plistlib
import sys

sys.dont_write_bytecode = True
from macho import audit_links
from qt_layout import audit_qt


APP = 'gxde-aios-desktop'


def verify(bundle):
    bundle = Path(bundle).resolve(strict=True)
    contents = bundle / 'Contents'
    if not bundle.is_dir() or bundle.suffix != '.app' or contents.is_symlink() or not contents.is_dir():
        raise ValueError('expected a macOS .app with a local Contents directory')
    info = contents / 'Info.plist'
    if info.is_symlink() or not info.is_file():
        raise ValueError('missing or non-local Contents/Info.plist')
    with info.open('rb') as stream:
        metadata = plistlib.load(stream)
    if not isinstance(metadata, dict) or metadata.get('CFBundlePackageType') != 'APPL' or metadata.get('CFBundleExecutable') != APP:
        raise ValueError('Info.plist must identify the GXDE APPL executable: ' + APP)
    executable = contents / 'MacOS' / APP
    if executable.is_symlink() or executable.parent.is_symlink() or not executable.is_file() or not executable.stat().st_mode & 0o111:
        raise ValueError('missing or non-executable Contents/MacOS/' + APP)
    layout, roots = audit_qt(contents)
    links = audit_links(contents, executable, roots)
    return {'status': 'passed', 'check': 'static macOS arm64 bundle closure', 'executable': 'Contents/MacOS/' + APP,
            'qt': layout, 'machO': links, 'appLaunched': False, 'codeSignatureChecked': False,
            'notarizationChecked': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.bundle)
    except (OSError, ValueError, RuntimeError, plistlib.InvalidFileException) as error:
        print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
