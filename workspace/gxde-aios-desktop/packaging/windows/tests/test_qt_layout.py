"""Small, offline layout fixtures; binary validity belongs to the PE tests."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch


_SPEC = importlib.util.spec_from_file_location(
    'windows_qt_layout', Path(__file__).resolve().parents[1] / 'qt_layout.py',
)
_QT = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_QT)
audit_qt = _QT.audit_qt


_CONFIG = '''[Paths]
Prefix=.
Binaries=.
Libraries=.
Plugins=plugins
QmlImports=qml
Translations=translations
'''
# Independent, reduced SDK descriptors: these fixtures exercise module identity,
# recursive dependencies, optional plugins and the actual GxdeKit Basic fallback.
_MODULES = {
    'QML': (None, 'static\nsystem\n'),
    'QtCore': ('qtqmlcoreplugin', 'depends QtQml auto\n'),
    'QtQml': ('qmlplugin', 'import QML 1.0\nimport QtQml.Models auto\nimport QtQml.WorkerScript auto\n'),
    'QtQml.Models': ('modelsplugin', 'depends QML 1.0\n'),
    'QtQml.WorkerScript': ('workerscriptplugin', 'depends QML 1.0\n'),
    'QtQuick': ('qtquick2plugin', 'import QtQml auto\n'),
    'QtQuick.Controls': ('qtquickcontrols2plugin', 'depends QtQuick\ndefault import QtQuick.Controls.Basic auto\noptional import QtQuick.Controls.Fusion auto\n'),
    'QtQuick.Controls.Basic': ('qtquickcontrols2basicstyleplugin', 'depends QtQuick auto\ndepends QtQuick.Templates auto\nButton 6.0 Button.qml\nBusyIndicator 6.0 BusyIndicator.qml\nMenuItem 6.0 MenuItem.qml\n'),
    'QtQuick.Controls.Basic.impl': ('qtquickcontrols2basicstyleimplplugin', 'depends QtQuick auto\n'),
    'QtQuick.Controls.impl': ('qtquickcontrols2implplugin', 'depends QtQuick auto\ndepends QtQuick.Templates auto\n'),
    'QtQuick.Layouts': ('qquicklayoutsplugin', 'depends QtQuick auto\n'),
    'QtQuick.Shapes': ('qmlshapesplugin', 'depends QtQuick auto\n'),
    'QtQuick.Templates': ('qtquicktemplates2plugin', 'depends QtQuick auto\n'),
    'QtQuick.Window': ('quickwindowplugin', 'import QtQuick auto\n'),
}
_RESOURCES = ('Button.qml', 'BusyIndicator.qml', 'MenuItem.qml',
              'images/check.png', 'images/arrow-indicator.png')


def _name_record(name):
    # Encode fixture RCC data independently of the audit's implementation.
    value = 0
    for char in name:
        value = (value << 4) + ord(char)
        high = value & 0xf0000000
        value = (value ^ (high >> 23)) & 0x0fffffff
    return struct.pack('>HI', len(name), value) + name.encode('utf-16-be')


def _resource_image(*, omit_record=None, omit_url=None):
    # Synthetic RCC-name and compiled-QML URL records, not a pretend PE image.
    # The layout gate must see BOTH forms, not just a DLL with the right name.
    names = ('qt-project.org', 'imports', 'QtQuick', 'Controls', 'Basic',
             'images', 'Button.qml', 'BusyIndicator.qml', 'MenuItem.qml',
             'check.png', 'arrow-indicator.png')
    data = b'layout resource fixture\0'
    data += b''.join(_name_record(name) for name in names if name != omit_record)
    for resource in _RESOURCES:
        if resource != omit_url:
            url = '/qt-project.org/imports/QtQuick/Controls/Basic/' + resource
            data += url.encode('utf-16-le') + b'\0\0'
    return data


def _put(root, name, content=b'layout fixture only\n'):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding='utf-8')
    else:
        path.write_bytes(content)
    return path


def _stage(root):
    _put(root, 'qt.conf', _CONFIG)
    _put(root, 'gxde-aios-desktop.exe')
    for plugin in ('platforms/qwindows.dll', 'imageformats/qsvg.dll', 'iconengines/qsvgicon.dll'):
        _put(root, 'plugins/' + plugin)
    _put(root, 'Qt6QuickControls2Basic.dll', _resource_image())
    for uri, (plugin, declarations) in _MODULES.items():
        directory = 'qml/' + uri.replace('.', '/')
        text = f'module {uri}\n'
        if plugin is not None:
            text += f'optional plugin {plugin}\n'
            _put(root, directory + '/' + plugin + '.dll')
        text += 'prefer :/qt-project.org/imports/' + uri.replace('.', '/') + '/\n'
        _put(root, directory + '/qmldir', text + declarations)
    return root


class QtLayoutTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='qt layout tests ')
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.root = _stage(self.home / 'Original Release')

    def test_moved_release_with_spaces_is_cwd_and_environment_independent(self):
        moved = self.home / 'Moved Release with spaces'
        self.root.rename(moved)
        elsewhere = self.home / 'unrelated cwd'
        elsewhere.mkdir()
        original_cwd = Path.cwd()
        try:
            os.chdir(elsewhere)
            with patch.dict(os.environ, {
                'PATH': str(self.home / 'missing developer SDK'),
                'QT_PLUGIN_PATH': str(self.home / 'outside plugins'),
                'QML_IMPORT_PATH': str(self.home / 'outside qml'),
                'QML2_IMPORT_PATH': str(self.home / 'outside qml2'),
                'QT_QUICK_CONTROLS_STYLE': 'Fusion',
            }):
                report = audit_qt(moved)
        finally:
            os.chdir(original_cwd)
        self.assertIn('QtQuick.Controls.Basic.impl', report['modules'])
        self.assertIn('QtQuick.Shapes', report['modules'])
        self.assertIn('QtQml.WorkerScript', report['modules'])
        self.assertNotIn('QtQuick.Controls.Fusion', report['modules'])
        self.assertNotIn('GxdeKit', report['modules'])
        self.assertIn('GxdeKit', report['embeddedByProductBuild'])
        self.assertEqual(report['plugins']['qpa'], 'plugins/platforms/qwindows.dll')
        self.assertNotIn(str(self.home), json.dumps(report))
        self.assertTrue(all(not Path(path).is_absolute() for path in report['binaryRoots']))

    def test_basic_can_use_embedded_qml_without_loose_qml_files(self):
        basic = self.root / 'qml/QtQuick/Controls/Basic'
        self.assertFalse((basic / 'Button.qml').exists())
        report = audit_qt(self.root)
        resources = report['modules']['QtQuick.Controls.Basic']['resources']
        self.assertEqual(resources['source'], 'embedded')
        self.assertEqual(resources['provider'], 'Qt6QuickControls2Basic.dll')

    def test_missing_modules_and_all_three_dynamic_plugins(self):
        missing = (
            'qml/QtQuick/Controls/Basic/qmldir',
            'qml/QtQuick/Shapes/qmldir',
            'qml/QtCore/qmldir',
            'plugins/platforms/qwindows.dll',
            'plugins/imageformats/qsvg.dll',
            'plugins/iconengines/qsvgicon.dll',
            'qml/QtQuick/Shapes/qmlshapesplugin.dll',
            'qml/QtQuick/Controls/Basic/impl/qtquickcontrols2basicstyleimplplugin.dll',
        )
        for index, dependency in enumerate(missing):
            with self.subTest(dependency=dependency):
                root = _stage(self.home / f'missing case {index}')
                (root / dependency).unlink()
                with self.assertRaises(ValueError) as caught:
                    audit_qt(root)
                self.assertIn(dependency, str(caught.exception))

    def test_missing_transitive_module_names_the_parent(self):
        shutil.rmtree(self.root / 'qml/QtQml/WorkerScript')
        with self.assertRaisesRegex(ValueError, 'QtQml requires QtQml.WorkerScript'):
            audit_qt(self.root)

    def test_qmldir_identity_and_declared_plugin_are_checked(self):
        path = self.root / 'qml/QtQuick/Shapes/qmldir'
        original = path.read_text(encoding='utf-8')
        path.write_text(original.replace('module QtQuick.Shapes', 'module Wrong.Shapes'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'expected module QtQuick.Shapes'):
            audit_qt(self.root)
        path.write_text(original.replace('optional plugin qmlshapesplugin\n', ''), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'runtime plugin qmlshapesplugin'):
            audit_qt(self.root)
        path.write_text(original.replace('qmlshapesplugin', 'differentplugin'), encoding='utf-8')
        _put(self.root, 'qml/QtQuick/Shapes/differentplugin.dll')
        with self.assertRaisesRegex(ValueError, 'runtime plugin qmlshapesplugin'):
            audit_qt(self.root)

    def test_dll_filename_or_resource_url_alone_is_not_resource_evidence(self):
        provider = self.root / 'Qt6QuickControls2Basic.dll'
        for image in (
            b'not a Basic resource provider',
            _resource_image(omit_record='BusyIndicator.qml'),
            _resource_image(omit_url='BusyIndicator.qml'),
            _resource_image(omit_record='check.png'),
        ):
            with self.subTest(image_length=len(image)):
                provider.write_bytes(image)
                with self.assertRaisesRegex(ValueError, 'QtQuick.Controls.Basic.*(?:RCC namespace|embedded resource)'):
                    audit_qt(self.root)

    def test_missing_basic_component_declaration_fails_even_with_embedded_bytes(self):
        path = self.root / 'qml/QtQuick/Controls/Basic/qmldir'
        path.write_text(path.read_text(encoding='utf-8').replace('Button 6.0 Button.qml\n', ''), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'missing runtime component declaration Button.qml'):
            audit_qt(self.root)

    def test_local_basic_component_must_actually_exist(self):
        path = self.root / 'qml/QtQuick/Controls/Basic/qmldir'
        text = path.read_text(encoding='utf-8')
        text = text.replace('prefer :/qt-project.org/imports/QtQuick/Controls/Basic/', 'prefer .')
        path.write_text(text, encoding='utf-8')
        for name in ('Button.qml', 'BusyIndicator.qml', 'MenuItem.qml'):
            _put(path.parent, name, 'import QtQuick\nItem {}\n')
        self.assertEqual(audit_qt(self.root)['modules']['QtQuick.Controls.Basic']['resources']['source'], 'local')
        (path.parent / 'BusyIndicator.qml').unlink()
        with self.assertRaisesRegex(ValueError, 'missing dependency qml/QtQuick/Controls/Basic/BusyIndicator.qml'):
            audit_qt(self.root)

    def test_config_rejects_external_paths_and_fallback_keys(self):
        configs = (
            _CONFIG.replace('Prefix=.', 'Prefix=C:/Developer/Qt'),
            _CONFIG.replace('Plugins=plugins', 'Plugins=../developer/plugins'),
            _CONFIG.replace('QmlImports=qml', 'QmlImports=qml;/outside/qml'),
            _CONFIG + 'Qml2Imports=C:/Developer/Qt/qml\n',
            _CONFIG + '[EffectivePaths]\nPrefix=../sdk\n',
            '[DEFAULT]\nPrefix=.\n' + _CONFIG,
        )
        for config in configs:
            with self.subTest(config=config):
                (self.root / 'qt.conf').write_text(config, encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'qt.conf'):
                    audit_qt(self.root)

    def test_local_resolver_and_embedded_module_overrides_are_rejected(self):
        overrides = ('qt6.conf', 'bin/qt.conf', 'qtquickcontrols2.conf',
                     'gxde-aios-desktop.exe.local', 'qml/GxdeKit/qmldir',
                     'qml/Gxde/Native/qmldir', 'qml/Gxde/Desktop/qmldir')
        for index, override in enumerate(overrides):
            with self.subTest(override=override):
                root = _stage(self.home / f'override case {index}')
                _put(root, override)
                with self.assertRaisesRegex(ValueError, 'override'):
                    audit_qt(root)

    def test_qmldir_cannot_redirect_plugins_or_resources(self):
        path = self.root / 'qml/QtQuick/Shapes/qmldir'
        original = path.read_text(encoding='utf-8')
        cases = (
            original.replace('optional plugin qmlshapesplugin', 'optional plugin qmlshapesplugin ../../../../outside'),
            original.replace('prefer :/qt-project.org/imports/QtQuick/Shapes/', 'prefer C:/SDK/qml/QtQuick/Shapes'),
            original.replace('prefer :/qt-project.org/imports/QtQuick/Shapes/', 'prefer :/unrelated/Shapes/'),
        )
        for text in cases:
            with self.subTest(text=text):
                path.write_text(text, encoding='utf-8')
                with self.assertRaisesRegex(ValueError, '(stage-relative|redirected QML prefer)'):
                    audit_qt(self.root)

    def test_wrong_case_and_windows_aliases_are_rejected(self):
        platform = self.root / 'plugins/platforms/qwindows.dll'
        platform.rename(platform.with_name('QWindows.dll'))
        with self.assertRaisesRegex(ValueError, 'case mismatch.*qwindows.dll'):
            audit_qt(self.root)
        platform.with_name('QWindows.dll').rename(platform)
        if os.name != 'nt':
            alias = _put(self.root, 'qml/ambiguous. ')
            with self.assertRaisesRegex(ValueError, 'ambiguous Windows path'):
                audit_qt(self.root)
            alias.unlink()
        duplicate = platform.with_name('QWINDOWS.DLL')
        if duplicate.exists():
            self.skipTest('filesystem does not allow case-distinct duplicate names')
        duplicate.write_bytes(b'other plugin')
        with self.assertRaisesRegex(ValueError, 'case-ambiguous stage paths'):
            audit_qt(self.root)

    def test_symlink_escape_is_rejected_even_in_an_unused_directory(self):
        outside = self.home / 'outside SDK'
        outside.mkdir()
        link = self.root / 'unused link'
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError as error:
            if os.name == 'nt' and getattr(error, 'winerror', None) == 1314:
                self.skipTest('Windows symlink privilege unavailable')
            raise
        with self.assertRaisesRegex(ValueError, 'symlink/junction/reparse point'):
            audit_qt(self.root)

    @unittest.skipUnless(os.name == 'nt', 'Windows junction behavior')
    def test_junction_escape_is_rejected(self):
        outside = self.home / 'outside SDK'
        outside.mkdir()
        junction = self.root / 'junction to SDK'
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(outside)],
                       check=True, capture_output=True)
        self.addCleanup(junction.rmdir)
        with self.assertRaisesRegex(ValueError, 'symlink/junction/reparse point'):
            audit_qt(self.root)


if __name__ == '__main__':
    unittest.main()
