"""Consume W1's installed arm64 SDK inventory without discovering ambient toolkits."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil

from macho import inspect
from qt_layout import local, relative_path

LAYOUT = Path('share/gxde-gxtk7-cross/layout.json')
BUNDLE_LAYOUT = Path('Resources/gxde-gxtk7-cross/layout.json')
BINDING = Path('Resources/gxde-gxtk7-cross/binding.json')
MODULE = 'qml/QtQuick/Controls/Gxde'
RCC = ':/qt-project.org/imports/QtQuick/Controls/Gxde/'
NATIVE = {'plugin', 'backing', 'bernese'}
NOTICES = {'gxtk7-license': 'GXTK7-COPYING', 'gxtk7-copyright': 'GXTK7-copyright',
           'bernese-license': 'Bernese-LICENSE', 'bernese-copyright': 'Bernese-copyright',
           'qwindowkit-license': 'QWindowKit-LICENSE'}
ROLES = NATIVE | set(NOTICES) | {'qmldir', 'typeinfo'}
SOURCES = {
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


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(',', ':')).encode('ascii')).hexdigest()


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key: {key}')
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_pairs)


def _relative(value, label):
    if not isinstance(value, str):
        raise ValueError(f'{label}: expected a relative file path')
    path = relative_path(value, label)
    if path.as_posix() != value or value == '.' or not path.parts:
        raise ValueError(f'{label}: expected a canonical relative file path')
    return path


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def _file_record(record, fields, label):
    if (not isinstance(record, dict) or set(record) != fields
            or type(record.get('bytes')) is not int or record['bytes'] <= 0
            or not _digest(record.get('sha256'))):
        raise ValueError(f'{label}: expected exact file identity, positive size and SHA-256')


def bundle_path(value, role):
    path = _relative(value, 'toolkit member')
    if role in ('backing', 'bernese') and path.suffix == '.dylib':
        return Path('Frameworks') / path.name
    if role == 'plugin' and path.parent == PurePosixPath(MODULE) and path.suffix == '.dylib':
        return Path('PlugIns/quick') / path.name
    if role in ('qmldir', 'typeinfo') and path.parent == PurePosixPath(MODULE):
        return Path('Resources') / path
    if role in NOTICES and path == PurePosixPath('share/doc/gxde-gxtk7-cross') / NOTICES[role]:
        return Path('Resources') / path
    raise ValueError(f'unsupported macOS toolkit role/location: {role}: {value}')


def load_layout(path):
    doc = read_json(path)
    if (not isinstance(doc, dict) or doc.get('schema') != 'gxde.gxtk7-cross.layout.v1'
            or doc.get('platform') != 'macos'
            or set(doc) != {'schema', 'platform', 'architectures', 'qtVersion', 'module',
                            'sources', 'files', 'links', 'embedded'}):
        raise ValueError('expected W1 gxde.gxtk7-cross.layout.v1 for macos')
    if doc.get('architectures') != ['arm64']:
        raise ValueError('toolkit layout must declare exactly the arm64 product architecture')
    if not isinstance(doc.get('qtVersion'), str) or not re.fullmatch(r'6\.10\.\d+', doc['qtVersion']):
        raise ValueError('toolkit layout must declare Qt 6.10.x')
    if doc.get('module') != {'uri': 'QtQuick.Controls.Gxde', 'version': '1.0',
                             'directory': MODULE, 'resourcePrefix': RCC}:
        raise ValueError('toolkit layout has an incompatible QML module or RCC prefix')
    if doc.get('sources') != SOURCES:
        raise ValueError('toolkit source pins/licenses do not match the reviewed GXTK7/Bernese/QWindowKit sources')
    records = doc.get('files')
    if not isinstance(records, list):
        raise ValueError('toolkit layout is missing files')
    roles, paths, destinations = {}, set(), set()
    for record in records:
        _file_record(record, {'role', 'path', 'bytes', 'sha256'}, 'toolkit file')
        role = record['role']
        path = _relative(record['path'], 'toolkit file')
        if not isinstance(role, str) or role not in ROLES or role in roles or str(path) in paths:
            raise ValueError('toolkit layout has a missing, duplicate or unsupported file role/path')
        if role == 'qmldir' and path.name != 'qmldir':
            raise ValueError('toolkit descriptor must be named qmldir')
        if role == 'typeinfo' and path.suffix != '.qmltypes':
            raise ValueError('toolkit typeinfo must be a .qmltypes file')
        if role in NATIVE and path.suffix != '.dylib':
            raise ValueError(f'{role}: expected a declared .dylib member')
        destination = bundle_path(str(path), role).as_posix().casefold()
        if destination in destinations:
            raise ValueError(f'toolkit members collide at bundle destination: {destination}')
        destinations.add(destination)
        roles[role] = record
        paths.add(str(path))
    if set(roles) != ROLES:
        raise ValueError('toolkit layout is missing roles: ' + ', '.join(sorted(ROLES - set(roles))))
    links = doc.get('links')
    if not isinstance(links, list):
        raise ValueError('toolkit layout is missing links')
    aliases = {}
    for link in links:
        if (not isinstance(link, dict) or set(link) != {'role', 'path', 'target'}
                or not isinstance(link.get('role'), str) or link['role'] not in NATIVE):
            raise ValueError('invalid toolkit link role/record')
        path = _relative(link['path'], 'toolkit link')
        target = _relative(link['target'], 'toolkit link target')
        if (len(target.parts) != 1 or path.parent != PurePosixPath(roles[link['role']]['path']).parent
                or str(path) in paths):
            raise ValueError('toolkit link must stay within its declared native directory')
        aliases[str(path)] = (str(path.parent / target), link['role'])
        destination = bundle_path(str(path), link['role']).as_posix().casefold()
        if destination in destinations:
            raise ValueError(f'toolkit members collide at bundle destination: {destination}')
        destinations.add(destination)
        paths.add(str(path))
    for name, (target, role) in aliases.items():
        seen = {name}
        while target in aliases:
            if target in seen or aliases[target][1] != role:
                raise ValueError('cyclic or cross-role toolkit link')
            seen.add(target)
            target = aliases[target][0]
        if target != roles[role]['path']:
            raise ValueError('toolkit link does not identify its declared native file')
    embedded = doc.get('embedded')
    if not isinstance(embedded, list) or not embedded:
        raise ValueError('toolkit layout has no embedded QML/resources')
    urls = set()
    for entry in embedded:
        _file_record(entry, {'source', 'url', 'bytes', 'sha256'}, 'embedded resource')
        source = _relative(entry['source'], 'embedded source')
        if not source.is_relative_to('src/style/qml/gxde') or source.suffix not in ('.qml', '.png', '.svg'):
            raise ValueError(f'invalid embedded source: {source}')
        expected_url = RCC + source.relative_to('src/style/qml/gxde').as_posix()
        if entry['url'] != expected_url or expected_url in urls:
            raise ValueError('invalid or duplicate toolkit RCC resource URL')
        urls.add(expected_url)
    required = {'ApplicationWindow.qml', 'GXMainWindow.qml', 'GXAbstractDialog.qml', 'GXSettingsDialog.qml'}
    if not {RCC + name for name in required}.issubset(urls) or not any(u.endswith(('.png', '.svg')) for u in urls):
        raise ValueError('toolkit layout is missing required upstream QML or image resources')
    return doc, roles


def _descriptor(path, roles, doc):
    rows = [line.partition('#')[0].split() for line in path.read_text(encoding='utf-8').splitlines()]
    rows = [row for row in rows if row]
    if [row[1:] for row in rows if row[0] == 'module'] != [['QtQuick.Controls.Gxde']]:
        raise ValueError('toolkit qmldir does not declare QtQuick.Controls.Gxde')
    if [row[1:] for row in rows if row[0] == 'prefer'] != [[RCC]]:
        raise ValueError('toolkit qmldir must prefer its upstream RCC resource prefix')
    plugins = [row[2:] if row[0] == 'optional' else row[1:] for row in rows
               if row[0] == 'plugin' or row[:2] == ['optional', 'plugin']]
    if (len(plugins) != 1 or len(plugins[0]) not in (1, 2)
            or not re.fullmatch(r'[A-Za-z_]\w*', plugins[0][0], re.ASCII)
            or (len(plugins[0]) == 2 and plugins[0][1] != '.')):
        raise ValueError('toolkit qmldir must declare one dynamic local QML plugin')
    plugin_files = {roles['plugin']['path']} | {r['path'] for r in doc['links'] if r['role'] == 'plugin'}
    if MODULE + '/lib' + plugins[0][0] + '.dylib' not in plugin_files:
        raise ValueError('toolkit QML plugin does not match its authoritative plugin file/aliases')
    if [row[1:] for row in rows if row[0] == 'typeinfo'] != [[PurePosixPath(roles['typeinfo']['path']).name]]:
        raise ValueError('toolkit qmldir typeinfo does not match the layout')
    imports = [row[1] for row in rows if row[0] in ('import', 'depends') and len(row) >= 2]
    if 'QtQuick.Controls.Basic' not in imports:
        raise ValueError('toolkit qmldir is missing the upstream QtQuick.Controls.Basic import')
    urls = {entry['url'] for entry in doc['embedded']}
    for row in rows:
        if row[-1].endswith('.qml') and RCC + row[-1] not in urls:
            raise ValueError('toolkit qmldir refers to an uninventoried RCC resource: ' + row[-1])


def _plugin_import_links(roles, links):
    for item in (roles['plugin'], *links):
        if item['role'] == 'plugin':
            entry = Path('Resources') / item['path']
            yield entry, os.path.relpath(bundle_path(item['path'], 'plugin'), entry.parent)


def _members(root, doc, roles, *, deployed, binding=None):
    paths, native = {}, {}
    for role, record in roles.items():
        relative = bundle_path(record['path'], role) if deployed else Path(record['path'])
        path = local(root, root / relative)
        if path != root / relative:
            raise ValueError(f'{role}: files must identify the final regular toolkit member')
        paths[role] = path
        if role in NATIVE:
            image = inspect(path, fingerprint_payload=True)
            kinds = ('dylib', 'bundle') if role == 'plugin' else ('dylib',)
            if image is None or image.kind not in kinds:
                raise ValueError(f'{role}: expected an arm64 macOS toolkit image')
            if image.architectures != ('arm64',):
                raise ValueError(f'{role}: expected a single arm64 slice matching the toolkit layout')
            if deployed:
                if binding['nativePayloadSha256'][record['path']] != image.payload_sha256:
                    raise ValueError(f'{role}: native sections differ from the executable-bound toolkit input')
            elif image.kind == 'dylib':
                names = {Path(record['path']).name} | {Path(link['path']).name for link in doc['links'] if link['role'] == role}
                if image.install_id not in {'@rpath/' + name for name in names}:
                    raise ValueError(f'{role}: SDK dylib install name must use @rpath and a declared file/alias')
            native[record['path']] = image.payload_sha256
        if not deployed or role not in NATIVE:
            if path.stat().st_size != record['bytes'] or sha(path) != record['sha256']:
                raise ValueError(f'{role}: installed bytes/SHA-256 do not match the authoritative toolkit layout')
    for link in doc['links']:
        relative = bundle_path(link['path'], link['role']) if deployed else Path(link['path'])
        path = root / relative
        if not path.is_symlink() or os.readlink(path) != link['target']:
            raise ValueError(f'toolkit link does not match layout: {relative}')
        if local(root, path) != paths[link['role']]:
            raise ValueError(f'toolkit link leaves its declared image: {relative}')
    if deployed:
        for entry, target in _plugin_import_links(roles, doc['links']):
            link = root / entry
            if not link.is_symlink() or os.readlink(link) != target or local(root, link) != paths['plugin']:
                raise ValueError(f'toolkit QML entry does not link to the bound plugin: {entry}')
    module_files = {r['path'] for r in doc['files']} | {r['path'] for r in doc['links']}
    module_root = root / (Path('Resources') / MODULE if deployed else Path(MODULE))
    for path in module_root.rglob('*'):
        source_path = MODULE + '/' + path.relative_to(module_root).as_posix()
        if path.is_dir():
            if not any(PurePosixPath(member).is_relative_to(source_path) for member in module_files):
                raise ValueError(f'uninventoried toolkit module directory: {source_path}')
        elif source_path not in module_files:
            raise ValueError(f'uninventoried toolkit module member or loose imitation resource: {source_path}')
    _descriptor(paths['qmldir'], roles, doc)
    return paths, native


def inspect_install(prefix):
    root = Path(prefix).resolve(strict=True)
    layout_path = local(root, root / LAYOUT)
    doc, roles = load_layout(layout_path)
    paths, native = _members(root, doc, roles, deployed=False)
    binding = {'architecture': 'arm64', 'layoutSha256': sha(layout_path), 'nativePayloadSha256': native}
    library_dirs = tuple(dict.fromkeys(paths[role].parent for role in ('backing', 'bernese')))
    return {'root': root, 'layout': layout_path, 'document': doc, 'roles': roles, 'paths': paths,
            'binding': binding, 'fingerprint': fingerprint(binding), 'library_dirs': library_dirs}


def _destination(contents, relative):
    parent = contents
    for part in relative.parent.parts:
        parent /= part
        if parent.is_symlink():
            raise ValueError(f'non-local toolkit staging directory: {parent.relative_to(contents)}')
        parent.mkdir(exist_ok=True)
    return contents / relative


def _replace_file(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        raise ValueError(f'expected a toolkit file destination: {path}')


def _staging_root(contents):
    contents = Path(contents)
    if contents.is_symlink() or not contents.is_dir():
        raise ValueError('missing or non-local toolkit staging Contents directory')
    return contents.resolve(strict=True)


def _copy_member(toolkit, contents, role):
    target = _destination(contents, bundle_path(toolkit['roles'][role]['path'], role))
    _replace_file(target)
    shutil.copy2(toolkit['paths'][role], target)
    return target


def stage_toolkit_native(toolkit, contents):
    """Expose the Mach-O images to macdeployqt without creating a QML import directory."""
    contents = _staging_root(contents)
    for role in sorted(NATIVE):
        target = _copy_member(toolkit, contents, role)
        target.chmod(target.stat().st_mode | 0o200)
    for link in toolkit['document']['links']:
        target = _destination(contents, bundle_path(link['path'], link['role']))
        _replace_file(target)
        target.symlink_to(link['target'])


def stage_toolkit_import(toolkit, contents):
    """Install the declared Gxde import after Qt has populated its parent modules."""
    contents = _staging_root(contents)
    # Replace only the declared toolkit module and notices, never the SDK wholesale.
    for folder in (Path('Resources') / MODULE, Path('Resources/share/doc/gxde-gxtk7-cross')):
        path = _destination(contents, folder)
        if path.is_symlink():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)
    for role in toolkit['roles']:
        if role not in NATIVE:
            _copy_member(toolkit, contents, role)
    for entry, target in _plugin_import_links(toolkit['roles'], toolkit['document']['links']):
        _destination(contents, entry).symlink_to(target)
    target = _destination(contents, BUNDLE_LAYOUT)
    _replace_file(target)
    shutil.copy2(toolkit['layout'], target)
    target = _destination(contents, BINDING)
    _replace_file(target)
    target.write_text(json.dumps(toolkit['binding'], sort_keys=True, indent=2) + '\n', encoding='utf-8')


def audit_toolkit(contents, image):
    contents = Path(contents).resolve(strict=True)
    layout_path = local(contents, contents / BUNDLE_LAYOUT)
    doc, roles = load_layout(layout_path)
    binding = read_json(local(contents, contents / BINDING))
    if (not isinstance(binding, dict) or set(binding) != {'architecture', 'layoutSha256', 'nativePayloadSha256'}
            or binding.get('architecture') != 'arm64' or binding.get('layoutSha256') != sha(layout_path)
            or not isinstance(binding.get('nativePayloadSha256'), dict)
            or set(binding['nativePayloadSha256']) != {roles[r]['path'] for r in NATIVE}
            or any(not _digest(v) for v in binding['nativePayloadSha256'].values())):
        raise ValueError('invalid executable-bound toolkit inventory')
    if not image.gxtk7_fingerprint or image.gxtk7_fingerprint != fingerprint(binding):
        raise ValueError('main executable has no matching genuine-toolkit build-time fingerprint; use a fresh build')
    paths, _ = _members(contents, doc, roles, deployed=True, binding=binding)
    short = lambda path: path.relative_to(contents).as_posix()
    receipt = {'layout': BUNDLE_LAYOUT.as_posix(), 'layoutSha256': binding['layoutSha256'],
               'fingerprint': image.gxtk7_fingerprint, 'sources': doc['sources'], 'qtVersion': doc['qtVersion'],
               'module': doc['module'], 'files': {r: short(p) for r, p in paths.items()},
               'embedded': doc['embedded'],
               'resourceCheck': 'W1 RCC input inventory bound to installed native sections; no QML executed'}
    return receipt, paths


def audit_toolkit_links(receipt, links):
    graph = {}
    for edge in links['loads']:
        graph.setdefault(edge['from'], set()).add(edge['resolved'])

    def reaches(source, target):
        pending, seen = [source], set()
        while pending:
            item = pending.pop()
            if item == target:
                return True
            if item not in seen:
                seen.add(item)
                pending.extend(graph.get(item, ()))
        return False

    files = receipt['files']
    for source, target in (('plugin', 'backing'), ('backing', 'bernese')):
        if not reaches(files[source], files[target]):
            raise ValueError(f'toolkit {source} does not load the declared {target} image')
