"""Offline Qt 6.10 Windows layout audit; never imports Qt or executes a target.

The product embeds Gxde.Native/Gxde.Desktop; genuine QtQuick.Controls.Gxde is
deployed from W5's installed manifest. Basic remains an upstream Gxde import.
PE architecture, imports and SDK provenance are verified separately.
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
    'QtQuick.Controls.Gxde', 'QtQuick.Controls.Basic', 'QtQuick.Controls.impl', 'QtQuick.Layouts',
    'QtQuick.Shapes', 'QtQuick.Templates', 'QtQuick.Window',
)
EMBEDDED_MODULES = ('Gxde.Native', 'Gxde.Desktop')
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
_QML_IMPORT = re.compile(rb'^\s*import\s+([A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*)\b', re.M)
_INVALID_NAME = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_RESERVED_NAME = re.compile(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', re.I)
_PATHS = {
    'Prefix': '.', 'Binaries': '.', 'Libraries': '.', 'Plugins': 'plugins',
    'QmlImports': 'qml', 'Translations': 'translations',
}


def _relative(value, origin):
    if not isinstance(value, str):
        raise ValueError(f'{origin}: expected a stage-relative path string')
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


def _qml_imports(content):
    """Use the same URI extraction for mapped SDK QML and deployed helper QML."""
    return {match[1].decode('ascii') for match in _QML_IMPORT.finditer(content)}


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
        if 'qml/gxdekit' in self.spellings:
            raise ValueError('obsolete GxdeKit override: deploy the genuine QtQuick.Controls.Gxde module')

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
    declared, plugins, requires, optional, resources, typeinfo = [], [], [], [], {}, []
    resource_bases = {}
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
                typeinfo.append(str(PurePosixPath(directory) / _relative(fields[0], origin)))
        else:
            component = fields if directive in ('singleton', 'internal') else row
            if (len(component) not in (2, 3) or not _IDENTIFIER.fullmatch(component[0])
                    or (len(component) == 3 and not _VERSION.fullmatch(component[1]))):
                raise ValueError(f'{origin}: unsupported qmldir declaration {line!r}')
            resource = _relative(component[-1], origin)
            if not resource.endswith(('.qml', '.js', '.mjs')):
                raise ValueError(f'{origin}: unsupported runtime QML resource {resource!r}')
            # Qt's own qmldirs export file-selector alternatives under the
            # same type name (for example Dialogs.quickimpl's +Fusion files).
            # Keep every alternative, while rejecting unrelated definitions.
            parts = resource.split('/')
            base = '/'.join([*(part for part in parts[:-1] if not part.startswith('+')), parts[-1]])
            previous = resource_bases.setdefault(component[0], base)
            if previous != base:
                raise ValueError(f'{origin}: ambiguous component {component[0]}: {previous}, {resource}')
            resources.setdefault(component[0], set()).add(resource)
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
        'qmldir': name, 'plugins': [entry for _, entry in plugins], 'typeinfo': typeinfo,
        'requires': list(dict.fromkeys(requires)),
        'optionalImports': list(dict.fromkeys(optional)),
    }, prefer, resources


def _source_imports(stage, uri, resources):
    imports = set()
    directory = 'qml/' + uri.replace('.', '/') + '/'
    for alternatives in resources.values():
        for resource in alternatives:
            name = directory + resource
            if resource.endswith('.qml') and name in stage.files:
                imports.update(_qml_imports(stage.require(name, f'{uri} QML source').read_bytes()))
    return sorted(imports)


def _rcc_name(name):
    """Qt RCC name-table record (big-endian length, Qt resource hash, UTF-16)."""
    encoded = name.encode('utf-16-be')
    value = 0
    for (unit,) in struct.iter_unpack('>H', encoded):
        value = (value << 4) + unit
        value ^= (value & 0xf0000000) >> 23
        value &= 0x0fffffff
    return struct.pack('>HI', len(encoded) // 2, value) + encoded


def _resources(stage, uri, prefer, resources, module, gxtk7, pe):
    files = sorted({path for alternatives in resources.values() for path in alternatives})
    if uri == 'QtQuick.Controls.Gxde':
        if prefer not in (':/qt-project.org/imports/QtQuick/Controls/Gxde/', 'qrc:/qt-project.org/imports/QtQuick/Controls/Gxde/'):
            raise ValueError(f'{uri}: requires the genuine embedded backing library, not loose replacement QML')
        return gxtk7['resources']
    if uri == 'QtQuick.Controls.Basic':
        for sentinel in _BASIC_SENTINELS:
            if sentinel not in resources.get(sentinel.removesuffix('.qml'), ()):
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
        provider = _qt_embedded(stage, uri, files, module['plugins'], pe)
        return {'source': 'embedded', 'provider': provider, 'count': len(files)}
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


def _qt_embedded(stage, uri, resources, plugins, pe):
    # Resolve backing providers through the actual plugin import graph, not a
    # guessed DLL-name convention (e.g. QtQuick.Dialogs.quickimpl).
    images = {PurePosixPath(image['path']).name.casefold(): image for image in pe['images']}
    todo, seen = [PurePosixPath(path).name.casefold() for path in plugins], set()
    candidates = []
    prefix = '/qt-project.org/imports/' + uri.replace('.', '/') + '/'
    records = {_rcc_name(part) for part in PurePosixPath(prefix).parts if part != '/'}
    for resource in resources:
        records.update(_rcc_name(part) for part in PurePosixPath(resource).parts)
    while todo:
        name = todo.pop()
        if name in seen or name not in images:
            continue
        seen.add(name)
        image_info = images[name]
        todo.extend(image_info['imports'])
        path = stage.require(image_info['path'], f'{uri} embedded resource provider')
        with path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
            if (all(image.find(record) >= 0 for record in records)
                    and all(image.find((prefix + resource).encode('utf-8')) >= 0
                            or image.find((prefix + resource).encode('utf-16-le')) >= 0 for resource in resources)):
                candidates.append(image_info['path'])
    if len(candidates) != 1:
        raise ValueError(f'{uri}: expected one PE-linked RCC resource provider for {resources}, found {candidates}')
    return candidates[0]


def audit_qt(root: Path, gxtk7: dict, pe: dict, retained_imports=None) -> dict:
    """Audit a moved release using only its local directory; raise ValueError/OSError.

    Returns relative, JSON-serializable layout evidence. Environment variables,
    the caller's working directory (for an absolute root), and host SDKs are
    never consulted. This checks a stage, not an externally modified launch
    environment; PE loading/provenance must be audited separately.
    """
    stage = _Stage(root)
    _config(stage)
    executable = stage.require('gxde-aios-desktop.exe', 'flat desktop executable')
    with executable.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
        if image.find(_rcc_name('GxdeKit')) >= 0:
            raise ValueError('gxde-aios-desktop.exe: obsolete embedded GxdeKit; rebuild the migrated application')
    plugins = {
        'qpa': 'plugins/platforms/qwindows.dll',
        'svg': 'plugins/imageformats/qsvg.dll',
        'svgIcon': 'plugins/iconengines/qsvgicon.dll',
    }
    for role, path in plugins.items():
        stage.require(path, f'Qt {role} plugin')
    modules = {}
    imports = tuple(dict.fromkeys((*REQUIRED_MODULES, *gxtk7['qmlImports'])))
    todo = [(uri, 'product/upstream QML imports') for uri in reversed(imports)]
    binaries = ['gxde-aios-desktop.exe', *plugins.values(), *gxtk7['binaryRoots']]
    while todo:
        uri, parent = todo.pop()
        if uri in modules or uri in EMBEDDED_MODULES:
            continue
        try:
            module, prefer, resources = _read_module(stage, uri)
            if uri == 'QtQuick.Controls.Basic':
                module['requires'] = list(dict.fromkeys((*module['requires'], *_BASIC_IMPORTS)))
            resource_info = _resources(stage, uri, prefer, resources, module, gxtk7, pe)
            if retained_imports is not None and uri != 'QtQuick.Controls.Gxde':
                record = retained_imports.get(uri)
                if record is None:
                    raise ValueError(f'{uri}: missing retained matching-kit QML dependencies')
                expected = {'qml/' + uri.replace('.', '/') + '/' + name
                            for alternatives in resources.values() for name in alternatives if name.endswith('.qml')}
                if {source['path'] for source in record['sources']} != expected:
                    raise ValueError(f'{uri}: retained source inventory differs from declared QML resources')
                source_imports = {dependency for source in record['sources'] for dependency in source['imports']}
                if record['imports'] != sorted(set(module['requires']) | source_imports):
                    raise ValueError(f'{uri}: inconsistent retained QML dependency union')
                module['sourceImports'] = sorted(source_imports)
            else:
                module['sourceImports'] = _source_imports(stage, uri, resources)
            module['requires'] = list(dict.fromkeys((*module['requires'], *module['sourceImports'])))
        except (ValueError, OSError) as error:
            raise ValueError(f'{parent} requires {uri}: {error}') from error
        if resource_info is not None:
            module['resources'] = resource_info
            if resource_info.get('provider'):
                binaries.append(resource_info['provider'])
        modules[uri] = module
        binaries.extend(module['plugins'])
        todo.extend((dependency, uri) for dependency in reversed(module['requires']))
    if retained_imports is not None and set(retained_imports) != set(modules) - {'QtQuick.Controls.Gxde'}:
        raise ValueError('retained Qt QML dependency modules differ from the required runtime closure')
    return {
        'config': 'qt.conf', 'pluginRoot': 'plugins', 'qmlRoot': 'qml',
        'plugins': plugins, 'modules': dict(sorted(modules.items())),
        'embeddedByProductBuild': list(EMBEDDED_MODULES),
        'helperImportsRetained': retained_imports is not None,
        'runtimeStyle': 'QtQuick.Controls.Gxde', 'upstreamRequiredStyles': ['QtQuick.Controls.Basic'],
        'binaryRoots': sorted(set(binaries)),
    }
