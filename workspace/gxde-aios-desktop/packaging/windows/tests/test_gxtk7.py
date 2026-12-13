"""Synthetic installed-manifest/RCC/PE fixtures; no Qt or Windows code is executed."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import zlib

WINDOWS = Path(__file__).resolve().parents[1]
# Packaging entrypoints are also directly executable scripts. Keep their short
# import names isolated from other platform suites in the same interpreter.
_names = ('deploy', 'evidence', 'gxtk7', 'verify', 'qt_layout', 'pe', 'rcc', 'pe_resources')
_previous = {name: sys.modules.pop(name) for name in _names if name in sys.modules}
sys.path.insert(0, str(WINDOWS))
try:
    import deploy as deployment
    from deploy import cmake_inputs, complete_imports
    from evidence import PRESET_NOTICES, RECEIPT, audit_receipt, qt_qml_dependencies, write_receipt
    from gxtk7 import LAYOUT, audit_gxtk7, stage_gxtk7
    from verify import verify
    from pe import audit_pe
finally:
    sys.path.pop(0)
    for _name in _names:
        sys.modules.pop(_name, None)
    sys.modules.update(_previous)
from test_pe import _image, _OPTIONAL, _SECTION_TABLE, _RAW, _RVA, _PE_OFFSET, _DIRECTORIES
from test_qt_layout import _name_record, _put, _stage

_URI = 'QtQuick.Controls.Gxde'
_MODULE = 'qml/QtQuick/Controls/Gxde'
_RCC = ':/qt-project.org/imports/QtQuick/Controls/Gxde/'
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
# Deliberately not the current W5 DLL names: deployment must consume roles/paths.
_MEMBERS = {
    'plugin': _MODULE + '/actual_gxde_plugin.dll',
    'backing': 'bin/upstream-controls.dll', 'bernese': 'bin/native-bernese.dll',
    'qmldir': _MODULE + '/qmldir', 'typeinfo': _MODULE + '/genuine.qmltypes',
    'gxtk7-license': 'share/doc/gxde-gxtk7-cross/GXTK7-COPYING',
    'gxtk7-copyright': 'share/doc/gxde-gxtk7-cross/GXTK7-copyright',
    'bernese-license': 'share/doc/gxde-gxtk7-cross/Bernese-LICENSE',
    'bernese-copyright': 'share/doc/gxde-gxtk7-cross/Bernese-copyright',
    'qwindowkit-license': 'share/doc/gxde-gxtk7-cross/QWindowKit-LICENSE',
}
_CONTENTS = {
    'GXMainWindow.qml': b'import QtQuick\nimport QtQuick.Dialogs\nimport QtQuick.Effects\nimport QtQuick.Controls.Gxde 1.0\nItem {}\n',
    'GXSettingsDialog.qml': b'import QtQuick\nimport QtQuick.Controls.Basic\nItem { width: 73 }\n',
    'GXAbstractDialog.qml': b'import QtQuick\nItem { width: 42 }\n',
    'assets/icon.svg': b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>',
    'assets/other.svg': b'<svg xmlns="http://www.w3.org/2000/svg" width="2" height="1"/>',
}


def _info(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def _save(prefix, manifest):
    _put(prefix, LAYOUT, json.dumps(manifest))


def _cache(build, qt, prefix, source, **overrides):
    values = {
        'CMAKE_HOME_DIRECTORY': source, 'CMAKE_CACHEFILE_DIR': build,
        'Qt6_DIR': qt / 'lib/cmake/Qt6', 'GXDE_GXTK7_QML_ROOT': prefix / 'qml',
        'GxdeBerneseQt6_DIR': prefix / 'lib/cmake/GxdeBerneseQt6',
        'CMAKE_BUILD_TYPE': 'Release',
    }
    values.update(overrides)
    return _put(build, 'CMakeCache.txt', ''.join(f'{key}:STRING={value}\n' for key, value in values.items()))


def _refresh(prefix, manifest, role):
    entry = next(entry for entry in manifest['files'] if entry['role'] == role)
    entry.update(_info((prefix / entry['path']).read_bytes()))
    _save(prefix, manifest)


def _rcc(compression, omitted=None, *, swapped=False, contents=None):
    # Real Qt RCC v2/v3 tree/name/data serialization, not independent byte
    # signatures. The tree's child and data offsets determine resource URLs.
    root = {'name': '', 'children': {}}
    data, leaves = bytearray(), {}
    for relative, content in (_CONTENTS if contents is None else contents).items():
        if relative == omitted:
            continue
        parts = (_RCC[2:] + relative).split('/')
        parent = root
        for name in parts[:-1]:
            parent = parent['children'].setdefault(name, {'name': name, 'children': {}})
        mode = 'zlib' if compression == 'mixed' and relative.endswith('.qml') else compression
        if mode == 'zlib':
            block = struct.pack('>I', len(content)) + zlib.compress(content)
            flags = 1
        elif mode == 'zstd':
            block = b'\x28\xb5\x2f\xfd\x20' + bytes([len(content)])
            block += ((len(content) << 3) | 1).to_bytes(3, 'little') + content
            flags = 4
        else:
            block, flags = content, 0
        leaf = {'name': parts[-1], 'offset': len(data), 'flags': flags}
        leaves[relative] = leaf
        parent['children'][parts[-1]] = leaf
        data += struct.pack('>I', len(block)) + block
    if swapped:
        first, second = leaves['assets/icon.svg'], leaves['assets/other.svg']
        first['offset'], second['offset'] = second['offset'], first['offset']
    nodes, pending = [root], [root]
    while pending:
        node = pending.pop()
        children = sorted(node['children'].values(), key=lambda child: struct.unpack('>I', _name_record(child['name'])[2:6])[0])
        node['first'], node['count'] = len(nodes), len(children)
        nodes.extend(children)
        pending.extend(child for child in children if 'children' in child)
    names, offsets = bytearray(), {}
    for node in nodes[1:]:
        name = node['name']
        if name not in offsets:
            offsets[name] = len(names)
            names += _name_record(name)
    tree = bytearray()
    for node in nodes:
        name_offset = offsets[node['name']] if node['name'] else 0
        if 'children' in node:
            tree += struct.pack('>IHIIQ', name_offset, 2, node['count'], node['first'], 0)
        else:
            tree += struct.pack('>IHHHIQ', name_offset, node['flags'], 0, 1, node['offset'], 0)
    return tree, names, data


def _backing(machine, compression='raw', omitted=None, *, swapped=False, overlay=False, split=False, decoy=False, indirect=False):
    image = _image(dll=True, machine=machine, imports=('native-bernese.dll', 'Qt6Core.dll'))
    # A real import lookup/IAT entry and exception-table function boundaries are
    # needed to decode registration arguments. No synthetic machine code runs.
    iat = _RVA + 0x320
    struct.pack_into('<I', image, _RAW + 20, _RVA + 0x300)
    struct.pack_into('<I', image, _RAW + 20 + 16, iat)
    struct.pack_into('<QQ', image, _RAW + 0x300, _RVA + 0x350, 0)
    struct.pack_into('<QQ', image, _RAW + 0x320, _RVA + 0x350, 0)
    symbol = b'\0\0qRegisterResourceData\0'
    image[_RAW + 0x350:_RAW + 0x350 + len(symbol)] = symbol
    groups = [None]
    if split:
        groups = [{name: data for name, data in _CONTENTS.items() if name.endswith('.qml')},
                  {name: data for name, data in _CONTENTS.items() if not name.endswith('.qml')},
                  {'qmldir': b'module QtQuick.Controls.Gxde\n'},
                  {'impl/qmldir': b'prefer :/qt-project.org/imports/QtQuick/Controls/Gxde/impl/\n'}]
    triples = []
    for contents in groups:
        tree, names, data = _rcc(compression, omitted, swapped=swapped, contents=contents)
        tree_rva = _RVA + len(image) - _RAW
        triples.append((tree_rva, tree_rva + len(tree), tree_rva + len(tree) + len(names)))
        image += tree + names + data
    if decoy:
        image += b''.join(_rcc(compression))  # Correct but never registered.
    data_virtual = len(image) - _RAW
    image += b'\0' * (-len(image) % 0x200)
    data_raw = len(image) - _RAW
    if not overlay:
        struct.pack_into('<I', image, _SECTION_TABLE + 8, data_virtual)
        struct.pack_into('<I', image, _SECTION_TABLE + 16, data_raw)
    text_rva = (_RVA + data_raw + 0xfff) & ~0xfff
    text_raw = len(image)
    code, functions = bytearray(), []

    def adrp(register, target, pc):
        pages = ((target & ~0xfff) - (pc & ~0xfff)) // 0x1000
        immediate = pages & 0x1fffff
        return struct.pack('<I', 0x90000000 | ((immediate & 3) << 29) | ((immediate >> 2) << 5) | register)

    if machine == 0x8664:
        code += b'\xff\x25' + struct.pack('<i', iat - (text_rva + 6)) + b'\xcc' * 10
    else:
        code += adrp(16, iat, text_rva)
        code += struct.pack('<III', 0xf9400000 | (((iat & 0xfff) // 8) << 10) | (16 << 5) | 16,
                            0xd61f0200, 0xd503201f)
    for triple in triples:
        begin = text_rva + len(code)
        if machine == 0x8664:
            body = bytearray(b'\x48\x83\xec\x28')
            for opcode, target in zip((b'\x48\x8d\x15', b'\x4c\x8d\x05', b'\x4c\x8d\x0d'), triple):
                body += opcode + struct.pack('<i', target - (begin + len(body) + 7))
            body += b'\xb9\x03\0\0\0'
            if indirect:
                body += b'\xff\x15' + struct.pack('<i', iat - (begin + len(body) + 6))
            else:
                body += b'\xe8' + struct.pack('<i', text_rva - (begin + len(body) + 5))
            body += b'\xb8\x01\0\0\0\x48\x83\xc4\x28\xc3'
        else:
            body = bytearray(struct.pack('<III', 0xa9bf7bfd, 0x910003fd, 0x52800060))
            for register, target in enumerate(triple, 1):
                body += adrp(register, target, begin + len(body))
                body += struct.pack('<I', 0x91000000 | ((target & 0xfff) << 10) | (register << 5) | register)
            if indirect:
                body += adrp(8, iat, begin + len(body))
                body += struct.pack('<II', 0xf9400000 | (((iat & 0xfff) // 8) << 10) | (8 << 5) | 8, 0xd63f0100)
            else:
                body += struct.pack('<I', 0x94000000 | (((text_rva - (begin + len(body))) // 4) & 0x3ffffff))
            body += struct.pack('<III', 0x52800020, 0xa8c17bfd, 0xd65f03c0)
        code += body
        functions.append((begin, begin + len(body)))
        padding = (-len(code)) % 16
        code += b'\x90' * padding if machine == 0x8664 else struct.pack('<I', 0xd503201f) * (padding // 4)
    image += code + b'\0' * (-len(code) % 0x200)
    pdata_raw = len(image)
    pdata_rva = (text_rva + len(code) + 0xfff) & ~0xfff
    pdata = bytearray()
    for begin, end in functions:
        if machine == 0x8664:
            pdata += struct.pack('<III', begin, end, pdata_rva + 12 * len(functions))
        else:
            pdata += struct.pack('<II', begin, 1 | (((end - begin) // 4) << 2) | (2 << 21) | (1 << 23))
    directory_size = len(pdata)
    if machine == 0x8664:
        pdata += b'\x01\x04\x01\x00\x04\x42\x00\x00'
    image += pdata + b'\0' * (-len(pdata) % 0x200)
    struct.pack_into('<H', image, _PE_OFFSET + 6, 3)
    struct.pack_into('<8sIIIIIIHHI', image, _SECTION_TABLE + 40, b'.text\0\0\0', len(code), text_rva,
                     pdata_raw - text_raw, text_raw, 0, 0, 0, 0, 0x60000020)
    struct.pack_into('<8sIIIIIIHHI', image, _SECTION_TABLE + 80, b'.pdata\0\0', len(pdata), pdata_rva,
                     len(image) - pdata_raw, pdata_raw, 0, 0, 0, 0, 0x40000040)
    struct.pack_into('<II', image, _DIRECTORIES + 3 * 8, pdata_rva, directory_size)
    struct.pack_into('<I', image, _OPTIONAL + 56, pdata_rva + 0x1000)
    return image


def _prefix(root, architecture='x64', compression='raw', omitted=None):
    machine = 0x8664 if architecture == 'x64' else 0xAA64
    _put(root, _MEMBERS['plugin'], _image(dll=True, machine=machine, imports=('upstream-controls.dll',)))
    _put(root, _MEMBERS['backing'], _backing(machine, compression, omitted))
    _put(root, _MEMBERS['bernese'], _image(dll=True, machine=machine, imports=('dwmapi.dll',)))
    _put(root, _MEMBERS['qmldir'], 'module QtQuick.Controls.Gxde\noptional plugin actual_gxde_plugin\ntypeinfo genuine.qmltypes\n'
         'prefer ' + _RCC + '\nimport QtQuick.Controls.Basic\n'
         + ''.join(f'{Path(name).stem} 1.0 {name}\n' for name in _CONTENTS if name.endswith('.qml')))
    _put(root, _MEMBERS['typeinfo'], 'Module { Component { exports: ["QtQuick.Controls.Gxde/GxdeTheme 1.0"] } }\n')
    for role, relative in _MEMBERS.items():
        if 'license' in role or 'copyright' in role:
            _put(root, relative, 'Unmodified original notice fixture: ' + role + '\n')
    manifest = {'schema': 'gxde.gxtk7-cross.layout.v1', 'platform': 'windows',
                'architectures': ['x86_64' if architecture == 'x64' else 'arm64'], 'qtVersion': '6.10.2',
                'module': {'uri': _URI, 'version': '1.0', 'directory': _MODULE, 'resourcePrefix': _RCC},
                'sources': copy.deepcopy(_SOURCES), 'links': [],
                'files': [{'role': role, 'path': relative, **_info((root / relative).read_bytes())} for role, relative in _MEMBERS.items()],
                'embedded': [{'source': 'src/style/qml/gxde/' + relative, 'url': _RCC + relative, **_info(content)}
                             for relative, content in _CONTENTS.items()]}
    _save(root, manifest)
    return manifest


class InstalledPayloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='GXTK7 payload tests ')
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.prefix = self.home / 'installed SDK'
        self.manifest = _prefix(self.prefix)

    def test_manifest_names_flatten_only_backing_and_bernese_and_keep_notices(self):
        stage = self.home / 'release'
        stage.mkdir()
        stage_gxtk7(self.prefix, stage, 'x64')
        proof = audit_gxtk7(stage, 'x64')
        self.assertEqual(proof['binaryRoots'], ['upstream-controls.dll', 'native-bernese.dll', _MEMBERS['plugin']])
        self.assertEqual(proof['resources']['count'], len(_CONTENTS))
        self.assertIn('QtQuick.Dialogs', proof['qmlImports'])
        self.assertIn('QtQuick.Controls.Basic', proof['qmlImports'])
        for name in proof['licenses']:
            self.assertEqual((stage / name).read_bytes(), (self.prefix / name).read_bytes())
        self.assertEqual((stage / LAYOUT).read_bytes(), (self.prefix / LAYOUT).read_bytes())
        self.assertFalse((stage / 'bin').exists())
        self.assertFalse(any((stage / _MODULE).rglob('*.qml')))

    def test_zlib_resources_are_validated_by_uncompressed_hash(self):
        prefix = self.home / 'zlib SDK'
        _prefix(prefix, 'arm64', 'zlib')
        proof = audit_gxtk7(prefix, 'arm64', installed=True)
        self.assertEqual(proof['architecture'], 'arm64')
        self.assertIn('QtQuick.Effects', proof['qmlImports'])
        self.assertEqual(proof['resources']['verification'], 'registered-RCC-tree-offsets-and-content-SHA256')

    @unittest.skipUnless(importlib.util.find_spec('zstandard'), 'host zstandard package required for zstd RCC contents')
    def test_zstd_resources_preserve_authored_provenance(self):
        prefix = self.home / 'zstd SDK'
        _prefix(prefix, 'x64', 'zstd')
        proof = audit_gxtk7(prefix, 'x64', installed=True)
        self.assertIn('QtQuick.Dialogs', proof['qmlImports'])
        self.assertEqual(proof['resources']['count'], len(_CONTENTS))

    def test_names_urls_and_backing_hash_without_resource_contents_are_insufficient(self):
        prefix = self.home / 'missing embedded'
        _prefix(prefix, omitted='GXSettingsDialog.qml')
        with self.assertRaisesRegex(ValueError, 'upstream-controls.dll.*GXSettingsDialog.qml'):
            audit_gxtk7(prefix, 'x64', installed=True)

    def test_swapped_asset_tree_offsets_fail_despite_valid_bytes_names_and_manifest_hash(self):
        backing = self.prefix / _MEMBERS['backing']
        backing.write_bytes(_backing(0x8664, swapped=True))
        _refresh(self.prefix, self.manifest, 'backing')
        with self.assertRaisesRegex(ValueError, 'upstream-controls.dll.*(?:icon|other)\\.svg.*(?:payload|RCC)'):
            audit_gxtk7(self.prefix, 'x64', installed=True)

    def test_complete_rcc_tables_in_unmapped_pe_overlay_are_rejected(self):
        backing = self.prefix / _MEMBERS['backing']
        backing.write_bytes(_backing(0x8664, overlay=True))
        _refresh(self.prefix, self.manifest, 'backing')
        with self.assertRaisesRegex(ValueError, 'upstream-controls.dll.*(?:not backed|escapes mapped)'):
            audit_gxtk7(self.prefix, 'x64', installed=True)

    def test_split_qml_assets_and_qmldir_collections_bind_actual_native_call_arguments(self):
        for architecture, machine in (('x64', 0x8664), ('arm64', 0xAA64)):
            for indirect in (False, True):
                with self.subTest(architecture=architecture, indirect=indirect):
                    prefix = self.home / f'{architecture}-{indirect}'
                    manifest = _prefix(prefix, architecture)
                    (prefix / _MEMBERS['backing']).write_bytes(_backing(machine, 'mixed', split=True, indirect=indirect))
                    _refresh(prefix, manifest, 'backing')
                    proof = audit_gxtk7(prefix, architecture, installed=True)
                    members = proof['resources']['members']
                    self.assertEqual({entry['url'] for entry in members}, {_RCC + name for name in _CONTENTS})
                    self.assertEqual({entry['compression'] for entry in members}, {'none', 'zlib'})
                    self.assertEqual(len({entry['treeRva'] for entry in members}), 2)
                    self.assertTrue(all(entry['registrationCallRvas'] for entry in members))

    def test_unregistered_correct_tables_cannot_rescue_registered_swapped_assets(self):
        backing = self.prefix / _MEMBERS['backing']
        backing.write_bytes(_backing(0x8664, swapped=True, decoy=True))
        _refresh(self.prefix, self.manifest, 'backing')
        with self.assertRaisesRegex(ValueError, '(?:icon|other)\\.svg.*(?:payload|RCC)'):
            audit_gxtk7(self.prefix, 'x64', installed=True)

    def test_every_manifest_member_is_required_by_name(self):
        for role, relative in _MEMBERS.items():
            with self.subTest(role=role):
                member, held = self.prefix / relative, self.home / 'withheld'
                member.rename(held)
                try:
                    with self.assertRaises((OSError, ValueError)) as error:
                        audit_gxtk7(self.prefix, 'x64', installed=True)
                    self.assertIn(Path(relative).name, str(error.exception))
                finally:
                    held.rename(member)

    def test_manifest_traversal_sdk_paths_and_windows_aliases_are_rejected(self):
        for path in ('../outside.dll', 'C:/SDK/bin/native.dll', 'bin/../native.dll', 'bin/NUL.dll', 'bin/native.dll.', 'bin\\native.dll'):
            with self.subTest(path=path):
                manifest = copy.deepcopy(self.manifest)
                manifest['files'][1]['path'] = path
                _save(self.prefix, manifest)
                with self.assertRaisesRegex(ValueError, 'path|location'):
                    audit_gxtk7(self.prefix, 'x64', installed=True)

    def test_manifest_source_architecture_roles_and_embedded_urls_are_fail_closed(self):
        cases = []
        manifest = copy.deepcopy(self.manifest)
        manifest['sources']['GXTK7']['commit'] = '0' * 40
        cases.append((manifest, 'source commit'))
        manifest = copy.deepcopy(self.manifest)
        manifest['architectures'] = ['x86_64', 'arm64']
        cases.append((manifest, 'expected native x64'))
        manifest = copy.deepcopy(self.manifest)
        manifest['files'] = [entry for entry in manifest['files'] if entry['role'] != 'bernese']
        cases.append((manifest, 'missing installed roles.*bernese'))
        manifest = copy.deepcopy(self.manifest)
        manifest['embedded'][0]['url'] = 'file:///C:/SDK/GXMainWindow.qml'
        cases.append((manifest, 'embedded resource URL'))
        manifest = copy.deepcopy(self.manifest)
        manifest['links'] = [{'role': 'backing', 'path': 'bin/alias.dll', 'target': '../../external.dll'}]
        cases.append((manifest, 'symbolic links'))
        for manifest, message in cases:
            with self.subTest(message=message):
                _save(self.prefix, manifest)
                with self.assertRaisesRegex(ValueError, message):
                    audit_gxtk7(self.prefix, 'x64', installed=True)

    def test_wrong_machine_and_missing_native_link_fail_even_with_updated_file_hash(self):
        for role, image, message in (
            ('bernese', _image(dll=True, machine=0xAA64), 'native-bernese.dll.*expected x64'),
            ('plugin', _image(dll=True), 'actual_gxde_plugin.dll.*missing genuine backing'),
            ('backing', _image(dll=True) + b''.join(_rcc('raw')), 'upstream-controls.dll.*missing genuine bernese'),
        ):
            with self.subTest(role=role):
                manifest = _prefix(self.prefix)
                (self.prefix / _MEMBERS[role]).write_bytes(image)
                _refresh(self.prefix, manifest, role)
                with self.assertRaisesRegex(ValueError, message):
                    audit_gxtk7(self.prefix, 'x64', installed=True)

    def test_installed_symlink_cannot_supply_native_member(self):
        path = self.prefix / _MEMBERS['bernese']
        outside = self.home / 'outside.dll'
        path.rename(outside)
        try:
            path.symlink_to(outside)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f'symlink privilege unavailable: {error}')
        with self.assertRaisesRegex(ValueError, 'symlink/junction/reparse'):
            audit_gxtk7(self.prefix, 'x64', installed=True)

    def test_qmldir_plugin_typeinfo_and_export_cannot_be_substituted(self):
        original = (self.prefix / _MEMBERS['qmldir']).read_text(encoding='utf-8')
        for text, message in (
            (original.replace('typeinfo genuine.qmltypes', 'typeinfo other.qmltypes'), 'manifest typeinfo'),
            (original.replace('GXMainWindow 1.0 GXMainWindow.qml\n', ''), 'missing genuine qmldir export GXMainWindow'),
            (original.replace('prefer ' + _RCC, 'prefer .'), 'embedded resource namespace'),
        ):
            with self.subTest(message=message):
                (self.prefix / _MEMBERS['qmldir']).write_text(text, encoding='utf-8')
                _refresh(self.prefix, self.manifest, 'qmldir')
                with self.assertRaisesRegex(ValueError, message):
                    audit_gxtk7(self.prefix, 'x64', installed=True)


class ProductionClosureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='Windows closure tests ')
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)

    def stage(self, architecture):
        home = self.home / architecture
        stage = _stage(home / 'Release')
        prefix, qt = home / 'genuine SDK', home / 'Qt kit'
        _prefix(prefix, architecture)
        # Replace layout-only placeholders with synthetic PE headers, retaining
        # Basic's independent resource signatures. These are never runnable DLLs.
        machine = 0x8664 if architecture == 'x64' else 0xAA64
        shutil.rmtree(stage / _MODULE)
        (stage / 'upstream-controls.dll').unlink()
        (stage / 'native-bernese.dll').unlink()
        for path in stage.rglob('*'):
            if path.suffix.lower() in ('.exe', '.dll'):
                data = path.read_bytes() if path.name == 'Qt6QuickControls2Basic.dll' else b''
                path.write_bytes(_image(machine=machine, dll=path.suffix.lower() == '.dll') + data)
        _put(stage, 'Qt6Core.dll', _image(dll=True, machine=machine))
        for path in stage.rglob('*'):
            if not path.is_file() or path.name in ('qt.conf', 'gxde-aios-desktop.exe'):
                continue
            relative = path.relative_to(stage)
            source = Path('bin') / relative if relative.parent == Path('.') else relative
            _put(qt, source, path.read_bytes())
        for name in ('Button.qml', 'BusyIndicator.qml', 'MenuItem.qml'):
            _put(qt, 'qml/QtQuick/Controls/Basic/' + name,
                 'import QtQuick\nimport QtQuick.Controls.impl\nimport QtQuick.Controls.Basic.impl\nItem {}\n')
        executable = _put(home, 'install/bin/gxde-aios-desktop.exe', (stage / 'gxde-aios-desktop.exe').read_bytes())
        gx = stage_gxtk7(prefix, stage, architecture)
        extra = complete_imports(stage, [qt / 'bin'], architecture)
        deployment.stage_preset_notices(WINDOWS.parents[1], stage)
        write_receipt(stage, architecture, '6.10.2', qt, gx, prefix, executable, 'bin/gxde-aios-desktop.exe',
                      extra, [], qt_qml_dependencies(qt, gx), WINDOWS.parents[1])
        return stage, prefix, qt

    def test_production_entry_binds_inputs_and_generated_catalogs_through_relocation(self):
        seed, prefix, qt = self.stage('x64')
        original_wrapper = b'SDK dependency-only qt_zh_CN catalog fixture'
        inputs = {'qtbase_zh_CN.qm': b'Qt base message catalog fixture',
                  'qtdeclarative_zh_CN.qm': b'Qt declarative message catalog fixture'}
        merged = b'Official-tool boundary fixture: merged Qt base and declarative messages'
        _put(qt, 'translations/qt_zh_CN.qm', original_wrapper)
        for name, content in inputs.items():
            _put(qt, 'translations/' + name, content)
        for tool in ('qtpaths', 'windeployqt', 'lconvert'):
            _put(qt, 'bin/' + tool + '.exe', 'Host-tool identity fixture: ' + tool)
        build = self.home / 'production build'
        source = self.home / 'selected consumer source'
        (source / 'qml').mkdir(parents=True)
        for original in PRESET_NOTICES.values():
            _put(source.parent, original, (WINDOWS.parents[2] / original).read_bytes())
        cache = _cache(build, qt, prefix, source)
        executable = _put(build, 'gxde-aios-desktop.exe', (seed / 'gxde-aios-desktop.exe').read_bytes())
        def qt_boundary(bin_dir, runner, name, args, env, capture=False):
            # Only Qt CLI boundaries are simulated. Production staging,
            # provenance collection, PE/RCC audits and relocation run normally.
            if name == 'qtpaths':
                return SimpleNamespace(stdout='6.10.2\n')
            if args == ['--version']:
                return SimpleNamespace(stdout='Qt Deploy Tool 6.10.2\n')
            target = args[args.index('--dir') + 1]
            destination = Path(target[2:].replace('\\', '/')) if os.name != 'nt' else Path(target)
            for source in (qt / 'bin').glob('*.dll'):
                shutil.copyfile(source, destination / source.name)
            for directory in ('plugins', 'qml'):
                shutil.copytree(qt / directory, destination / directory, dirs_exist_ok=True)
            mappings = []
            if '--no-translations' not in args:
                _put(destination, 'translations/qt_zh_CN.qm', merged)
                translation_target = deployment.target_path(destination / 'translations')
                # This is Qt's actual JSON grouping: an output marker, then the
                # lconvert inputs. The marker is NOT an input SDK-file copy.
                for catalog in ('qt_zh_CN.qm', *inputs):
                    mappings.append({'source': deployment.target_path(qt / 'translations' / catalog),
                                     'target': translation_target})
            return SimpleNamespace(stdout=json.dumps({'files': mappings}) if '--json' in args else 'deployment complete\n')

        original_executable = executable.read_bytes()
        rename = Path.rename
        runner = None if os.name == 'nt' else _put(self.home, 'cli-runner-fixture', b'never executed')
        for remove in (False, True):
            output = self.home / f'Production Release {remove}'
            def publish_then_replace(path, target):
                moved = rename(path, target)
                if target == output:
                    if remove:
                        executable.unlink()
                    else:
                        replacement = _put(build, 'next-executable', original_executable + b'changed build')
                        replacement.replace(executable)
                return moved
            with patch.object(deployment, 'qt_tool', side_effect=qt_boundary), patch.object(Path, 'rename', publish_then_replace):
                published = deployment.stage_release(build, qt, output, [], runner, prefix, 'x64', source,
                                                     executable=executable)
            self.assertEqual(published['prebuiltExecutable'], {'path': str(executable), **_info(original_executable)})
            self.assertEqual((output / executable.name).read_bytes(), original_executable)
            for name, original in PRESET_NOTICES.items():
                self.assertEqual((output / name).read_bytes(), (source.parent / original).read_bytes())
            executable.write_bytes(original_executable)
        self.assertEqual((output / 'translations/qt_zh_CN.qm').read_bytes(), merged)
        self.assertNotEqual(merged, original_wrapper)
        changed_output = self.home / 'Changed cache Release'
        def changing_boundary(*args, **kwargs):
            result = qt_boundary(*args, **kwargs)
            if args[2] == 'windeployqt' and args[3] != ['--version']:
                with cache.open('a', encoding='utf-8') as stream:
                    stream.write('# Cache replaced during deployment\n')
            return result
        with patch.object(deployment, 'qt_tool', side_effect=changing_boundary):
            with self.assertRaisesRegex(ValueError, 'CMakeCache.txt changed during staging'):
                deployment.stage_release(build, qt, changed_output, [], runner, prefix, 'x64', source,
                                         executable=executable)
        self.assertFalse(changed_output.exists())
        # Swap the cache after the parsing read closes, before any subsequent
        # hashing read. Both APIs are intercepted so this catches the old
        # read_text-then-file_info sequence as well as the snapshot reader.
        cache_output = self.home / 'Reconfigured cache Release'
        original_cache = cache.read_bytes()
        read_bytes, read_text = Path.read_bytes, Path.read_text
        def replace_cache(path):
            if path == cache:
                replacement = _put(build, 'next-cache', original_cache + b'# new configure generation\n')
                replacement.replace(cache)
        def read_then_replace_bytes(path):
            data = read_bytes(path)
            replace_cache(path)
            return data
        def read_then_replace_text(path, *args, **kwargs):
            data = read_text(path, *args, **kwargs)
            replace_cache(path)
            return data
        with patch.object(deployment, 'qt_tool', side_effect=qt_boundary), \
                patch.object(Path, 'read_bytes', read_then_replace_bytes), \
                patch.object(Path, 'read_text', read_then_replace_text):
            with self.assertRaisesRegex(ValueError, 'CMakeCache.txt changed during staging'):
                deployment.stage_release(build, qt, cache_output, [], runner, prefix, 'x64', source,
                                         executable=executable)
        self.assertFalse(cache_output.exists())
        moved = output.with_name('Moved generated translations')
        output.rename(moved)
        shutil.rmtree(qt)
        shutil.rmtree(prefix)
        result = verify(moved, 'x64')
        provenance = result['provenance']
        catalog = next(entry for entry in provenance['files'] if entry['path'] == 'translations/qt_zh_CN.qm')
        self.assertEqual(catalog, {'path': 'translations/qt_zh_CN.qm', 'kind': 'qt-generated', **_info(merged)})
        derivation = provenance['generatedOutputs'][0]
        self.assertEqual(derivation['inputs'], [{'path': 'translations/' + name, **_info(content)} for name, content in inputs.items()])
        self.assertEqual(derivation['generator']['tool']['path'], 'bin/lconvert.exe')
        self.assertFalse(provenance['originalInputsConsulted'])
        self.assertFalse(provenance['generationReplayed'])
        self.assertNotIn(str(qt), json.dumps(result))
        receipt = moved / RECEIPT
        original_receipt = receipt.read_bytes()
        malformed = json.loads(original_receipt)
        malformed['generatedOutputs'][0]['inputs'][0]['path'] = 'C:/SDK/qtbase_zh_CN.qm'
        receipt.write_text(json.dumps(malformed), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'stage-relative path'):
            verify(moved, 'x64')
        receipt.write_bytes(original_receipt)
        (moved / 'translations/qt_zh_CN.qm').unlink()
        with self.assertRaisesRegex(ValueError, 'qt_zh_CN.qm'):
            verify(moved, 'x64')

    def test_moved_directory_verification_never_needs_original_sdk_or_source(self):
        for architecture in ('x64', 'arm64'):
            with self.subTest(architecture=architecture):
                stage, prefix, qt = self.stage(architecture)
                moved = stage.with_name('Moved Release with spaces')
                stage.rename(moved)
                shutil.rmtree(prefix)
                shutil.rmtree(qt)
                shutil.rmtree(stage.parent / 'install')
                previous = Path.cwd()
                try:
                    os.chdir(self.home)
                    with patch.dict(os.environ, {'PATH': '', 'QML_IMPORT_PATH': '/absent/SDK/qml', 'QT_PLUGIN_PATH': '/absent/SDK/plugins'}):
                        result = verify(moved, architecture)
                finally:
                    os.chdir(previous)
                self.assertEqual(result['pe']['architecture'], architecture)
                self.assertEqual(result['qt']['runtimeStyle'], _URI)
                self.assertFalse(result['provenance']['originalInputsConsulted'])
                self.assertFalse(result['pe']['signing']['authenticodeVerified'])
                self.assertNotIn(str(self.home), json.dumps(result))
                self.assertIn('QtQuick.Controls.Basic', result['qt']['modules'])

    def test_embedded_only_helper_retains_folder_model_dependency_after_relocation(self):
        stage, prefix, qt = self.stage('x64')
        helper = 'qml/QtQuick/Dialogs/quickimpl'
        descriptor = stage / helper / 'qmldir'
        descriptor.write_text(descriptor.read_text(encoding='utf-8') + 'FileDialog 6.0 qml/FileDialog.qml\n', encoding='utf-8')
        _put(qt, helper + '/qmldir', descriptor.read_bytes())
        _put(qt, helper + '/qml/FileDialog.qml', 'import QtQuick\nimport Qt.labs.folderlistmodel\nItem {}\n')
        provider = 'Qt6QuickDialogs2QuickImpl.dll'
        data = b''.join(_name_record(name) for name in ('qt-project.org', 'imports', 'QtQuick', 'Dialogs', 'quickimpl', 'qml', 'FileDialog.qml'))
        data += '/qt-project.org/imports/QtQuick/Dialogs/quickimpl/qml/FileDialog.qml'.encode('utf-16-le')
        _put(stage, provider, _image(dll=True) + data)
        _put(qt, 'bin/' + provider, (stage / provider).read_bytes())
        plugin = helper + '/fixture_dialog_impl_plugin.dll'
        _put(stage, plugin, _image(dll=True, imports=(provider,)))
        _put(qt, plugin, (stage / plugin).read_bytes())
        model = 'qml/Qt/labs/folderlistmodel'
        _put(qt, model + '/qmldir', 'module Qt.labs.folderlistmodel\noptional plugin qmlfolderlistmodelplugin\ndepends QtQml.Models auto\n')
        _put(qt, model + '/qmlfolderlistmodelplugin.dll', _image(dll=True))
        self.assertFalse((stage / helper / 'qml/FileDialog.qml').exists())
        shutil.copytree(qt / model, stage / model)
        gx = audit_gxtk7(stage, 'x64')
        (stage / RECEIPT).unlink()
        write_receipt(stage, 'x64', '6.10.2', qt, gx, prefix, stage / 'gxde-aios-desktop.exe',
                      'gxde-aios-desktop.exe', {}, [], qt_qml_dependencies(qt, gx), WINDOWS.parents[1])
        moved = stage.with_name('Moved embedded-only helper')
        stage.rename(moved)
        shutil.rmtree(qt)
        shutil.rmtree(prefix)
        result = verify(moved, 'x64')
        self.assertIn('Qt.labs.folderlistmodel', result['qt']['modules'])
        self.assertIn('Qt.labs.folderlistmodel', result['qt']['modules']['QtQuick.Dialogs.quickimpl']['sourceImports'])
        receipt = moved / RECEIPT
        original = receipt.read_bytes()
        document = json.loads(original)
        document['qtQmlDependencies']['QtQuick.Dialogs.quickimpl']['sources'][0]['imports'].remove('Qt.labs.folderlistmodel')
        receipt.write_text(json.dumps(document), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'inconsistent retained QML dependency union'):
            verify(moved, 'x64')
        receipt.write_bytes(original)
        shutil.rmtree(moved / model)
        with self.assertRaisesRegex(ValueError, 'folderlistmodel'):
            verify(moved, 'x64')

    def test_missing_changed_and_unrecorded_members_fail_by_name(self):
        stage, _, _ = self.stage('x64')
        proof = audit_gxtk7(stage, 'x64')
        extra = _put(stage, 'unrecorded.dll', _image(dll=True))
        with self.assertRaisesRegex(ValueError, 'unrecorded.dll'):
            audit_receipt(stage, 'x64', proof, audit_pe(stage, 'x64'))
        extra.unlink()
        qtcore = stage / 'Qt6Core.dll'
        original = qtcore.read_bytes()
        qtcore.write_bytes(original + b'changed')
        with self.assertRaisesRegex(ValueError, 'Qt6Core.dll.*hash/size mismatch'):
            verify(stage, 'x64')
        qtcore.unlink()
        with self.assertRaisesRegex(ValueError, 'upstream-controls.dll.*missing staged dependency.*qt6core.dll'):
            verify(stage, 'x64')

    def test_retained_provenance_cannot_redirect_to_original_sdk(self):
        stage, _, _ = self.stage('arm64')
        receipt = stage / RECEIPT
        document = json.loads(receipt.read_text(encoding='utf-8'))
        next(entry for entry in document['files'] if entry['kind'] == 'qt')['source'] = 'C:/Qt/SDK/bin/Qt6Core.dll'
        receipt.write_text(json.dumps(document), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'stage-relative path'):
            verify(stage, 'arm64')

    def test_transitive_delay_dependency_is_copied_only_from_explicit_matching_cpu(self):
        for architecture, machine, wrong in (('x64', 0x8664, 0xAA64), ('arm64', 0xAA64, 0x8664)):
            with self.subTest(architecture=architecture):
                stage = self.home / architecture / 'stage'
                qt = self.home / architecture / 'Qt bin'
                runtime = self.home / architecture / 'runtime'
                qt.mkdir(parents=True)
                _put(stage, 'gxde-aios-desktop.exe', _image(machine=machine, delayed=('first.dll',)))
                _put(runtime, 'first.dll', _image(dll=True, machine=machine, imports=('second.dll',)))
                second = _put(runtime, 'second.dll', _image(dll=True, machine=wrong))
                with self.assertRaisesRegex(ValueError, 'second.dll.*expected ' + architecture):
                    complete_imports(stage, [qt, runtime], architecture)
                second.write_bytes(_image(dll=True, machine=machine))
                copied = complete_imports(stage, [qt, runtime], architecture)
                self.assertEqual((stage / 'second.dll').read_bytes(), second.read_bytes())
                self.assertEqual(copied['second.dll']['kind'], 'runtime-1')
                second.unlink()
                (stage / 'second.dll').unlink()
                with self.assertRaisesRegex(ValueError, 'first.dll.*missing second.dll'):
                    complete_imports(stage, [qt, runtime], architecture)

    def test_qt_dependency_cannot_come_from_an_unselected_runtime_kit(self):
        stage, qt, runtime = self.home / 'stage', self.home / 'Qt bin', self.home / 'runtime'
        qt.mkdir()
        _put(stage, 'gxde-aios-desktop.exe', _image(imports=('Qt6Core.dll',)))
        _put(runtime, 'Qt6Core.dll', _image(dll=True))
        with self.assertRaisesRegex(ValueError, 'missing qt6core.dll'):
            complete_imports(stage, [qt, runtime], 'x64')

    def test_conflicting_explicit_runtime_candidates_fail_instead_of_first_wins(self):
        stage, qt = self.home / 'stage', self.home / 'Qt bin'
        qt.mkdir()
        _put(stage, 'gxde-aios-desktop.exe', _image(imports=('runtime.dll',)))
        one, two = self.home / 'one', self.home / 'two'
        _put(one, 'runtime.dll', _image(dll=True))
        _put(two, 'runtime.dll', _image(dll=True, imports=('version.dll',)))
        with self.assertRaisesRegex(ValueError, 'ambiguous dependency runtime.dll'):
            complete_imports(stage, [qt, one, two], 'x64')

    def test_desktop_build_must_bind_the_selected_installed_qml_root(self):
        build, qt, prefix = self.home / 'build', self.home / 'Qt kit', self.home / 'genuine SDK'
        _cache(build, qt, prefix, WINDOWS.parents[1], GXDE_GXTK7_QML_ROOT=self.home / 'other SDK/qml')
        with self.assertRaisesRegex(ValueError, 'GXDE_GXTK7_QML_ROOT'):
            cmake_inputs(build, qt, prefix, WINDOWS.parents[1])

    def test_selected_consumer_source_must_match_build_cache(self):
        build, qt, prefix = self.home / 'build', self.home / 'Qt kit', self.home / 'genuine SDK'
        source = self.home / 'current consumer'
        _cache(build, qt, prefix, source)
        cmake_inputs(build, qt, prefix, source)
        with self.assertRaisesRegex(ValueError, 'CMAKE_HOME_DIRECTORY'):
            cmake_inputs(build, qt, prefix, WINDOWS.parents[1])


    def test_cache_cannot_select_another_build_or_bernese_install(self):
        build, qt, prefix, source = (self.home / name for name in ('build', 'Qt kit', 'genuine SDK', 'source'))
        for key in ('CMAKE_HOME_DIRECTORY', 'CMAKE_CACHEFILE_DIR', 'Qt6_DIR',
                    'GXDE_GXTK7_QML_ROOT', 'GxdeBerneseQt6_DIR'):
            for value in ('', self.home / 'other input'):
                with self.subTest(key=key, value=value):
                    _cache(build, qt, prefix, source, **{key: value})
                    with self.assertRaisesRegex(ValueError, key):
                        cmake_inputs(build, qt, prefix, source)

    def test_prebuilt_exe_must_be_the_selected_build_release_output(self):
        qt, prefix, source = (self.home / name for name in ('Qt kit', 'genuine SDK', 'source'))
        other = _put(self.home / 'other build', 'gxde-aios-desktop.exe', _image())
        configurations = (
            ({}, 'gxde-aios-desktop.exe'),
            ({'CMAKE_CONFIGURATION_TYPES': 'Debug;Release'}, 'Release/gxde-aios-desktop.exe'),
            ({'CMAKE_CONFIGURATION_TYPES': 'Debug;Release', 'CMAKE_RUNTIME_OUTPUT_DIRECTORY': 'bin'},
             'bin/Release/gxde-aios-desktop.exe'),
            ({'CMAKE_CONFIGURATION_TYPES': 'Debug;Release', 'CMAKE_RUNTIME_OUTPUT_DIRECTORY_RELEASE': 'ship'},
             'ship/gxde-aios-desktop.exe'),
        )
        for index, (options, relative) in enumerate(configurations):
            with self.subTest(options=options):
                build = self.home / f'build {index}'
                _cache(build, qt, prefix, source, **options)
                executable = _put(build, relative, _image())
                cmake_inputs(build, qt, prefix, source, executable=executable)
                debug = _put(build, 'Debug/gxde-aios-desktop.exe', _image())
                for wrong in (other, debug):
                    with self.assertRaisesRegex(ValueError, 'selected build Release output'):
                        cmake_inputs(build, qt, prefix, source, executable=wrong)

    def test_prebuilt_exe_cannot_be_a_link_to_another_build(self):
        build, qt, prefix, source = (self.home / name for name in ('build', 'Qt kit', 'genuine SDK', 'source'))
        _cache(build, qt, prefix, source)
        other = _put(self.home / 'other build', 'gxde-aios-desktop.exe', _image())
        executable = build / other.name
        try:
            executable.symlink_to(other)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f'symlink privilege unavailable: {error}')
        with self.assertRaisesRegex(ValueError, 'symlink/junction/reparse'):
            cmake_inputs(build, qt, prefix, source, executable=executable)

    def test_qt_cli_environment_does_not_inherit_developer_resolvers(self):
        qt = self.home / 'selected Qt'
        developer = str(self.home / 'unselected SDK')
        overrides = {'PATH': developer, 'WINEPATH': developer, 'QTDIR': developer,
                     'QT_PLUGIN_PATH': developer, 'QML_IMPORT_PATH': developer, 'QML2_IMPORT_PATH': developer}
        with patch.dict(os.environ, overrides):
            environment = deployment.qt_env(qt)
        for name in ('QTDIR', 'QT_PLUGIN_PATH', 'QML_IMPORT_PATH', 'QML2_IMPORT_PATH'):
            self.assertNotIn(name, environment)
        self.assertNotIn(developer, environment['PATH'])
        if os.name == 'nt':
            self.assertEqual(environment['PATH'].split(os.pathsep)[0], str(qt / 'bin'))
        else:
            self.assertEqual(environment['WINEPATH'], deployment.target_path(qt / 'bin'))

    def test_old_receipt_schema_cannot_skip_retained_helper_imports(self):
        stage, _, _ = self.stage('x64')
        receipt = stage / RECEIPT
        document = json.loads(receipt.read_text(encoding='utf-8'))
        document['schema'] = 'gxde.windows.deployment.v1'
        receipt.write_text(json.dumps(document), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'inconsistent schema'):
            verify(stage, 'x64')


if __name__ == '__main__':
    unittest.main()
