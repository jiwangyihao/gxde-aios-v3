"""Qt 6.10 shared-SDK layout for the GXDE macOS desktop; no Qt imports at audit time."""
import configparser
from pathlib import Path, PurePosixPath
import re


# Upstream GXTK7 embeds these imports; Basic remains its explicit shared dependency.
REQUIRED_MODULES = ('QtCore', 'QtQml.Models', 'QtQuick', 'QtQuick.Window', 'QtQuick.Layouts',
                    'QtQuick.Controls', 'QtQuick.Controls.Basic', 'QtQuick.Controls.impl',
                    'QtQuick.Templates', 'QtQuick.Shapes', 'QtQuick.Effects', 'QtQuick.Dialogs',
                    'QtQuick.Controls.Gxde')
FRAMEWORKS = ('QtCore', 'QtGui', 'QtNetwork', 'QtWebSockets', 'QtQml', 'QtQuick',
              'QtQuickControls2', 'QtWidgets', 'QtSvg')
MODULE = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\Z', re.ASCII)
PLUGIN = re.compile(r'[A-Za-z_]\w*\Z', re.ASCII)


def local(contents, path, *, directory=False):
    try:
        real = path.resolve(strict=True)
    except (OSError, RuntimeError) as err:
        raise ValueError(f'missing or broken bundle member: {path.relative_to(contents)}') from err
    if not real.is_relative_to(contents) or not (real.is_dir() if directory else real.is_file()):
        raise ValueError(f'not a local {"directory" if directory else "file"}: {path.relative_to(contents)}')
    return real


def relative_path(value, origin):
    path = PurePosixPath(value)
    if not value or path.is_absolute() or '..' in path.parts or any(ch in value for ch in ('\\', ':', '$', '\0')):
        raise ValueError(f'{origin}: expected a bundle-relative path, not {value!r}')
    return path


def paths_from_config(contents):
    resources = contents / 'Resources'
    config = configparser.ConfigParser(interpolation=None, strict=True, delimiters=('=',))
    config.optionxform = str
    for shadow in (resources/'qt6.conf', contents/'MacOS/qt.conf', contents/'MacOS/qt6.conf'):
        if shadow.exists() or shadow.is_symlink():
            raise ValueError(f'unexpected alternate Qt path configuration: {shadow.relative_to(contents)}')
    conf = local(contents, resources / 'qt.conf')
    try:
        config.read_string(conf.read_text(encoding='utf-8-sig'), source='Resources/qt.conf')
    except configparser.Error as error:
        raise ValueError(f'invalid Resources/qt.conf: {error}') from error
    if not config.has_section('Paths') or config.defaults():
        raise ValueError('expected [Paths] in Resources/qt.conf')
    paths = config['Paths']
    # macdeployqt puts this file in Resources; Qt's macOS Prefix is relative to Contents, not Resources.
    prefix = relative_path(paths.get('Prefix', '.'), 'qt.conf Prefix')
    if prefix != PurePosixPath('.'):
        raise ValueError('qt.conf Prefix must be the bundle Contents directory')
    for k, v in paths.items():
        relative_path(v.strip(), 'qt.conf ' + k)
    expected = {'Plugins': 'PlugIns', 'QmlImports': 'Resources/qml'}
    for k in ('Imports', 'Qml2Imports'):
        if k in paths:
            expected[k] = expected['QmlImports']
    for k, v in expected.items():
        if paths.get(k) is None or PurePosixPath(paths[k].strip()) != PurePosixPath(v):
            raise ValueError(f'Resources/qt.conf: expected {k} = {v}')
    return (local(contents, contents/paths['Plugins'], directory=True),
            local(contents, contents/paths['QmlImports'], directory=True))


def audit_qt(contents):
    contents = Path(contents).resolve(strict=True)
    plugins, imports = paths_from_config(contents)
    if (imports / 'GxdeKit').exists() or (imports / 'GxdeKit').is_symlink():
        raise ValueError('obsolete local imitation GxdeKit must not be deployed')
    platform = local(contents, plugins / 'platforms/libqcocoa.dylib')
    svg = local(contents, plugins / 'imageformats/libqsvg.dylib')
    roots = [platform, svg]
    short = lambda path: path.relative_to(contents).as_posix()
    frameworks = {}
    for name in FRAMEWORKS:
        binary = local(contents, contents/'Frameworks'/(name + '.framework')/name)
        frameworks[name] = short(binary)
        roots.append(binary)
    modules = {}
    todo = list(reversed(REQUIRED_MODULES))
    while todo:
        uri = todo.pop()
        if uri in modules:
            continue
        if not MODULE.fullmatch(uri):
            raise ValueError(f'invalid QML module name: {uri!r}')
        directory = imports.joinpath(*uri.split('.'))
        info = local(contents, directory / 'qmldir')
        declared, deps, libraries = [], [], []
        for line in info.read_text(encoding='utf-8-sig').splitlines():
            row = line.partition('#')[0].split()
            if not row:
                continue
            if row[0] == 'module':
                declared.append(' '.join(row[1:]))
            elif row[0] in ('import', 'depends') or row[:2] == ['default', 'import']:
                fields = row[2:] if row[0] == 'default' else row[1:]
                if not fields or not MODULE.fullmatch(fields[0]):
                    raise ValueError(f'{short(info)}: invalid dependency: {line}')
                deps.append(fields[0])
            elif row[0] == 'plugin' or row[:2] == ['optional', 'plugin']:
                # This distribution uses shared Qt. Do not assume an optional plugin was linked statically.
                fields = row[2:] if row[0] == 'optional' else row[1:]
                if not (1 <= len(fields) <= 2) or not PLUGIN.fullmatch(fields[0]):
                    raise ValueError(f'{short(info)}: invalid plugin: {line}')
                sub = relative_path(fields[1] if len(fields) == 2 else '.', short(info))
                name = 'lib' + fields[0] + '.dylib'
                path = directory / sub / name
                image = local(contents, path)  # macdeployqt may symlink to Contents/PlugIns/quick/.
                libraries.append({'entry': short(path), 'file': short(image)})
                roots.append(image)
            elif row[0] == 'prefer':
                if len(row) != 2:
                    raise ValueError(f'{short(info)}: invalid prefer directive')
                if not row[1].startswith((':/', 'qrc:/')):
                    local(contents, directory / relative_path(row[1], short(info)), directory=True)
        if declared != [uri]:
            raise ValueError(f'{short(info)}: expected module {uri}, found {declared}')
        modules[uri] = {'qmldir': short(info), 'requires': list(dict.fromkeys(deps)), 'plugins': libraries}
        todo.extend(deps)
    return ({'config': 'Resources/qt.conf', 'pluginRoot': short(plugins), 'qmlRoot': short(imports),
             'cocoa': short(platform), 'svg': short(svg), 'frameworks': frameworks, 'modules': modules,
             'embeddedByProductBuild': ['Gxde.Native', 'Gxde.Desktop'],
             'runtimeStyle': 'Gxde', 'upstreamBasicImport': 'QtQuick.Controls.Basic'},
            list(dict.fromkeys(roots)))
