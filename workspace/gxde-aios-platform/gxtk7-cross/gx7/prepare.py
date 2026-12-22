# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare reproducible, out-of-tree sources for the GXTK7 superbuild."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
from pinned import BERNESE, BERNESE_FILES, GXTK7, STYLE_FILES, materialize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('gxtk7', type=Path)
    parser.add_argument('bernese', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('platform', choices=('linux', 'windows', 'macos'))
    args = parser.parse_args()
    dest = args.destination.resolve()
    here = Path(__file__).resolve().parent
    style, bernese = GXTK7, BERNESE
    if args.platform == 'macos':
        # Release archives reproduce the exact Git trees, not commit history.
        pins = json.loads((here / 'sources.json').read_text(encoding='utf-8'))
        style, bernese = pins['GXTK7']['tree'], pins['gxde-bernese']['tree']
    for repo, rev, members, directory in ((args.gxtk7, style, STYLE_FILES, 'GXTK7'),
                                          (args.bernese, bernese, BERNESE_FILES, 'bernese')):
        out = dest / directory
        materialize(repo.resolve(strict=True), rev, members, out)
        patches = [here / 'patches' / (directory + '-build.patch')]
        if directory == 'GXTK7':
            patches.append(here / 'patches' / 'GXTK7-empty-footer.patch')
            patches.append(here / 'patches' / 'GXTK7-combobox-accessibility.patch')
            if args.platform == 'linux':
                # Shared Linux window, dialog and menu patch; the desktop SDK uses this filename too.
                patches.append(here / 'patches' / 'GXTK7-menu-opaque-x11.patch')
            elif args.platform == 'windows':
                patches.append(here / 'patches' / 'GXTK7-win32-client-caption.patch')
                patches.append(here / 'patches' / 'GXTK7-win32-frame-edges.patch')
        if args.platform != 'linux':
            patches.append(here / 'patches' / (directory + '-desktop.patch'))
        if directory == 'GXTK7' and args.platform == 'macos':
            patches.append(here / 'patches' / 'GXTK7-macos-software-frame.patch')
        for patch in patches:
            subprocess.run(['git', 'apply', '--no-index', '--whitespace=nowarn', str(patch)], cwd=out, check=True)


if __name__ == '__main__':
    main()
