"""W5's installed GXTK7 layout v1: byte provenance, RCC contents and native closure.

No target library is loaded. The retained upstream manifest is input evidence,
not a signature or a claim that the QML engine registered these resources.
"""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil

from pe import read_imports
from qt_layout import _Stage, _read_module, _relative
from rcc import audit_resources

LAYOUT = 'share/gxde-gxtk7-cross/layout.json'
URI = 'QtQuick.Controls.Gxde'
MODULE = 'qml/QtQuick/Controls/Gxde'
RESOURCE_PREFIX = ':/qt-project.org/imports/QtQuick/Controls/Gxde/'
_SOURCES = {
    'GXTK7': {'url': 'https://github.com/GXDE-OS/GXTK7',
              'commit': 'c69c9a0e4ac39a3521f990e241ef0cd4adf71623',
              'tree': '188cd457af2019fbe1e86d3bc41acd89bf0daa8e', 'license': 'GPL-3.0-or-later'},
    'gxde-bernese': {'url': 'https://github.com/GXDE-OS/gxde-bernese',
                     'commit': 'dd60c1188281a88333e26158e75cb26ce12d376a',
                     'tree': '7131526b3e837adb01f5dd3c2850002a00a97cf4', 'license': 'GPL-3.0-or-later'},
    'QWindowKit': {'url': 'https://github.com/stdware/qwindowkit',
                   'commit': '7d6336a1e50e97cdb40bfcccc43c57ec84365445',
                   'tree': '9bbac0700d5761b69f833fd1baa7e468bec2a22a', 'license': 'Apache-2.0',
                   'vendoredIn': 'GXTK7:libs/qwindowkit'},
}
_NATIVE = {'plugin', 'backing', 'bernese'}
_NOTICES = {'gxtk7-license', 'gxtk7-copyright', 'bernese-license', 'bernese-copyright', 'qwindowkit-license'}
_ROLES = _NATIVE | _NOTICES | {'qmldir', 'typeinfo'}
_SOURCE_PREFIX = 'src/style/qml/gxde/'


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key {key!r}')
        result[key] = value
    return result


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_object)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f'{path.name}: invalid UTF-8 JSON: {error}') from error


def _fields(value, fields, origin):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError(f'{origin}: expected fields {sorted(fields)}')


def file_info(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return {'bytes': path.stat().st_size, 'sha256': digest.hexdigest()}


def _digest_fields(entry, origin):
    if (type(entry['bytes']) is not int or entry['bytes'] <= 0
            or not isinstance(entry['sha256'], str)
            or re.fullmatch('[0-9a-f]{64}', entry['sha256']) is None):
        raise ValueError(f'{origin}: invalid byte count or SHA-256')


def local_file(root, relative):
    """Reject Windows aliases, traversal, links and junctions before reading/copying."""
    relative = _relative(relative, 'installed member')
    root = Path(root)
    _Stage._reject_link(root.lstat(), str(root))
    path = root
    for part in PurePosixPath(relative).parts:
        path = path / part
        _Stage._reject_link(path.lstat(), relative)
    if not path.is_file():
        raise ValueError(f'{relative}: expected a regular installed file')
    return path


def stage_path(entry):
    # Windows loader dependencies belong beside the executable, not in SDK bin/.
    return PurePosixPath(entry['path']).name if entry['role'] in {'backing', 'bernese'} else entry['path']


def load_layout(root, architecture):
    if architecture not in ('x64', 'arm64'):
        raise ValueError(f'unsupported Windows target {architecture!r}; expected x64 or arm64')
    layout = read_json(local_file(root, LAYOUT))
    _fields(layout, ('schema', 'platform', 'architectures', 'qtVersion', 'module', 'sources', 'files', 'links', 'embedded'), LAYOUT)
    if layout['schema'] != 'gxde.gxtk7-cross.layout.v1' or layout['platform'] != 'windows':
        raise ValueError(f'{LAYOUT}: expected W5 Windows layout v1')
    expected_arch = 'x86_64' if architecture == 'x64' else 'arm64'
    if layout['architectures'] != [expected_arch]:
        raise ValueError(f'{LAYOUT}: expected native {architecture}, found architectures {layout["architectures"]!r}')
    if (not isinstance(layout['qtVersion'], str) or not re.fullmatch(r'6\.\d+\.\d+', layout['qtVersion'])
            or tuple(map(int, layout['qtVersion'].split('.'))) < (6, 10, 0)):
        raise ValueError(f'{LAYOUT}: expected Qt 6.10+ version')
    if layout['module'] != {'uri': URI, 'version': '1.0', 'directory': MODULE, 'resourcePrefix': RESOURCE_PREFIX}:
        raise ValueError(f'{LAYOUT}: wrong module/version/directory/resource prefix for {URI}')
    if layout['sources'] != _SOURCES:
        raise ValueError(f'{LAYOUT}: source commit/tree/license identities differ from the reviewed GXTK7/Bernese/QWindowKit pins')
    if layout['links'] != []:
        raise ValueError(f'{LAYOUT}: Windows installed members cannot use symbolic links')
    if not isinstance(layout['files'], list) or not isinstance(layout['embedded'], list):
        raise ValueError(f'{LAYOUT}: files and embedded must be arrays')
    roles, paths, destinations = set(), set(), set()
    for entry in layout['files']:
        _fields(entry, ('role', 'path', 'bytes', 'sha256'), f'{LAYOUT} member')
        role = entry['role']
        if not isinstance(role, str) or role not in _ROLES or role in roles:
            raise ValueError(f'{LAYOUT}: unknown or duplicate member role {role!r}')
        relative = _relative(entry['path'], role)
        path = PurePosixPath(relative)
        if role in {'backing', 'bernese'}:
            valid = path.parent.as_posix() == 'bin' and path.suffix.lower() == '.dll'
        elif role == 'plugin':
            valid = path.parent.as_posix() == MODULE and path.suffix.lower() == '.dll'
        elif role == 'qmldir':
            valid = relative == MODULE + '/qmldir'
        elif role == 'typeinfo':
            valid = path.parent.as_posix() == MODULE and path.suffix == '.qmltypes'
        else:
            valid = path.parent.as_posix() == 'share/doc/gxde-gxtk7-cross'
        if not valid:
            raise ValueError(f'{role}: invalid installed location {relative!r}')
        destination = stage_path(entry).casefold()
        if relative.casefold() in paths or destination in destinations:
            raise ValueError(f'{role}: colliding installed/staged path {relative!r}')
        _digest_fields(entry, relative)
        roles.add(role)
        paths.add(relative.casefold())
        destinations.add(destination)
    if roles != _ROLES:
        raise ValueError(f'{LAYOUT}: missing installed roles {sorted(_ROLES - roles)}')
    resources = set()
    for entry in layout['embedded']:
        _fields(entry, ('source', 'url', 'bytes', 'sha256'), f'{LAYOUT} embedded input')
        source = _relative(entry['source'], 'embedded source')
        if not source.startswith(_SOURCE_PREFIX):
            raise ValueError(f'embedded source escapes the upstream QML tree: {source}')
        name = source.removeprefix(_SOURCE_PREFIX)
        if (PurePosixPath(name).suffix not in ('.qml', '.png', '.svg')
                or entry['url'] != RESOURCE_PREFIX + name or name.casefold() in resources):
            raise ValueError(f'{source}: invalid or duplicate embedded resource URL {entry["url"]!r}')
        _digest_fields(entry, source)
        resources.add(name.casefold())
    for required in ('GXMainWindow.qml', 'GXSettingsDialog.qml', 'GXAbstractDialog.qml'):
        if required.casefold() not in resources:
            raise ValueError(f'{LAYOUT}: missing genuine embedded resource {required}')
    if not any(PurePosixPath(entry['source']).suffix in ('.png', '.svg') for entry in layout['embedded']):
        raise ValueError(f'{LAYOUT}: missing embedded upstream PNG/SVG assets')
    return layout


class _Members:
    def __init__(self, root, files):
        self.root = root
        self.files = files

    def require(self, name, origin):
        if name not in self.files:
            raise ValueError(f'{origin}: unlisted installed dependency {name}')
        return local_file(self.root, name)


def audit_gxtk7(root, architecture, *, installed=False):
    root = Path(root)
    layout = load_layout(root, architecture)
    members, roles = [], {}
    for entry in layout['files']:
        relative = entry['path'] if installed else stage_path(entry)
        path = local_file(root, relative)
        if file_info(path) != {key: entry[key] for key in ('bytes', 'sha256')}:
            raise ValueError(f'{entry["role"]}: installed manifest hash/size mismatch for {relative}')
        member = {**entry, 'installedPath': entry['path'], 'path': relative}
        members.append(member)
        roles[entry['role']] = member
    native_imports = {role: read_imports(root / roles[role]['path'], architecture) for role in sorted(_NATIVE)}
    for parent, dependency in (('plugin', 'backing'), ('backing', 'bernese')):
        name = PurePosixPath(roles[dependency]['path']).name.casefold()
        if name not in native_imports[parent]:
            raise ValueError(f'{roles[parent]["path"]}: missing genuine {dependency} PE dependency {name}')
    module, prefer, resources = _read_module(_Members(root, {entry['path'] for entry in members}), URI)
    if module['plugins'] != [roles['plugin']['path']] or prefer not in (RESOURCE_PREFIX, 'qrc' + RESOURCE_PREFIX):
        raise ValueError(f'{URI}: qmldir must name the manifest plugin and prefer its embedded resource namespace')
    if module['typeinfo'] != [roles['typeinfo']['path']]:
        raise ValueError(f'{URI}: qmldir must name the manifest typeinfo {roles["typeinfo"]["path"]}')
    declarations = {path for alternatives in resources.values() for path in alternatives}
    authored = {entry['source'].removeprefix(_SOURCE_PREFIX) for entry in layout['embedded']}
    for name in declarations:
        if name not in authored:
            raise ValueError(f'{URI}: qmldir resource {name} is missing from the installed embedded inventory')
    for name in ('GXMainWindow', 'GXSettingsDialog', 'GXAbstractDialog'):
        if name + '.qml' not in resources.get(name, ()):
            raise ValueError(f'{URI}: missing genuine qmldir export {name}')
    typeinfo = (root / roles['typeinfo']['path']).read_text(encoding='utf-8')
    if not re.search(r'QtQuick\.Controls\.Gxde/GxdeTheme\s+1\.0', typeinfo):
        raise ValueError(f'{roles["typeinfo"]["path"]}: missing native GxdeTheme 1.0 export')
    imports, resource_members = audit_resources(root / roles['backing']['path'], layout['embedded'], architecture)
    return {
        'manifest': LAYOUT, 'schema': layout['schema'], 'module': layout['module'],
        'architecture': architecture, 'qtVersion': layout['qtVersion'], 'sources': layout['sources'],
        'files': members, 'binaryRoots': [roles[role]['path'] for role in sorted(_NATIVE)],
        'qmlImports': sorted((set(imports) | set(module['requires'])) - {URI}),
        'resources': {'source': 'embedded', 'provider': roles['backing']['path'],
                      'count': len(layout['embedded']), 'verification': 'registered-RCC-tree-offsets-and-content-SHA256',
                      'members': resource_members, 'registrationArgumentsVerified': True, 'registrationExecuted': False},
        'licenses': [roles[role]['path'] for role in sorted(_NOTICES)],
        'qwindowkitLinkage': 'static (W5 build contract; not a separate runtime DLL)',
    }


def stage_gxtk7(prefix, stage, architecture):
    evidence = audit_gxtk7(prefix, architecture, installed=True)
    for member in evidence['files']:
        destination = stage_path(member)
        path = stage / destination
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise ValueError(f'GXTK7 destination already exists: {destination}')
        shutil.copyfile(local_file(prefix, member['installedPath']), path)
    manifest = stage / LAYOUT
    manifest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(local_file(prefix, LAYOUT), manifest)
    return evidence
