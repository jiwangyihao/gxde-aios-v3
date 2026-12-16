#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Package the installed GX7_BUILD_WINDOW=ON MinGW x64 application, not the desktop."""
import argparse
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile

from evidence import qt_qml_dependencies
from gxtk7 import LAYOUT, audit_gxtk7, local_file
from pe import is_system_dll, read_imports
from qt_layout import _read_module


# The SDK window locates its style relative to bin/, unlike the desktop EXE.
QT_CONF = '''[Paths]
Prefix=..
Binaries=bin
Libraries=bin
Plugins=plugins
QmlImports=qml
Translations=translations
'''


def window_files(prefix, qt, notices):
    gx = audit_gxtk7(prefix, 'x64', installed=True)
    version = local_file(qt, 'include/QtCore/qtcoreversion.h').read_text(encoding='utf-8')
    if not re.search(r'^#define QTCORE_VERSION_STR "' + re.escape(gx['qtVersion']) + '"$', version, re.M):
        raise ValueError(f"expected a matching Qt {gx['qtVersion']} SDK")

    files = {name: local_file(prefix, name) for name in
             (LAYOUT, 'bin/gx7-window.exe', *(member['path'] for member in gx['files']))}
    for name in ('plugins/platforms/qwindows.dll', 'plugins/iconengines/qsvgicon.dll',
                 'plugins/imageformats/qsvg.dll', 'plugins/imageformats/qico.dll',
                 'plugins/imageformats/qjpeg.dll', 'translations/qtbase_zh_CN.qm',
                 'translations/qtdeclarative_zh_CN.qm'):
        files[name] = local_file(qt, name)

    # Include the Qt dialog helper variants and their imports, not just the
    # direct imports of AppearanceWindow.qml. Gxde itself stays embedded.
    class Kit:
        def require(self, name, reason):
            return local_file(qt, name)

    kit = Kit()
    for uri, dependencies in qt_qml_dependencies(qt, gx).items():
        module, _, _ = _read_module(kit, uri)
        sources = (source['path'] for source in dependencies['sources'])
        for name in (module['qmldir'], *module['plugins'], *module['typeinfo'], *sources):
            files[name] = local_file(qt, name)

    # Normal and delay imports must resolve to the selected kit or to Windows.
    catalog = {p.name.casefold(): p.name for p in (qt / 'bin').glob('*.dll')}
    available = {p.name.casefold() for key, p in files.items() if key.startswith('bin/')}
    pending = [p for p in files.values() if p.suffix.lower() in ('.dll', '.exe')]
    while pending:
        image = pending.pop()
        for dependency in read_imports(image, 'x64'):
            if dependency in available or is_system_dll(dependency):
                continue
            if dependency not in catalog:
                raise ValueError(f'{image.name}: missing runtime {dependency}')
            name = 'bin/' + catalog[dependency]
            files[name] = local_file(qt, name)
            available.add(dependency)
            pending.append(files[name])

    licenses = Path(__file__).resolve().parents[2] / 'cmake/gxtk7/licenses'
    for name in ('Apache-2.0.txt', 'GPL-3.0.txt', 'LGPL-2.1.txt', 'UPSTREAM-NOTICES.txt'):
        files['share/doc/licenses/' + name] = local_file(licenses, name)
    for name in ('LGPL-3.txt', 'QtBase.txt', 'QtDeclarative.txt', 'QtSvg.txt', 'MinGW.txt', 'GCC.txt'):
        files['share/doc/licenses/' + name] = local_file(notices, name)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', type=Path, required=True, help='installed Windows GXTK7 window SDK')
    parser.add_argument('--qt', type=Path, required=True, help='matching MinGW x64 Qt kit including runtime DLLs')
    parser.add_argument('--notices', type=Path, required=True,
                        help='runtime notices: LGPL-3.txt, QtBase.txt, QtDeclarative.txt, QtSvg.txt, MinGW.txt, GCC.txt')
    parser.add_argument('--out', type=Path, required=True, help='new ZIP file; extract and run bin/gx7-window.exe')
    args = parser.parse_args()
    files = window_files(args.prefix, args.qt, args.notices)
    with ZipFile(args.out, 'x', compression=ZIP_DEFLATED) as archive:
        for name, path in sorted(files.items()):
            archive.write(path, name)
        archive.writestr('bin/qt.conf', QT_CONF.replace('\n', '\r\n'))


if __name__ == '__main__':
    main()
