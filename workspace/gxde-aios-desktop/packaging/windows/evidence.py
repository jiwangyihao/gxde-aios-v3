"""Retained Windows staging evidence, verified without the original SDK or prefix.

This inventory binds bytes and relative source identities. It is not a signed
attestation: a distributor must authenticate the complete package separately.
"""
from pathlib import PurePosixPath, PureWindowsPath
import hashlib
import json
import re

from gxtk7 import LAYOUT, URI, _digest_fields, _fields, _object, file_info, local_file, read_json, stage_path
from qt_layout import _Stage, _relative, _read_module, _qml_imports, _MODULE, REQUIRED_MODULES, EMBEDDED_MODULES
from pe import audit_pe

RECEIPT = 'share/gxde-aios/windows-deployment.json'
# Source identities are relative to workspace/, the desktop source's parent.
PRESET_NOTICES = {
    'licenses/alibaba-presets/' + name: 'gxde-aios-plugins/packages/workspace/' + name
    for name in ('LICENSE-alibaba-presets.txt', 'NOTICE-alibaba-presets-upstream.txt', 'NOTICE-alibaba-presets.txt')
}


def qt_translation_outputs(stage, qt, qt_version, report_text, qt_target, translation_target):
    """Record windeployqt's ordered lconvert groups, not fictitious SDK copies.

    Qt's JSON puts qt_<locale>.qm first as an OUTPUT marker, followed by the
    actual input catalogs in lconvert order. The marker's source path need not
    exist in the kit and is not one of the merge inputs.
    """
    try:
        report = json.loads(report_text, object_pairs_hook=_object)
    except (ValueError, TypeError) as error:
        raise ValueError(f'windeployqt: invalid JSON deployment report: {error}') from error
    if not isinstance(report, dict) or not isinstance(report.get('files'), list):
        raise ValueError('windeployqt: missing JSON source/target file mappings')
    qt_root, target = PureWindowsPath(qt_target), PureWindowsPath(translation_target)
    groups = []
    for mapping in report['files']:
        if (not isinstance(mapping, dict) or not isinstance(mapping.get('source'), str)
                or not isinstance(mapping.get('target'), str)):
            raise ValueError('windeployqt: malformed source/target mapping')
        destination = PureWindowsPath(mapping['target'])
        if '..' in destination.parts:
            raise ValueError('windeployqt: escaping deployment target')
        if destination != target:
            continue
        source = PureWindowsPath(mapping['source'])
        if source.suffix.lower() != '.qm':
            raise ValueError(f'windeployqt: unexpected translation output {source.name}')
        try:
            relative = _relative(source.relative_to(qt_root).as_posix(), 'Qt catalog input')
        except ValueError as error:
            raise ValueError(f'{source.name}: translation input is not in the selected Qt kit') from error
        if PurePosixPath(relative).parent.as_posix() != 'translations':
            raise ValueError(f'{relative}: expected a selected-kit translation catalog')
        name = source.name
        current = groups[-1] if groups else None
        if name.startswith('qt_') and (current is None or current['path'] != 'translations/' + name):
            groups.append({'path': 'translations/' + name, 'inputs': []})
            continue
        if current is None:
            raise ValueError(f'{name}: lconvert input has no output catalog in the Qt report')
        locale = PurePosixPath(current['path']).name.removeprefix('qt_')
        if not name.endswith('_' + locale):
            raise ValueError(f'{name}: mismatched locale for generated {current["path"]}')
        current['inputs'].append({'path': relative, **file_info(local_file(qt, relative))})
    generated, seen, generator = [], set(), None
    for group in groups:
        name = group['path']
        # Qt can report the marker and then skip translation generation because
        # no module catalogs are available. Do not invent a generated file.
        if not group['inputs'] and not (stage / name).exists():
            continue
        if not group['inputs'] or name.casefold() in seen:
            raise ValueError(f'{name}: missing or ambiguous official lconvert inputs')
        seen.add(name.casefold())
        if generator is None:
            generator = {'qtVersion': qt_version,
                         'driver': {'path': 'bin/windeployqt.exe', **file_info(local_file(qt, 'bin/windeployqt.exe'))},
                         'tool': {'path': 'bin/lconvert.exe', **file_info(local_file(qt, 'bin/lconvert.exe'))}}
        generated.append({'operation': 'qt-lconvert-merge', 'generator': generator,
                          'inputs': group['inputs'], 'output': {'path': name, **file_info(local_file(stage, name))}})
    return generated


def _audit_generated(document, records):
    outputs = document['generatedOutputs']
    if not isinstance(outputs, list):
        raise ValueError(f'{RECEIPT}: generatedOutputs must be an array')
    recorded = set()
    for derivation in outputs:
        _fields(derivation, ('operation', 'generator', 'inputs', 'output'), 'generated Qt output')
        if derivation['operation'] != 'qt-lconvert-merge':
            raise ValueError(f'{RECEIPT}: unknown generated-output operation')
        generator = derivation['generator']
        _fields(generator, ('qtVersion', 'driver', 'tool'), 'Qt generator')
        if generator['qtVersion'] != document['qtVersion']:
            raise ValueError('generated Qt catalogs: mismatched generator Qt version')
        for role, expected in (('driver', 'bin/windeployqt.exe'), ('tool', 'bin/lconvert.exe')):
            tool = generator[role]
            _fields(tool, ('path', 'bytes', 'sha256'), role)
            if _relative(tool['path'], role) != expected:
                raise ValueError(f'generated Qt catalog: unexpected {role} identity')
            _digest_fields(tool, expected)
        output = derivation['output']
        _fields(output, ('path', 'bytes', 'sha256'), 'Qt generated catalog')
        name = _relative(output['path'], 'Qt generated catalog')
        path = PurePosixPath(name)
        if path.parent.as_posix() != 'translations' or not path.name.startswith('qt_') or path.suffix != '.qm':
            raise ValueError(f'{name}: invalid generated Qt catalog location')
        _digest_fields(output, name)
        if name.casefold() in recorded or records.get(name.casefold()) != {'kind': 'qt-generated', **output}:
            raise ValueError(f'{name}: generated-output digest/identity differs from its staged member')
        recorded.add(name.casefold())
        inputs = derivation['inputs']
        if not isinstance(inputs, list) or not inputs:
            raise ValueError(f'{name}: missing retained lconvert inputs')
        sources = set()
        for source in inputs:
            _fields(source, ('path', 'bytes', 'sha256'), name + ' input')
            relative = _relative(source['path'], name + ' input')
            source_path = PurePosixPath(relative)
            if (source_path.parent.as_posix() != 'translations'
                    or not source_path.name.endswith('_' + path.name.removeprefix('qt_'))
                    or relative.casefold() in sources):
                raise ValueError(f'{name}: invalid or duplicate lconvert input {relative}')
            sources.add(relative.casefold())
            _digest_fields(source, relative)
    actual = {name for name, entry in records.items() if entry['kind'] == 'qt-generated'}
    if actual != recorded:
        raise ValueError(f'{RECEIPT}: missing generated-output provenance {sorted(actual - recorded)}')


def qt_qml_dependencies(qt, gx):
    """Retain matching-kit helper imports even if deployment keeps only RCCs."""
    class Kit:
        def require(self, name, reason):
            return local_file(qt, name)
    kit, records = Kit(), {}
    pending = [*REQUIRED_MODULES, *gx['qmlImports']]
    while pending:
        uri = pending.pop()
        if uri in records or uri == URI or uri in EMBEDDED_MODULES:
            continue
        module, prefer, resources = _read_module(kit, uri)
        imports, sources = set(module['requires']), []
        for name in sorted({name for alternatives in resources.values() for name in alternatives if name.endswith('.qml')}):
            relative = 'qml/' + uri.replace('.', '/') + '/' + name
            content = local_file(qt, relative).read_bytes()
            required = sorted(_qml_imports(content))
            imports.update(required)
            sources.append({'path': relative, 'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest(),
                            'imports': required})
        records[uri] = {'qmldir': {'path': module['qmldir'], **file_info(local_file(qt, module['qmldir']))},
                        'sources': sources, 'imports': sorted(imports)}
        pending.extend(imports)
    return {uri: records[uri] for uri in sorted(records)}


def _audit_qml_dependencies(stage, dependencies):
    if not isinstance(dependencies, dict):
        raise ValueError(f'{RECEIPT}: qtQmlDependencies must be an object')
    def imports(values, origin):
        if (not isinstance(values, list) or any(not isinstance(value, str) or not _MODULE.fullmatch(value) for value in values)
                or values != sorted(set(values))):
            raise ValueError(f'{origin}: invalid retained QML imports')
    for uri, record in dependencies.items():
        if not _MODULE.fullmatch(uri) or uri == URI or uri in EMBEDDED_MODULES:
            raise ValueError(f'{RECEIPT}: invalid retained Qt module {uri!r}')
        _fields(record, ('qmldir', 'sources', 'imports'), uri)
        directory = 'qml/' + uri.replace('.', '/') + '/'
        descriptor = record['qmldir']
        _fields(descriptor, ('path', 'bytes', 'sha256'), uri + ' qmldir')
        _digest_fields(descriptor, uri + ' qmldir')
        if descriptor['path'] != directory + 'qmldir' or file_info(stage.require(descriptor['path'], uri + ' retained qmldir')) != {key: descriptor[key] for key in ('bytes', 'sha256')}:
            raise ValueError(f'{uri}: retained qmldir differs from the deployed module')
        imports(record['imports'], uri)
        if not isinstance(record['sources'], list):
            raise ValueError(f'{uri}: retained QML sources must be an array')
        seen = set()
        for source in record['sources']:
            _fields(source, ('path', 'bytes', 'sha256', 'imports'), uri + ' source')
            name = _relative(source['path'], uri + ' retained source')
            if not name.startswith(directory) or not name.endswith('.qml') or name in seen:
                raise ValueError(f'{uri}: invalid or duplicate retained source {name}')
            seen.add(name)
            _digest_fields(source, name)
            imports(source['imports'], name)
            if name in stage.files:
                content = stage.require(name, uri + ' QML source').read_bytes()
                if (len(content) != source['bytes'] or hashlib.sha256(content).hexdigest() != source['sha256']
                        or sorted(_qml_imports(content)) != source['imports']):
                    raise ValueError(f'{name}: retained QML source/import evidence differs from deployed bytes')


def write_receipt(stage, architecture, qt_version, qt, gx, prefix, executable, installed_executable,
                  runtime_sources, generated_outputs, qml_dependencies, consumer_source):
    known = {
        'gxde-aios-desktop.exe': {'kind': 'application', 'source': installed_executable, **file_info(executable)},
        'qt.conf': {'kind': 'package', 'source': 'qt.conf', **file_info(stage / 'qt.conf')},
        LAYOUT: {'kind': 'gxtk7', 'source': LAYOUT, **file_info(local_file(prefix, LAYOUT))},
    }
    for name, source in PRESET_NOTICES.items():
        known[name] = {'kind': 'package', 'source': source,
                       **file_info(local_file(consumer_source.parent, source))}
    for member in gx['files']:
        known[stage_path(member)] = {'kind': 'gxtk7', 'source': member['installedPath'],
                                     'bytes': member['bytes'], 'sha256': member['sha256']}
    known.update(runtime_sources)
    for derivation in generated_outputs:
        output = derivation['output']
        known[output['path']] = {'kind': 'qt-generated', **{key: output[key] for key in ('bytes', 'sha256')}}
    files = []
    inventory = _Stage(stage)
    for name in sorted(inventory.files):
        info = file_info(stage / name)
        source = known.get(name)
        if source is None:
            relative = PurePosixPath(name)
            if relative.parent.as_posix() == '.' and relative.suffix.lower() == '.dll':
                source_path = 'bin/' + name
            elif relative.parts[0] in ('qml', 'plugins', 'translations'):
                source_path = name
            else:
                raise ValueError(f'unattributed staged file {name}; not from the explicit deployment inputs')
            source = {'kind': 'qt', 'source': source_path, **file_info(local_file(qt, source_path))}
        if info != {key: source[key] for key in ('bytes', 'sha256')}:
            raise ValueError(f'{name}: changed bytes after staging from {source["kind"]}:{source.get("source", "official Qt generation")}')
        files.append({'path': name, **source})
    document = {'schema': 'gxde.windows.deployment.v2', 'architecture': architecture,
                'qtVersion': qt_version, 'gxtk7Manifest': LAYOUT, 'files': files,
                'nativeImages': audit_pe(stage, architecture)['images'],
                'gxtk7Resources': gx['resources']['members'], 'generatedOutputs': generated_outputs,
                'qtQmlDependencies': qml_dependencies}
    path = stage / RECEIPT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def audit_receipt(root, architecture, gx, pe):
    stage = _Stage(root)
    document = read_json(stage.require(RECEIPT, 'Windows deployment evidence'))
    _fields(document, ('schema', 'architecture', 'qtVersion', 'gxtk7Manifest', 'files', 'nativeImages', 'gxtk7Resources', 'generatedOutputs', 'qtQmlDependencies'), RECEIPT)
    if (document['schema'] != 'gxde.windows.deployment.v2' or document['architecture'] != architecture
            or document['qtVersion'] != gx['qtVersion'] or document['gxtk7Manifest'] != LAYOUT):
        raise ValueError(f'{RECEIPT}: inconsistent schema, architecture, Qt version or GXTK7 manifest')
    if not isinstance(document['files'], list):
        raise ValueError(f'{RECEIPT}: files must be an array')
    records = {}
    for entry in document['files']:
        kind = entry.get('kind') if isinstance(entry, dict) else None
        fields = ('path', 'kind', 'bytes', 'sha256') + (() if kind == 'qt-generated' else ('source',))
        _fields(entry, fields, RECEIPT + ' member')
        name = _relative(entry['path'], 'deployment evidence')
        source = None if kind == 'qt-generated' else _relative(entry['source'], name + ' source')
        if not isinstance(kind, str) or not re.fullmatch(r'qt|qt-generated|gxtk7|application|package|runtime-[1-9][0-9]*', kind):
            raise ValueError(f'{name}: invalid deployment input identity {kind!r}')
        if name.casefold() in records or name == RECEIPT:
            raise ValueError(f'{RECEIPT}: duplicate or self-referential member {name}')
        _digest_fields(entry, name)
        path = stage.require(name, 'deployment evidence')
        if file_info(path) != {key: entry[key] for key in ('bytes', 'sha256')}:
            raise ValueError(f'{name}: deployment evidence hash/size mismatch')
        if kind == 'qt':
            expected = 'bin/' + name if '/' not in name else name
            if source != expected or (('/' in name) and name.split('/')[0] not in ('qml', 'plugins', 'translations')):
                raise ValueError(f'{name}: invalid selected Qt kit source {source!r}')
        elif kind.startswith('runtime-') and (source != name or '/' in name or not name.lower().endswith('.dll')):
            raise ValueError(f'{name}: runtime input must be a root-local DLL basename')
        records[name.casefold()] = entry
    actual = set(stage.files) - {RECEIPT}
    listed = {entry['path'] for entry in records.values()}
    if actual != listed:
        raise ValueError(f'{RECEIPT}: unrecorded or missing staged members {sorted(actual ^ listed)}')
    required = {stage_path(member): ('gxtk7', member['installedPath']) for member in gx['files']}
    required.update({LAYOUT: ('gxtk7', LAYOUT), 'qt.conf': ('package', 'qt.conf')})
    required.update({name: ('package', source) for name, source in PRESET_NOTICES.items()})
    for name, expected in required.items():
        entry = records.get(name.casefold())
        if entry is None or (entry['kind'], entry.get('source')) != expected:
            raise ValueError(f'{name}: missing or mismatched source attribution')
    entry = records.get('gxde-aios-desktop.exe')
    if entry is None or entry['kind'] != 'application' or PurePosixPath(entry['source']).name != 'gxde-aios-desktop.exe':
        raise ValueError('gxde-aios-desktop.exe: missing application install attribution')
    allowed_special = set(required) | {'gxde-aios-desktop.exe'}
    for entry in records.values():
        if entry['path'] not in allowed_special and entry['kind'] not in ('qt', 'qt-generated') and not entry['kind'].startswith('runtime-'):
            raise ValueError(f'{entry["path"]}: unexpected source role {entry["kind"]}')
    _audit_generated(document, records)
    _audit_qml_dependencies(stage, document['qtQmlDependencies'])
    if not isinstance(document['nativeImages'], list):
        raise ValueError(f'{RECEIPT}: nativeImages must be an array')
    actual_images = {image['path']: image for image in pe['images']}
    recorded_images = set()
    for image in document['nativeImages']:
        _fields(image, ('path', 'architecture', 'imports', 'certificateTablePresent'), RECEIPT + ' native image')
        name = _relative(image['path'], 'retained native closure')
        if name in recorded_images or actual_images.get(name) != image:
            raise ValueError(f'{name}: retained PE closure differs from actual architecture/imports/certificate table')
        recorded_images.add(name)
    if recorded_images != actual_images.keys():
        raise ValueError(f'{RECEIPT}: missing native closure records {sorted(actual_images.keys() - recorded_images)}')
    if document['gxtk7Resources'] != gx['resources']['members']:
        raise ValueError(f'{RECEIPT}: retained GXTK7 URL/tree/data/digest bindings differ from mapped PE resources')
    return {'manifest': RECEIPT, 'architecture': architecture, 'qtVersion': document['qtVersion'],
            'files': document['files'], 'originalInputsConsulted': False,
            'nativeImages': document['nativeImages'],
            'gxtk7Resources': document['gxtk7Resources'],
            'qtQmlDependencies': document['qtQmlDependencies'],
            'generatedOutputs': document['generatedOutputs'], 'generationReplayed': False,
            'signedAttestation': False}
