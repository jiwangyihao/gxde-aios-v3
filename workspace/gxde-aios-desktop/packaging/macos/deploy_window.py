#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Package an arm64 GX7_BUILD_WINDOW install as a relocatable, ad-hoc signed macOS zip.

python3 -B deploy_window.py --sdk INSTALL_PREFIX --qt QT_6_10_PREFIX --output gx7-window.zip
"""
import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

from deploy import (bundle_paths, require_qt_version, require_separate_output, sha,
                    sign_copy, toolkit_edges)
from gxtk7_layout import (NATIVE, audit_toolkit_links, bundle_path, inspect_install,
                          stage_toolkit_import, stage_toolkit_native)
from macho import audit_links, bundle_images
from qt_layout import REQUIRED_MODULES, paths_from_config


def run(command):
    subprocess.run(command, check=True)


def package(sdk, qt, output):
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        raise ValueError('an arm64 Mac is required')
    if output.suffix != '.zip' or output.exists() or output.is_symlink():
        raise ValueError('choose a new .zip file')
    require_separate_output(output, (sdk, qt))
    toolkit = inspect_install(sdk)
    version = subprocess.check_output([qt / 'bin/qmake', '-query', 'QT_VERSION'], text=True).strip()
    require_qt_version(version, toolkit)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        app = work / 'gx7-window.app'
        run(['/usr/bin/ditto', sdk / app.name, app])
        contents = app / 'Contents'
        main = contents / 'MacOS/gx7-window'
        stage_toolkit_native(toolkit, contents)
        toolkit_edges(contents, toolkit, run)
        files = {r: bundle_path(toolkit['roles'][r]['path'], r) for r in sorted(NATIVE)}

        # The dynamic style embeds its QML. Scan those imports explicitly, but
        # always install Gxde itself from the hash-checked SDK, not the Qt kit.
        scan = work / 'imports'
        scan.mkdir()
        (scan / 'Style.qml').write_text(''.join(f'import {uri}\n' for uri in REQUIRED_MODULES
                                               if uri != toolkit['document']['module']['uri']) + 'Item {}\n')
        # Automatic plugin discovery pulls in SQL drivers that require local
        # database clients. This window uses only Cocoa and the SVG handler.
        plugins = contents / 'PlugIns'
        native = ('platforms/libqcocoa.dylib', 'imageformats/libqsvg.dylib')
        for name in native:
            target = plugins / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(qt / 'plugins' / name, target)
        run([qt / 'bin/macdeployqt', app, '-no-plugins', '-no-strip', f'-qmldir={scan}',
             f'-qmlimport={qt / "qml"}', f'-libpath={qt / "lib"}',
             *[f'-executable={plugins / name}' for name in native],
             *[f'-executable={contents / path}' for path in files.values()]])
        stage_toolkit_import(toolkit, contents)
        # macdeployqt omits qt.conf when plugin discovery is disabled.
        (contents / 'Resources/qt.conf').write_text('[Paths]\nPlugins = PlugIns\nQmlImports = Resources/qml\n')
        toolkit_edges(contents, toolkit, run)
        for path, image in bundle_images(contents).items():
            if len(image.architectures) > 1:
                thin = work / path.name
                run(['/usr/bin/lipo', path, '-thin', 'arm64', '-output', thin])
                os.replace(thin, path)
        images = bundle_paths(contents, qt, run)
        sign_copy(app, images, run)
        plugins, imports = paths_from_config(contents)
        for uri in REQUIRED_MODULES:
            if not imports.joinpath(*uri.split('.'), 'qmldir').is_file():
                raise ValueError(f'missing runtime QML module: {uri}')
        links = audit_links(contents, main, [*(plugins / name for name in native), contents / files['plugin']])
        audit_toolkit_links({'files': {role: path.as_posix() for role, path in files.items()}}, links)
        archive = work / 'window.zip'
        run(['/usr/bin/ditto', '-c', '-k', '--norsrc', '--keepParent', app, archive])
        os.link(archive, output)
    print(f'{sha(output)}  {output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--qt', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    package(args.sdk.resolve(strict=True), args.qt.resolve(strict=True), args.output.absolute())
