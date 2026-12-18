#!/usr/bin/env python3
"""Audit a relocated native Windows directory without Qt, PATH searches or a GUI.

    python -B packaging/windows/verify.py --arch arm64 "Moved Release"

A passing result verifies the on-disk layout and PE dependencies, not a Windows launch.
"""
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from pe import audit_pe
from qt_layout import audit_qt
from gxtk7 import audit_gxtk7
from evidence import audit_receipt


def verify(root, architecture):
    gxtk7 = audit_gxtk7(root, architecture)
    pe = audit_pe(root, architecture)
    provenance = audit_receipt(root, architecture, gxtk7, pe)
    return {"status": "passed", "platform": "Windows " + architecture, "appLaunched": False,
            "gxtk7": gxtk7, "qt": audit_qt(root, gxtk7, pe, provenance['qtQmlDependencies']), "pe": pe,
            "provenance": provenance}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=Path)
    parser.add_argument('--arch', choices=('x64', 'arm64'), required=True)
    edition = parser.add_mutually_exclusive_group()
    edition.add_argument('--complete', action='store_true', help='check the x64 desktop, managed Host, Windows consent, Chromium and notices')
    edition.add_argument('--slim', action='store_true', help='check the x64 desktop and Host without optional capabilities')
    args = parser.parse_args()
    try:
        if args.complete or args.slim:
            if args.arch != 'x64':
                parser.error('the managed Windows release requires x64')
            from package_desktop import verify_release
            result = verify_release(args.directory, slim=args.slim)
        else:
            result = verify(args.directory, args.arch)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Windows deployment verification: {error}\n")


if __name__ == "__main__":
    main()
