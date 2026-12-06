#!/usr/bin/env python3
"""Synthetic SDK/Mach-O audit edge cases; no compiler, Apple tool, Qt or image execution."""
import copy
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gxtk7_layout import (BINDING, BUNDLE_LAYOUT, LAYOUT, MODULE, NATIVE, NOTICES, RCC, SOURCES,
                         audit_toolkit, audit_toolkit_links, bundle_path, fingerprint, inspect_install, sha,
                         stage_toolkit_import, stage_toolkit_native)
from macho import ARM64, GX7_SECTION, audit_links, inspect


def synthetic_image(payload, install_id=None, *, loads=(), rpaths=(), cpu=ARM64, platform=1,
                    signature=b'synthetic signature bytes', binding=False, include_section=True, section_kind=0):
    """Emit only the wire structures consumed by the static audit, not runnable machine code."""
    def dylib_command(kind, name):
        value = name.encode('utf-8') + b'\0'
        size = (24 + len(value) + 7) // 8 * 8
        return struct.pack('<6I', kind, size, 24, 0, 0, 0) + value.ljust(size - 24, b'\0')

    offset, vm = 4096, 0x100000000
    linkedit = (offset + len(payload) + 15) // 16 * 16
    text = b'__TEXT'.ljust(16, b'\0')
    name = (GX7_SECTION if binding else '__fixture').encode('ascii').ljust(16, b'\0')
    section_count = int(include_section)
    segment = struct.pack('<II16sQQQQiiII', 0x19, 72 + 80 * section_count, text, vm, 8192,
                          0, offset + len(payload), 5, 5, section_count, 0)
    section = struct.pack('<16s16sQQ8I', name, text, vm + offset, len(payload),
                          offset, 0, 0, 0, section_kind, 0, 0, 0)
    tail = struct.pack('<II16sQQQQiiII', 0x19, 72, b'__LINKEDIT'.ljust(16, b'\0'),
                       vm + 8192, 4096, linkedit, len(signature), 1, 1, 0, 0)
    commands = [segment + (section if include_section else b''), tail,
                struct.pack('<6I', 0x32, 24, platform, 0xc0000, 0xc0000, 0),
                struct.pack('<4I', 0x1d, 16, linkedit, len(signature))]
    if install_id is not None:
        commands.append(dylib_command(0xd, install_id))
    commands.extend(dylib_command(0xc, name) for name in loads)
    for name in rpaths:
        value = name.encode('utf-8') + b'\0'
        size = (12 + len(value) + 7) // 8 * 8
        commands.append(struct.pack('<3I', 0x8000001c, size, 12) + value.ljust(size - 12, b'\0'))
    table = b''.join(commands)
    header = struct.pack('<8I', 0xfeedfacf, cpu, 0, 2 if binding else 6, len(commands), len(table), 0, 0)
    return (header + table).ljust(offset, b'\0') + payload + b'\0' * (linkedit - offset - len(payload)) + signature


class ToolkitAuditEdges(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gxde-sdk-audit-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sdk = self.root / 'selected SDK'
        # GNUInstallDirs may select a non-default prefix-relative library directory.
        self.members = {'plugin': MODULE + '/libgxde_style_pluginplugin.dylib',
                        'backing': 'native/qt6/lib64/libgxde_style_plugin.dylib',
                        'bernese': 'native/qt6/lib64/libgxde-bernese-qt6.0.1.1.dylib',
                        'qmldir': MODULE + '/qmldir', 'typeinfo': MODULE + '/gxde_style_plugin.qmltypes',
                        **{role: 'share/doc/gxde-gxtk7-cross/' + name for role, name in NOTICES.items()}}
        self.payloads = {role: ('synthetic native sections: ' + role).encode('ascii') for role in NATIVE}
        self.ids = {role: '@rpath/' + Path(self.members[role]).name for role in NATIVE}
        self.loads = {'plugin': (self.ids['backing'],), 'backing': (self.ids['bernese'],), 'bernese': ()}
        for role, name in self.members.items():
            path = self.sdk / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if role in NATIVE:
                path.write_bytes(synthetic_image(self.payloads[role], self.ids[role], loads=self.loads[role],
                                                rpaths=('@loader_path',) if role == 'plugin' else ()))
            elif role == 'qmldir':
                path.write_text('module QtQuick.Controls.Gxde\nplugin gxde_style_pluginplugin\n'
                                'typeinfo gxde_style_plugin.qmltypes\n'
                                'import QtQuick.Controls.Basic auto\nprefer ' + RCC + '\n')
            else:
                path.write_text('Synthetic fixture, not an upstream distributable: ' + role + '\n')
        alias = 'native/qt6/lib64/libgxde-bernese-qt6.dylib'
        (self.sdk / alias).symlink_to(Path(self.members['bernese']).name)
        resource_names = ('ApplicationWindow.qml', 'GXMainWindow.qml', 'GXAbstractDialog.qml',
                          'GXSettingsDialog.qml', 'assets/fixture.svg')
        self.document = {'schema': 'gxde.gxtk7-cross.layout.v1', 'platform': 'macos',
                         'architectures': ['arm64'], 'qtVersion': '6.10.1',
                         'module': {'uri': 'QtQuick.Controls.Gxde', 'version': '1.0',
                                    'directory': MODULE, 'resourcePrefix': RCC},
                         'sources': copy.deepcopy(SOURCES),
                         'files': [{'role': role, 'path': name, 'bytes': (self.sdk / name).stat().st_size,
                                    'sha256': sha(self.sdk / name)} for role, name in self.members.items()],
                         'links': [{'role': 'bernese', 'path': alias, 'target': Path(self.members['bernese']).name}],
                         'embedded': [{'source': 'src/style/qml/gxde/' + name, 'url': RCC + name,
                                       'bytes': len(name), 'sha256': hashlib.sha256(name.encode('ascii')).hexdigest()}
                                      for name in resource_names]}
        (self.sdk / LAYOUT).parent.mkdir(parents=True)
        self.save_layout(self.document)

    def save_layout(self, document):
        (self.sdk / LAYOUT).write_text(json.dumps(document))

    def deploy_specimen(self):
        toolkit = inspect_install(self.sdk)
        contents = self.root / 'synthetic.app/Contents'
        contents.mkdir(parents=True)
        stage_toolkit_native(toolkit, contents)
        stage_toolkit_import(toolkit, contents)
        main = contents / 'MacOS/main'
        main.parent.mkdir()
        main.write_bytes(synthetic_image(bytes.fromhex(toolkit['fingerprint']), binding=True,
                                        rpaths=('@executable_path/../Frameworks',)))
        return toolkit, contents, main

    def test_relocated_native_headers_and_signature_do_not_change_payload_binding(self):
        toolkit, contents, main = self.deploy_specimen()
        self.assertEqual(toolkit['library_dirs'], (self.sdk / 'native/qt6/lib64',))
        for role in ('plugin', 'backing'):
            path = contents / bundle_path(self.members[role], role)
            original_payload = inspect(path, fingerprint_payload=True).payload_sha256
            install_id = '@loader_path/' + path.name
            loads = self.loads[role] if role == 'plugin' else ('@loader_path/' + Path(self.members['bernese']).name,)
            path.write_bytes(synthetic_image(self.payloads[role], install_id, loads=loads,
                                            rpaths=('@loader_path',) if role == 'plugin' else (),
                                            signature=b'different synthetic signature of a different length'))
            self.assertNotEqual(sha(path), toolkit['roles'][role]['sha256'])
            self.assertEqual(inspect(path, fingerprint_payload=True).payload_sha256, original_payload)
        self.sdk.rename(self.root / 'SDK unavailable at original path')
        receipt, paths = audit_toolkit(contents, inspect(main))
        links = audit_links(contents, main, [paths[role] for role in NATIVE])
        audit_toolkit_links(receipt, links)
        self.assertEqual(receipt['fingerprint'], toolkit['fingerprint'])
        self.assertEqual(receipt['files']['backing'], 'Frameworks/libgxde_style_plugin.dylib')

    def test_each_native_role_requires_cpu_platform_id_and_original_bytes(self):
        for role in sorted(NATIVE):
            path = self.sdk / self.members[role]
            original = path.read_bytes()
            for label, options, payload, expected in (
                    ('CPU', {'cpu': 0x01000007}, self.payloads[role], 'compatible arm64'),
                    ('platform', {'platform': 2}, self.payloads[role], 'macOS'),
                    ('ID', {'install_id': '@rpath/libunlisted.dylib'}, self.payloads[role], 'declared file/alias'),
                    ('payload', {}, b'X' * len(self.payloads[role]), 'bytes/SHA-256')):
                with self.subTest(role=role, invalid=label):
                    values = {'install_id': self.ids[role], 'loads': self.loads[role], **options}
                    try:
                        path.write_bytes(synthetic_image(payload, **values))
                        with self.assertRaisesRegex(ValueError, expected):
                            inspect_install(self.sdk)
                    finally:
                        path.write_bytes(original)

    def test_each_native_role_remains_bound_after_deployment(self):
        _, contents, main = self.deploy_specimen()
        for role in sorted(NATIVE):
            with self.subTest(role=role):
                path = contents / bundle_path(self.members[role], role)
                original = path.read_bytes()
                try:
                    path.write_bytes(synthetic_image(b'X' * len(self.payloads[role]), self.ids[role],
                                                    loads=self.loads[role]))
                    with self.assertRaisesRegex(ValueError, 'native sections differ'):
                        audit_toolkit(contents, inspect(main))
                finally:
                    path.write_bytes(original)

    def test_native_roles_require_nonempty_file_backed_sections(self):
        toolkit, contents, main = self.deploy_specimen()
        binding_path = contents / BINDING
        original_binding, original_main = binding_path.read_bytes(), main.read_bytes()
        section_identity = b'__TEXT'.ljust(16, b'\0') + b'__fixture'.ljust(16, b'\0')
        ignored = b'ignored file bytes'
        for role in sorted(NATIVE):
            path = self.sdk / self.members[role]
            staged = contents / bundle_path(self.members[role], role)
            original, original_staged = path.read_bytes(), staged.read_bytes()
            cases = [
                ('metadata without sections',
                 synthetic_image(b'', self.ids[role], loads=self.loads[role], include_section=False), b''),
                ('empty section', synthetic_image(b'', self.ids[role], loads=self.loads[role]),
                 section_identity + struct.pack('<QI', 0, 0)),
            ]
            for kind in (1, 0xc, 0x12):
                cases.append((f'zero-fill only {kind:#x}',
                              synthetic_image(ignored, self.ids[role], loads=self.loads[role], section_kind=kind),
                              section_identity + struct.pack('<QI', len(ignored), kind)))
            for label, data, metadata in cases:
                with self.subTest(role=role, invalid=label, scope='installed'):
                    try:
                        path.write_bytes(data)
                        document = copy.deepcopy(self.document)
                        next(record for record in document['files'] if record['role'] == role).update(
                            bytes=path.stat().st_size, sha256=sha(path))
                        self.save_layout(document)
                        with self.assertRaisesRegex(ValueError, 'no nonempty file-backed section'):
                            inspect_install(self.sdk)
                    finally:
                        path.write_bytes(original)
                        self.save_layout(self.document)
                with self.subTest(role=role, invalid=label, scope='relocated'):
                    try:
                        staged.write_bytes(data)
                        binding = copy.deepcopy(toolkit['binding'])
                        # Rebind the metadata-only digest accepted by the old rule, so
                        # neither a stale ledger nor a stale main fingerprint rejects first.
                        binding['nativePayloadSha256'][self.members[role]] = hashlib.sha256(metadata).hexdigest()
                        binding_path.write_text(json.dumps(binding))
                        main.write_bytes(synthetic_image(bytes.fromhex(fingerprint(binding)), binding=True))
                        with self.assertRaisesRegex(ValueError, 'no nonempty file-backed section'):
                            audit_toolkit(contents, inspect(main))
                    finally:
                        staged.write_bytes(original_staged)
                        binding_path.write_bytes(original_binding)
                        main.write_bytes(original_main)

    def test_inventory_rejects_ambiguous_or_escaping_records(self):
        for label, mutate, expected in (
                ('universal layout', lambda d: d.update(architectures=['arm64', 'x86_64']), 'arm64 product'),
                ('license pin', lambda d: d['sources']['GXTK7'].update(license='MIT'), 'source pins'),
                ('duplicate role', lambda d: d['files'].append(d['files'][0]), 'duplicate'),
                ('boolean size', lambda d: d['files'][0].update(bytes=True), 'positive size'),
                ('invalid digest', lambda d: d['files'][0].update(sha256='xyz'), 'SHA-256'),
                ('noncanonical path', lambda d: d['files'][0].update(path=MODULE + '//plugin.dylib'), 'canonical'),
                ('unknown file field', lambda d: d['files'][0].update(alias='ignored'), 'exact file identity'),
                ('collision after flattening', lambda d: d['files'][2].update(path='other/libgxde_style_plugin.dylib'), 'bundle destination'),
                ('notice misidentified by role', lambda d: d['files'][-1].update(path='share/doc/gxde-gxtk7-cross/Other-LICENSE'), 'role/location'),
                ('duplicate alias', lambda d: d['links'].append(d['links'][0]), 'declared native directory'),
                ('escaping alias', lambda d: d['links'][0].update(target='../../escape.dylib'), 'bundle-relative'),
                ('cyclic alias', lambda d: d['links'][0].update(target=Path(d['links'][0]['path']).name), 'cyclic'),
                ('cross-role alias', lambda d: d['links'][0].update(target=Path(self.members['backing']).name), 'declared native file'),
                ('duplicate RCC URL', lambda d: d['embedded'].append(d['embedded'][0]), 'duplicate toolkit RCC'),
                ('unlisted RCC input', lambda d: d['embedded'][0].update(url=RCC + 'Other.qml'), 'RCC resource URL')):
            with self.subTest(invalid=label):
                document = copy.deepcopy(self.document)
                mutate(document)
                self.save_layout(document)
                try:
                    with self.assertRaisesRegex(ValueError, expected):
                        inspect_install(self.sdk)
                finally:
                    self.save_layout(self.document)
        for role in self.members:
            with self.subTest(missing=role):
                document = copy.deepcopy(self.document)
                document['files'] = [record for record in document['files'] if record['role'] != role]
                self.save_layout(document)
                try:
                    with self.assertRaisesRegex(ValueError, 'missing roles'):
                        inspect_install(self.sdk)
                finally:
                    self.save_layout(self.document)

    def test_duplicate_json_keys_cannot_shadow_the_reviewed_platform(self):
        original = (self.sdk / LAYOUT).read_text()
        (self.sdk / LAYOUT).write_text(original[:-1] + ', "platform": "macos"}')
        with self.assertRaisesRegex(ValueError, 'duplicate JSON key'):
            inspect_install(self.sdk)

    def test_self_consistent_binding_swap_cannot_replace_main_attestation(self):
        toolkit, contents, main = self.deploy_specimen()
        document = copy.deepcopy(self.document)
        document['embedded'][0]['sha256'] = '0' * 64
        (contents / BUNDLE_LAYOUT).write_text(json.dumps(document))
        (contents / BINDING).write_text(json.dumps({**toolkit['binding'], 'layoutSha256': sha(contents / BUNDLE_LAYOUT)}))
        with self.assertRaisesRegex(ValueError, 'genuine-toolkit build-time fingerprint'):
            audit_toolkit(contents, inspect(main))

    def test_descriptor_must_select_the_inventoried_plugin_not_an_arbitrary_name(self):
        path = self.sdk / self.members['qmldir']
        path.write_text(path.read_text().replace('plugin gxde_style_pluginplugin', 'plugin unrelated'))
        document = copy.deepcopy(self.document)
        next(record for record in document['files'] if record['role'] == 'qmldir').update(
            bytes=path.stat().st_size, sha256=sha(path))
        self.save_layout(document)
        with self.assertRaisesRegex(ValueError, 'authoritative plugin file/aliases'):
            inspect_install(self.sdk)

    def test_regular_inventory_member_cannot_be_replaced_with_a_symlink(self):
        path = self.sdk / self.members['backing']
        actual = path.with_name('uninventoried.dylib')
        path.rename(actual)
        path.symlink_to(actual.name)
        with self.assertRaisesRegex(ValueError, 'final regular toolkit member'):
            inspect_install(self.sdk)

    def test_deferred_import_survives_parent_deployment_and_relocation(self):
        alias = MODULE + '/libgxde_style_alias.dylib'
        real = Path(self.members['plugin']).name
        (self.sdk / alias).symlink_to(real)
        self.document['links'].append({'role': 'plugin', 'path': alias, 'target': real})
        self.save_layout(self.document)
        toolkit = inspect_install(self.sdk)
        app = self.root / 'first.app'
        contents = app / 'Contents'; contents.mkdir(parents=True)
        stage_toolkit_native(toolkit, contents)
        # Qt skips an entire import if the directory already exists, even without a qmldir.
        parents = {'QtQuick': 'module QtQuick', 'QtQuick/Controls': 'module QtQuick.Controls'}
        for directory, descriptor in parents.items():
            module = contents / 'Resources/qml' / directory
            if not module.is_dir():
                module.mkdir(parents=True)
                (module / 'qmldir').write_text(descriptor)
        stage_toolkit_import(toolkit, contents)
        self.sdk.rename(self.root / 'SDK moved away')
        contents = app.rename(self.root / 'moved bundle.app') / 'Contents'
        for directory, descriptor in parents.items():
            self.assertEqual((contents / 'Resources/qml' / directory / 'qmldir').read_text(), descriptor)
        for member in (self.members['plugin'], alias):
            link = contents / 'Resources' / member
            self.assertTrue(link.is_symlink())
            self.assertFalse(link.readlink().is_absolute())
            self.assertEqual(link.resolve(strict=True), contents / 'PlugIns/quick' / real)
        self.assertEqual(sha(link), toolkit['roles']['plugin']['sha256'])

    def test_same_bytes_at_an_unbound_plugin_entry_are_not_accepted(self):
        _, contents, main = self.deploy_specimen()
        link = contents / 'Resources' / self.members['plugin']
        data = link.read_bytes()
        link.unlink()
        link.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'QML entry does not link to the bound plugin'):
            audit_toolkit(contents, inspect(main))

    def test_staging_never_follows_a_parent_directory_symlink(self):
        toolkit = inspect_install(self.sdk)
        contents = self.root / 'Contents'; contents.mkdir()
        outside = self.root / 'outside'; outside.mkdir()
        (contents / 'Resources').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'non-local toolkit staging directory'):
            stage_toolkit_import(toolkit, contents)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
