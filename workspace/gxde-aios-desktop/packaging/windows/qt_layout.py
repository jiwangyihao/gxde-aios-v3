"""Offline Qt 6.10 Windows layout audit; never imports Qt or executes a target.

The module set comes from qml/, qml/gxtk/ and app/main.cpp. UiImports.h
statically imports the three product modules, but not the shared SDK modules.
PE architecture, imports and SDK provenance are the binary closure gate's job.
"""

import configparser
import mmap
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct


# Direct product imports, not the SDK's optional platform-specific styles.
REQUIRED_MODULES = (
    'QtCore', 'QtQml.Models', 'QtQuick', 'QtQuick.Controls',
    'QtQuick.Controls.Basic', 'QtQuick.Controls.impl', 'QtQuick.Layouts',
    'QtQuick.Shapes', 'QtQuick.Templates', 'QtQuick.Window',
)
EMBEDDED_MODULES = ('GxdeKit', 'Gxde.Native', 'Gxde.Desktop')
_PLUGINS = {
    'QtCore': 'qtqmlcoreplugin',
    'QtQml': 'qmlplugin',
    'QtQml.Models': 'modelsplugin',
    'QtQml.WorkerScript': 'workerscriptplugin',
    'QtQuick': 'qtquick2plugin',
    'QtQuick.Controls': 'qtquickcontrols2plugin',
    'QtQuick.Controls.Basic': 'qtquickcontrols2basicstyleplugin',
    'QtQuick.Controls.Basic.impl': 'qtquickcontrols2basicstyleimplplugin',
    'QtQuick.Controls.impl': 'qtquickcontrols2implplugin',
    'QtQuick.Layouts': 'qquicklayoutsplugin',
    'QtQuick.Shapes': 'qmlshapesplugin',
    'QtQuick.Templates': 'qtquicktemplates2plugin',
    'QtQuick.Window': 'quickwindowplugin',
}
# BusyIndicator.qml imports Basic.impl; Button.qml and MenuItem.qml import
# Controls.impl. These runtime imports are not in Basic's SDK qmldir.
_BASIC_IMPORTS = ('QtQuick.Controls.Basic.impl', 'QtQuick.Controls.impl')
_BASIC_SENTINELS = ('Button.qml', 'BusyIndicator.qml', 'MenuItem.qml')
_BASIC_IMAGES = ('images/check.png', 'images/arrow-indicator.png')
_IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z_0-9]*\Z')
_MODULE = re.compile(r'[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*\Z')
_VERSION = re.compile(r'\d+(?:\.\d+)?\Z')
_INVALID_NAME = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_RESERVED_NAME = re.compile(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', re.I)
_PATHS = {
    'Prefix': '.', 'Binaries': '.', 'Libraries': '.', 'Plugins': 'plugins',
    'QmlImports': 'qml', 'Translations': 'translations',
}


def _relative(value, origin):
    path = PurePosixPath(value)
    if (not value or path.is_absolute() or '..' in path.parts
            or any(char in value for char in ('\\', ':', '$', '\0'))
            or any(_INVALID_NAME.search(part) or part.endswith((' ', '.'))
                   or _RESERVED_NAME.match(part) for part in path.parts)):
        raise ValueError(f'{origin}: expected a stage-relative path, got {value!r}')
    # A normalized spelling is required; Windows must not choose an alias.
    if value not in (path.as_posix(), './'):
        raise ValueError(f'{origin}: ambiguous path {value!r}')
    return path.as_posix()


class _Stage:
    """Enumerate only the stage, without following links or reparse points."""

    def __init__(self, root):
        root = Path(root)
        info = root.lstat()
        self._reject_link(info, str(root))
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f'not a release directory: {root}')
        self.root = root.absolute()
        self.files = {}
        self.directories = {'.'}
        self.spellings = {}
        todo = [self.root]
        while todo:
            directory = todo.pop()
            with os.scandir(directory) as scan:
                entries = sorted(scan, key=lambda entry: entry.name)
            for entry in entries:
                path = Path(entry.path)
                name = path.relative_to(self.root).as_posix()
                if (_INVALID_NAME.search(entry.name) or entry.name.endswith((' ', '.'))
                        or _RESERVED_NAME.match(entry.name)):
                    raise ValueError(f'ambiguous Windows path: {name}')
                key = name.casefold()
                if key in self.spellings:
                    raise ValueError(f'case-ambiguous stage paths: {self.spellings[key]} and {name}')
                self.spellings[key] = name
                info = entry.stat(follow_symlinks=False)
                self._reject_link(info, name)
                if stat.S_ISDIR(info.st_mode):
                    self.directories.add(name)
                    todo.append(path)
                elif stat.S_ISREG(info.st_mode):
                    self.files[name] = info.st_size
                else:
                    raise ValueError(f'not a regular stage file or directory: {name}')
                basename = entry.name.casefold()
                if (basename in ('qt.conf', 'qt6.conf', 'qtquickcontrols2.conf')
                        and name != 'qt.conf'):
                    raise ValueError(f'unexpected Qt resolver override: {name}')
                if basename.endswith(('.exe.local', '.dll.local')):
                    raise ValueError(f'unexpected Windows local resolver override: {name}')
        for uri in EMBEDDED_MODULES:
            name = 'qml/' + uri.replace('.', '/')
            if name.casefold() in self.spellings:
                raise ValueError(f'local override of embedded module {uri}: {name}')

    @staticmethod
    def _reject_link(info, name):
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f'symlink/junction/reparse point is not a local stage member: {name}')

    def require(self, name, origin, *, directory=False):
        present = self.directories if directory else self.files
        if name not in present:
            actual = self.spellings.get(name.casefold())
            if actual is not None and actual != name:
                raise ValueError(f'{origin}: case mismatch for {name}: found {actual}')
            raise ValueError(f'{origin}: missing {"directory" if directory else "dependency"} {name}')
        if not directory and self.files[name] == 0:
            raise ValueError(f'{origin}: empty dependency {name}')
        return self.root / name


def _config(stage):
    path = stage.require('qt.conf', 'Qt runtime configuration')
    parser = configparser.ConfigParser(
        interpolation=None, strict=True, delimiters=('=',), empty_lines_in_values=False,
    )
    parser.optionxform = str
    try:
        parser.read_string(path.read_text(encoding='utf-8-sig'), source='qt.conf')
    except configparser.Error as error:
        raise ValueError(f'invalid qt.conf: {error}') from error
    if parser.defaults() or parser.sections() != ['Paths']:
        raise ValueError('qt.conf must contain only [Paths], without defaults or fallback settings')
    paths = dict(parser['Paths'])
    for key, value in _PATHS.items():
        if paths.get(key) != value:
            raise ValueError(f'qt.conf: expected {key}={value}; no redirected or developer fallback paths')
    if paths.keys() != _PATHS.keys():
        raise ValueError(f'qt.conf: unexpected resolver keys {sorted(paths.keys() - _PATHS.keys())}')
    stage.require('plugins', 'qt.conf Plugins', directory=True)
    stage.require('qml', 'qt.conf QmlImports', directory=True)
    # Translations are optional; the configured search directory is still local.
    if 'translations' in stage.spellings:
        stage.require('translations', 'qt.conf Translations', directory=True)


def _read_module(stage, uri):
    directory = 'qml/' + uri.replace('.', '/')
    name = directory + '/qmldir'
    path = stage.require(name, f'QML module {uri}')
    declared, plugins, requires, optional, resources = [], [], [], [], {}
    prefer = None
    flags = set()
    for number, line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
        row = line.partition('#')[0].split()
        if not row:
            continue
        origin = f'{name}:{number}'
        directive = row[0]
        fields = row[1:]
        if directive in ('optional', 'default'):
            if not fields or fields[0] not in ('import', 'plugin') or (directive == 'default' and fields[0] != 'import'):
                raise ValueError(f'{origin}: invalid {directive} directive')
            directive += ' ' + fields[0]
            fields = fields[1:]
        if directive == 'module':
            if len(fields) != 1 or not _MODULE.fullmatch(fields[0]):
                raise ValueError(f'{origin}: invalid module identity')
            declared.append(fields[0])
        elif directive in ('plugin', 'optional plugin'):
            if not 1 <= len(fields) <= 2 or not _IDENTIFIER.fullmatch(fields[0]):
                raise ValueError(f'{origin}: invalid runtime plugin declaration')
            sub = _relative(fields[1] if len(fields) == 2 else '.', origin)
            entry = str(PurePosixPath(directory) / sub / (fields[0] + '.dll'))
            stage.require(entry, f'{uri} runtime plugin {fields[0]}')
            plugins.append((fields[0], entry))
        elif directive in ('import', 'depends', 'default import', 'optional import'):
            if (not 1 <= len(fields) <= 2 or not _MODULE.fullmatch(fields[0])
                    or (len(fields) == 2 and fields[1] != 'auto' and not _VERSION.fullmatch(fields[1]))):
                raise ValueError(f'{origin}: invalid QML dependency {fields!r}')
            (optional if directive == 'optional import' else requires).append(fields[0])
        elif directive == 'prefer':
            if len(fields) != 1 or prefer is not None:
                raise ValueError(f'{origin}: invalid or duplicate prefer directive')
            prefer = fields[0]
            expected = '/qt-project.org/imports/' + uri.replace('.', '/') + '/'
            if prefer not in ('.', './', ':' + expected, 'qrc:' + expected):
                raise ValueError(f'{origin}: redirected QML prefer path {prefer!r}; expected this module locally or at :{expected}')
        elif directive in ('static', 'system', 'designersupported'):
            if fields:
                raise ValueError(f'{origin}: invalid {directive} declaration')
            flags.add(directive)
        elif directive in ('classname', 'linktarget', 'typeinfo'):
            if len(fields) != 1:
                raise ValueError(f'{origin}: invalid {directive} declaration')
            if directive == 'typeinfo':
                _relative(fields[0], origin)  # Tooling metadata, not a runtime dependency.
        else:
            component = fields if directive in ('singleton', 'internal') else row
            if (len(component) not in (2, 3) or not _IDENTIFIER.fullmatch(component[0])
                    or (len(component) == 3 and not _VERSION.fullmatch(component[1]))):
                raise ValueError(f'{origin}: unsupported qmldir declaration {line!r}')
            resource = _relative(component[-1], origin)
            if not resource.endswith(('.qml', '.js', '.mjs')):
                raise ValueError(f'{origin}: unsupported runtime QML resource {resource!r}')
            previous = resources.setdefault(component[0], resource)
            if previous != resource:
                raise ValueError(f'{origin}: ambiguous component {component[0]}: {previous}, {resource}')
    if declared != [uri]:
        raise ValueError(f'{name}: expected module {uri}, found {declared}')
    if uri == 'QML':
        if plugins or not {'static', 'system'} <= flags:
            raise ValueError(f'{name}: QML must be the SDK static system module')
    elif flags & {'static', 'system'}:
        raise ValueError(f'{name}: shared SDK module {uri} cannot use a static/system fallback')
    expected_plugin = _PLUGINS.get(uri)
    if expected_plugin is not None and [plugin for plugin, _ in plugins] != [expected_plugin]:
        raise ValueError(f'{name}: missing or mismatched runtime plugin {expected_plugin} for {uri}')
    if uri != 'QML' and not plugins and not resources:
        raise ValueError(f'{name}: no runtime plugin or QML resources for {uri}')
    return {
        'qmldir': name, 'plugins': [entry for _, entry in plugins],
        'requires': list(dict.fromkeys(requires)),
        'optionalImports': list(dict.fromkeys(optional)),
    }, prefer, resources


def _rcc_name(name):
    """Qt RCC name-table record (big-endian length, Qt resource hash, UTF-16)."""
    value = 0
    for char in name:
        value = (value << 4) + ord(char)
        value ^= (value & 0xf0000000) >> 23
        value &= 0x0fffffff
    encoded = name.encode('utf-16-be')
    return struct.pack('>HI', len(encoded) // 2, value) + encoded


def _resources(stage, uri, prefer, resources):
    files = sorted(set(resources.values()))
    if uri == 'QtQuick.Controls.Basic':
        for sentinel in _BASIC_SENTINELS:
            if resources.get(sentinel.removesuffix('.qml')) != sentinel:
                raise ValueError(f'{uri}: missing runtime component declaration {sentinel}')
    if not files:
        return None
    directory = 'qml/' + uri.replace('.', '/')
    if prefer in (None, '.', './'):
        for resource in files:
            stage.require(directory + '/' + resource, f'{uri} runtime QML resource')
        if uri == 'QtQuick.Controls.Basic':
            # The SDK's MenuItem uses qrc: image URLs even when its QML is loose.
            _basic_embedded(stage, _BASIC_IMAGES)
        return {'source': 'local', 'count': len(files)}
    if uri != 'QtQuick.Controls.Basic':
        raise ValueError(f'{uri}: unsupported embedded QML resource provider; cannot infer it from a DLL filename')
    provider = _basic_embedded(stage, (*files, *_BASIC_IMAGES))
    return {'source': 'embedded', 'provider': provider, 'count': len(files),
            'sentinels': list(_BASIC_SENTINELS)}


def _basic_embedded(stage, resources):
    """Check RCC records AND full compiled resource URLs, not DLL names alone.

    Qt's matched shared SDK puts Basic's QML/cache and image resources in its
    backing DLL, not its small QML plugin DLL. This is a resource-signature
    check, not a PE parser or a replacement for binary provenance validation.
    """
    provider = 'Qt6QuickControls2Basic.dll'
    path = stage.require(provider, 'QtQuick.Controls.Basic embedded resource provider')
    prefix = '/qt-project.org/imports/QtQuick/Controls/Basic/'
    with path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
        for component in ('qt-project.org', 'imports', 'QtQuick', 'Controls', 'Basic'):
            if image.find(_rcc_name(component)) < 0:
                raise ValueError(f'{provider}: missing QtQuick.Controls.Basic RCC namespace {component}')
        for resource in resources:
            url = prefix + resource
            if (any(image.find(_rcc_name(part)) < 0 for part in PurePosixPath(resource).parts)
                    or (image.find(url.encode('utf-16-le')) < 0 and image.find(url.encode('utf-8')) < 0)):
                raise ValueError(f'{provider}: missing QtQuick.Controls.Basic embedded resource {resource}')
    return provider


def audit_qt(root: Path) -> dict:
    """Audit a moved release using only its local directory; raise ValueError/OSError.

    Returns relative, JSON-serializable layout evidence. Environment variables,
    the caller's working directory (for an absolute root), and host SDKs are
    never consulted. This checks a stage, not an externally modified launch
    environment; PE loading/provenance must be audited separately.
    """
    stage = _Stage(root)
    _config(stage)
    stage.require('gxde-aios-desktop.exe', 'flat desktop executable')
    plugins = {
        'qpa': 'plugins/platforms/qwindows.dll',
        'svg': 'plugins/imageformats/qsvg.dll',
        'svgIcon': 'plugins/iconengines/qsvgicon.dll',
    }
    for role, path in plugins.items():
        stage.require(path, f'Qt {role} plugin')
    modules = {}
    todo = [(uri, 'product QML imports') for uri in reversed(REQUIRED_MODULES)]
    binaries = ['gxde-aios-desktop.exe', *plugins.values()]
    while todo:
        uri, parent = todo.pop()
        if uri in modules or uri in EMBEDDED_MODULES:
            continue
        try:
            module, prefer, resources = _read_module(stage, uri)
            if uri == 'QtQuick.Controls.Basic':
                module['requires'] = list(dict.fromkeys((*module['requires'], *_BASIC_IMPORTS)))
            resource_info = _resources(stage, uri, prefer, resources)
        except (ValueError, OSError) as error:
            raise ValueError(f'{parent} requires {uri}: {error}') from error
        if resource_info is not None:
            module['resources'] = resource_info
            if uri == 'QtQuick.Controls.Basic':
                binaries.append('Qt6QuickControls2Basic.dll')
        modules[uri] = module
        binaries.extend(module['plugins'])
        todo.extend((dependency, uri) for dependency in reversed(module['requires']))
    return {
        'config': 'qt.conf', 'pluginRoot': 'plugins', 'qmlRoot': 'qml',
        'plugins': plugins, 'modules': dict(sorted(modules.items())),
        'embeddedByProductBuild': list(EMBEDDED_MODULES),
        'runtimeStyle': 'GxdeKit', 'fallbackStyle': 'Basic',
        'binaryRoots': sorted(set(binaries)),
    }
