#!/usr/bin/env python3
"""Narrow Debian metadata/extraction cases; host ELF fixtures are never executed."""
import configparser
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import struct
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_deb
from build_deb import (DEFAULT_MAINTAINER, SOURCE, environment, parallel_jobs, validate_cache,
                       validate_identity, write_control, write_documentation)
from dependencies import DependencyError, external_computer_use, inspect_elf
from host_profile import PLUGINS, _require_control_links, _require_layout, _require_provider, check_host
from verify import (APP, ENTRIES, NATIVE_HELPER, SAFETY_ENTRY, audit_archive, desktop_entry,
                    inspect_payload, safe_member, verify_package)


class BuildCacheContract(unittest.TestCase):
    def test_reused_delivery_cache_cannot_omit_or_disable_native_control(self):
        values = {'CMAKE_HOME_DIRECTORY': str(SOURCE), 'CMAKE_BUILD_TYPE': 'Release',
                  'CMAKE_INSTALL_PREFIX': '/usr', 'CMAKE_INSTALL_BINDIR': 'bin',
                  'CMAKE_INSTALL_DATADIR': 'share', 'CMAKE_INSTALL_LIBEXECDIR': 'libexec',
                  'GXDE_GXTK7_QML_ROOT': '/usr/lib/fixture/qml'}
        base = ''.join(key + ':STRING=' + value + '\n' for key, value in values.items())
        with tempfile.TemporaryDirectory(prefix='gxde-deb-cache-') as directory:
            build = Path(directory)
            for native in ('', 'GXDE_BUILD_COMPUTER_USE:BOOL=OFF\n'):
                with self.subTest(native=native):
                    (build / 'CMakeCache.txt').write_text(base + native, encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'GXDE_BUILD_COMPUTER_USE=ON'):
                        validate_cache(build, {'qml_root': values['GXDE_GXTK7_QML_ROOT']})

    def test_parallel_jobs_uses_full_cpu_count_and_falls_back_to_one(self):
        with patch.object(build_deb.os, 'cpu_count', return_value=16):
            self.assertEqual(parallel_jobs(), '16')
            with tempfile.TemporaryDirectory(prefix='gxde-deb-env-') as directory:
                env = environment(Path(directory))
            self.assertEqual(env['CMAKE_BUILD_PARALLEL_LEVEL'], '16')
            self.assertEqual(env['CMAKE_AUTOGEN_PARALLEL'], '16')
            self.assertEqual(env['DPKG_DEB_THREADS_MAX'], '16')
        with patch.object(build_deb.os, 'cpu_count', return_value=None):
            self.assertEqual(parallel_jobs(), '1')
            with tempfile.TemporaryDirectory(prefix='gxde-deb-env-') as directory:
                env = environment(Path(directory))
            self.assertEqual(env['CMAKE_BUILD_PARALLEL_LEVEL'], '1')
            self.assertEqual(env['CMAKE_AUTOGEN_PARALLEL'], '1')

    def test_build_package_uses_os_cpu_count_for_configure_and_build(self):
        recorded = []

        class StopAfterBuild(RuntimeError):
            pass

        def fake_run(argv, **_kwargs):
            recorded.append(list(argv))
            if argv[:2] == ['cmake', '--build']:
                raise StopAfterBuild('stop after build command check')
            return subprocess.CompletedProcess(argv, 0)

        with tempfile.TemporaryDirectory(prefix='gxde-deb-par-') as directory:
            root = Path(directory)
            args = SimpleNamespace(build_dir=root / 'build', output=root / 'out',
                                   version='0.1.0+local1', maintainer=DEFAULT_MAINTAINER,
                                   expect_system=None, dsh_runtime_dir=None, external_computer_use=False,
                                   profile=None, build_node=None, portal_media_dir=None, chromium_notices_dir=None)
            with patch.object(build_deb.os, 'cpu_count', return_value=12), \
                    patch.object(build_deb, 'validate_identity'), \
                    patch.object(build_deb, 'preflight_gxtk7', return_value={'qml_root': '/usr/lib/qml', 'bernese_prefix': '/usr'}), \
                    patch.object(build_deb, 'validate_cache', return_value={}), \
                    patch.object(build_deb.subprocess, 'run', side_effect=fake_run):
                with self.assertRaises(StopAfterBuild):
                    build_deb.build_package(args)
        configure = next(argv for argv in recorded if argv[:2] == ['cmake', '-S'])
        build = next(argv for argv in recorded if argv[:2] == ['cmake', '--build'])
        self.assertIn('-DCMAKE_AUTOGEN_PARALLEL=12', configure)
        self.assertNotIn('-DCMAKE_AUTOGEN_PARALLEL=2', configure)
        self.assertEqual(build[-2:], ['--parallel', '12'])


class PackageContract(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='gxde-deb-contract-')
        self.root = Path(self.temporary.name)
        self.stage = self.root / 'payload'
        app = self.stage / 'usr/bin' / APP
        app.parent.mkdir(parents=True)
        shutil.copy2(shutil.which('true'), app)
        self.architecture = inspect_elf(app)['architecture']
        shutil.copy2(app, app.with_name(NATIVE_HELPER))
        for mode, (desktop_id, icon) in ENTRIES.items():
            entry = self.stage / 'usr/share/applications' / desktop_id
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text('[Desktop Entry]\nType=Application\nName=Local fixture ' + mode + '\n'
                             'TryExec=' + APP + '\nExec=' + APP + ' --' + mode + '\n'
                             'Icon=' + icon + '\nTerminal=false\nCategories=Utility;\n', encoding='utf-8')
            picture = self.stage / 'usr/share/icons/hicolor/scalable/apps' / (icon + '.svg')
            picture.parent.mkdir(parents=True, exist_ok=True)
            picture.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><path d="M1 1h14v14H1z"/></svg>\n')
        safety = self.stage / 'usr/share/applications' / SAFETY_ENTRY
        safety.write_text('[Desktop Entry]\nType=Application\nName=Computer-use safety\n'
                          'TryExec=' + NATIVE_HELPER + '\nExec=' + NATIVE_HELPER + ' --safety\n'
                          'Icon=preferences-system\nTerminal=false\nCategories=Settings;System;\n',
                          encoding='utf-8')
        for directory in [self.stage, *[p for p in self.stage.rglob('*') if p.is_dir()]]:
            directory.chmod(0o755)

    def tearDown(self):
        self.temporary.cleanup()

    def dependencies(self, qt='6.10.0'):
        return {'architecture': self.architecture, 'depends': 'libqt6core6t64 (>= ' + qt + '), '
                'qml6-module-qtquick-controls-gxde (>= 0.1.4-4), libgxde-bernese-qt6-0 (>= 1.0.3-gxde6)',
                'target': {'id': 'fixture', 'version_id': '0'}}

    def test_documentation_keeps_shipped_notices_readable(self):
        licenses = self.stage / 'usr/share/doc' / APP / 'licenses'
        notices = licenses / 'alibaba-presets'
        notices.mkdir(parents=True)
        for directory in (licenses, notices):
            directory.chmod(0o755)
        source = SOURCE.parent / 'gxde-aios-plugins/packages/workspace'
        names = ('LICENSE-alibaba-presets.txt', 'NOTICE-alibaba-presets-upstream.txt', 'NOTICE-alibaba-presets.txt')
        for name in names:
            shutil.copyfile(source / name, notices / name)
        write_documentation(self.stage, self.dependencies())
        for directory in (licenses, notices):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
        for name in names:
            self.assertEqual((notices / name).read_bytes(), (source / name).read_bytes())

    def test_project_release_documents_host_and_separate_safety_package(self):
        metadata = self.dependencies()
        metadata['depends'] += ', gxde-computer-use (= 1.1.0)'
        metadata['helper_binding'] = {'helperSha256': 'a' * 64}
        write_documentation(self.stage, metadata, profile='full')
        write_control(self.stage, '0.1.0', build_deb.PROJECT_MAINTAINER, metadata, profile='full')
        readme = (self.stage / 'usr/share/doc' / APP / 'README.Debian').read_text()
        control = (self.stage / 'DEBIAN/control').read_text()
        for text in (readme, control):
            self.assertIn('/usr/libexec/gxde-aios/host', text)
            self.assertIn('gxde-computer-use', text)
            self.assertNotIn('local verification artifact', text)
        self.assertIn('apt remove gxde-aios-desktop', readme)
        self.assertNotIn('example.invalid', control)

    def test_control_source_notice_matches_installed_capability(self):
        for profile in (None, 'computer-use-only', 'full', 'browser-use-only', 'slim'):
            with self.subTest(profile=profile):
                stage = self.stage / (profile or 'local')
                (stage / 'usr/share').mkdir(parents=True)
                write_documentation(stage, self.dependencies(), profile=profile)
                doc = stage / 'usr/share/doc' / APP
                notice = (doc / 'copyright').read_text()
                recipe = doc / 'chromium-source.sh'
                self.assertEqual(recipe.is_file(), profile == 'full')
                if profile == 'full':
                    self.assertEqual(recipe.read_bytes(), Path(build_deb.__file__).with_name(recipe.name).read_bytes())
                for term in ('bash /usr/share/doc/gxde-aios-desktop/chromium-source.sh',
                             'chrome Rust attribution index',
                             'adler2-v2 | 2.0.1 | Apache-2.0 | input',
                             'adler2-2.0.1 (Apache-2.0) | defined',
                             'icu_locale_data-v2 | 2.2.0 | Unicode-3.0 | data'):
                    self.assertEqual(term in notice, profile == 'full')
                self.assertNotIn('cxxbridge-cmd-v1', notice)
                for term in ('Copyright (c) 2020-2024 Dmitry Dygalo',
                             'This software is based in part on the work of the Independent JPEG Group.'):
                    self.assertEqual(term in notice, profile in ('browser-use-only', 'full'))
                for term in ('dsh-computer-use-gxde', 'Mozilla Public License 2.0',
                             'workspace/gxde-aios-platform/provider', '/usr/share/doc/gxde-computer-use/LICENSE',
                             'source.tar.gz'):
                    self.assertEqual(term in notice, profile in ('computer-use-only', 'full'))

    def test_managed_modes_require_prepared_host_and_are_mutually_exclusive(self):
        command = [sys.executable, '-B', build_deb.__file__, '--build-dir', str(self.root / 'build'),
                   '--output', str(self.root / 'out'), '--version', '1']
        for flag in ('--project-release', '--complete', '--computer-use-only', '--browser-use-only', '--slim'):
            with self.subTest(flag=flag):
                result = subprocess.run([*command, flag], capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)
                self.assertIn('requires --dsh-runtime-dir', result.stderr)
                other = '--browser-use-only' if flag == '--computer-use-only' else '--computer-use-only'
                self.assertEqual(subprocess.run([*command, flag, other], capture_output=True).returncode, 2)
        for profile in ('browser-use-only', 'slim'):
            args = SimpleNamespace(profile=profile, dsh_runtime_dir=self.root, portal_media_dir=self.root,
                                   external_computer_use=True, chromium_notices_dir=None)
            with self.assertRaisesRegex(ValueError, 'cannot be combined with --external-computer-use'):
                build_deb.build_package(args)

    def test_full_rejects_incomplete_chromium_notices_before_creating_output(self):
        notices = self.root / 'chromium'
        notices.mkdir()
        (notices / 'LICENSE').write_text('Chromium')
        (notices / 'about_credits.html').write_text('<html>Credits</html>')
        output = self.root / 'out'
        result = subprocess.run([sys.executable, '-B', build_deb.__file__, '--project-release',
                                 '--build-dir', self.root / 'build', '--output', output, '--version', '1',
                                 '--dsh-runtime-dir', self.stage, '--portal-media-dir', self.root,
                                 '--chromium-notices-dir', notices], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('incomplete or mismatched Chromium', result.stderr)
        self.assertFalse(output.exists())

    def package(self, qt='6.10.0', depends=None, profile=None, extra=''):
        metadata = self.dependencies(qt)
        if profile in ('full', 'computer-use-only'):
            metadata['depends'] += ', gxde-computer-use (= 1.1.0)'
            metadata['helper_binding'] = {'helperSha256': 'a' * 64}
        if depends is not None:
            metadata['depends'] = depends
        control = self.stage / 'DEBIAN'
        if control.exists():
            shutil.rmtree(control)
        write_control(self.stage, '0.1.0+localtest1', DEFAULT_MAINTAINER, metadata, profile=profile)
        if extra:
            with (control / 'control').open('a') as stream:
                stream.write(extra + '\n')
        package = self.root / 'fixture.deb'
        subprocess.run(['dpkg-deb', '--root-owner-group', '--uniform-compression', '-Zzstd', '--build', self.stage, package],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return package

    def archive_package(self, members):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w') as archive:
            for member in members:
                archive.addfile(member)
        control = io.BytesIO()
        with tarfile.open(fileobj=control, mode='w'):
            pass
        package = self.root / 'crafted.deb'
        with package.open('wb') as output:
            output.write(b'!<arch>\n')
            for name, content in [('debian-binary', b'2.0\n'), ('control.tar', control.getvalue()),
                                  ('data.tar', data.getvalue())]:
                header = f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(content):<10}`\n"
                output.write(header.encode('ascii'))
                output.write(content)
                if len(content) % 2:
                    output.write(b'\n')
        return package

    def test_real_deb_round_trip_preserves_desktop_and_safety_entrypoints(self):
        before = inspect_payload(self.stage)
        result = verify_package(self.package(), self.root / 'extracted with spaces')
        self.assertEqual(result['payload']['elf']['sha256'], before['elf']['sha256'])
        self.assertEqual(result['payload']['desktopEntries'], before['desktopEntries'])
        self.assertEqual(result['payload']['nativeHelper'], before['nativeHelper'])
        self.assertEqual(result['payload']['safetyEntry'], before['safetyEntry'])
        self.assertEqual(result['package']['control']['Maintainer'], DEFAULT_MAINTAINER)
        self.assertEqual(result['package']['control']['Depends'], self.dependencies()['depends'])
        self.assertEqual(result['package']['control']['Recommends'], 'espeak-ng')
        self.assertEqual(result['package']['control']['Suggests'], 'ffmpeg')
        self.assertFalse(result['installationPerformed'])
        self.assertFalse(result['applicationStarted'])

    def test_project_release_deb_cannot_omit_the_media_component(self):
        (self.stage / 'usr/bin' / NATIVE_HELPER).unlink()
        (self.stage / 'usr/share/applications' / SAFETY_ENTRY).unlink()
        for profile in ('full', 'browser-use-only', 'computer-use-only'):
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, 'required PortalMedia component'):
                verify_package(self.package(profile=profile), self.root / ('missing-media-' + profile))

    def test_debian_capability_metadata_must_match_the_profile(self):
        base = self.dependencies()['depends']
        bound = base + ', gxde-computer-use (= 1.1.0)'
        for profile, depends in [('computer-use-only', base), ('full', base), ('browser-use-only', bound)]:
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, 'conflicting helper'):
                verify_package(self.package(profile=profile, depends=depends), self.root / 'bad-dependency')
        for profile, extra, error in [('browser-use-only', 'X-GXDE-Computer-Use-SHA256: ' + 'a' * 64, 'helper SHA256'),
                                      ('slim', 'X-GXDE-Portal-Media: 1', 'PortalMedia release marker'),
                                      (None, 'X-GXDE-Host-Profile: mystery', 'invalid Debian Host profile')]:
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, error):
                verify_package(self.package(profile=profile, extra=extra), self.root / 'bad-marker')
        with self.assertRaisesRegex(DependencyError, 'system browser'):
            verify_package(self.package(profile='computer-use-only', depends=bound + ', chromium | other'),
                           self.root / 'system-chromium')
        with self.assertRaisesRegex(DependencyError, 'gxde-computer-use in Pre-Depends'):
            verify_package(self.package(profile='browser-use-only', extra='Pre-Depends: gxde-computer-use'),
                           self.root / 'hidden-dependency')

    def test_single_capability_package_cannot_hide_a_second_backend(self):
        (self.stage / 'usr/bin' / NATIVE_HELPER).unlink()
        (self.stage / 'usr/share/applications' / SAFETY_ENTRY).unlink()
        for profile, name in [('computer-use-only', 'chrome'), ('browser-use-only', 'gxde-dsh-computer-use'),
                              ('full', 'gxde-dsh-windows-consent'), ('slim', 'chrome_crashpad_handler')]:
            member = self.stage / 'usr/bin' / name
            shutil.copy2(self.stage / 'usr/bin' / APP, member)
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, name):
                verify_package(self.package(profile=profile), self.root / name)
            member.unlink()

    def test_external_helper_requires_independent_versioned_dependency_and_no_duplicate_files(self):
        base = self.dependencies()['depends']
        depends = base + ', gxde-computer-use (>= 1.1.0)'
        for relative in ('usr/bin/' + NATIVE_HELPER, 'usr/share/applications/' + SAFETY_ENTRY):
            with self.assertRaisesRegex(ValueError, 'already owns ' + relative):
                verify_package(self.package(depends=depends), self.root / ('duplicate-' + Path(relative).name))
            (self.stage / relative).unlink()
        result = verify_package(self.package(depends=depends), self.root / 'external')
        self.assertTrue(result['payload']['externalComputerUse'])
        self.assertIsNone(result['payload']['nativeHelper'])
        self.assertIsNone(result['payload']['safetyEntry'])
        with self.assertRaisesRegex(ValueError, 'missing package file: usr/bin/gxde-computer-use'):
            verify_package(self.package(), self.root / 'missing')
        for suffix in ('', ' (>= 1.0.9)', ' (>= 1.1.0) | substitute', ':any (>= 1.1.0)'):
            with self.subTest(suffix=suffix), self.assertRaisesRegex(DependencyError, 'gxde-computer-use >= 1.1.0'):
                verify_package(self.package(depends=base + ', gxde-computer-use' + suffix), self.root / 'weak')

    def test_bound_helper_requires_the_exact_version_without_substitutes(self):
        for expression in ('libc6', 'gxde-computer-use (>= 1.1.0)', 'gxde-computer-use (= 1.1.1)',
                           'gxde-computer-use (= 1.1.0) | other', 'gxde-computer-use:any (= 1.1.0)'):
            with self.subTest(expression=expression), self.assertRaises(DependencyError):
                external_computer_use(expression, bound_version='1.1.0')

    def test_no_installed_helper_copy_even_under_the_host(self):
        helper = self.stage / 'usr/bin' / NATIVE_HELPER
        nested = self.stage / 'usr/libexec/gxde-aios/host/bin' / NATIVE_HELPER
        nested.parent.mkdir(parents=True)
        helper.rename(nested)
        (self.stage / 'usr/share/applications' / SAFETY_ENTRY).unlink()
        with self.assertRaisesRegex(ValueError, 'duplicate computer-use'):
            inspect_payload(self.stage, external_helper=True)
        with self.assertRaisesRegex(ValueError, 'duplicate computer-use'):
            inspect_payload(self.stage, profile='slim')

    def test_slim_neither_owns_nor_requires_the_helper_but_requires_a_host(self):
        (self.stage / 'usr/bin' / NATIVE_HELPER).unlink()
        (self.stage / 'usr/share/applications' / SAFETY_ENTRY).unlink()
        with self.assertRaisesRegex(ValueError, 'requires the Host'):
            verify_package(self.package(profile='slim'), self.root / 'no-host')
        with self.assertRaisesRegex(ValueError, 'conflicting helper'):
            verify_package(self.package(profile='slim', depends=self.dependencies()['depends'] +
                                        ', gxde-computer-use (= 1.1.0)'), self.root / 'conflicting')

    def test_declared_profiles_must_match_both_component_roots_and_manifest(self):
        profiles = {'slim': (False, False), 'computer-use-only': (True, False),
                    'browser-use-only': (False, True), 'full': (True, True)}
        for actual, (computer, browser) in profiles.items():
            host = self.root / actual
            host.mkdir()
            manifest = {'browserExecutable': None, 'versions': {}}
            if computer:
                manifest['computerUse'] = {'schemaVersion': 2}
                manifest['versions']['gxde-dsh-computer-use'] = '1.0.2'
                (host / 'node_modules/gxde-dsh-computer-use').mkdir(parents=True)
            if browser:
                manifest.update(browserExecutable='browsers/chrome', browserRevision='1243',
                                browserSha256='a' * 64, browserTreeSha256='b' * 64)
                manifest['versions']['chromium'] = '153.0.8010.12'
                (host / 'browsers').mkdir()
            scripts = host / 'scripts'
            scripts.mkdir()
            browser_files = ('browser-cache.mjs', 'browser-runtime.mjs', 'browser-pins.json')
            if actual != 'computer-use-only':
                for name in browser_files:
                    shutil.copy(PLUGINS / 'scripts' / name, scripts / name)
            for declared in profiles:
                with self.subTest(actual=actual, declared=declared):
                    if actual == declared:
                        _require_layout(host, manifest, declared)
                    else:
                        with self.assertRaisesRegex(ValueError, 'mismatch'):
                            _require_layout(host, manifest, declared)
            for name in browser_files:
                path = scripts / name
                if actual == 'computer-use-only':
                    shutil.copy(PLUGINS / 'scripts' / name, path)
                else:
                    path.unlink()
                with self.subTest(actual=actual, changed=name), self.assertRaisesRegex(ValueError, name):
                    _require_layout(host, manifest, actual)
                path.write_text('different release')
                with self.subTest(actual=actual, stale=name), self.assertRaisesRegex(ValueError, name):
                    _require_layout(host, manifest, actual)
                path.unlink()
                for target in ('absent', PLUGINS / 'scripts' / name):
                    path.symlink_to(target)
                    with self.subTest(actual=actual, link=name, target=target), self.assertRaisesRegex(ValueError, name):
                        _require_layout(host, manifest, actual)
                    path.unlink()
                if actual != 'computer-use-only':
                    shutil.copy(PLUGINS / 'scripts' / name, path)
            for key in manifest.keys() - {'versions'}:
                with self.subTest(actual=actual, missing=key), self.assertRaisesRegex(ValueError, 'mismatch'):
                    _require_layout(host, {k: v for k, v in manifest.items() if k != key}, actual)
            for name in manifest['versions']:
                versions = manifest['versions'].copy()
                del versions[name]
                with self.subTest(actual=actual, missing=name), self.assertRaisesRegex(ValueError, 'mismatch'):
                    _require_layout(host, {**manifest, 'versions': versions}, actual)
            for name in ('browsers', 'node_modules/gxde-dsh-computer-use'):
                member = host / name
                if member.exists():
                    member.rmdir()
                else:
                    member.parent.mkdir(exist_ok=True)
                    member.symlink_to('absent')
                with self.subTest(actual=actual, changed=name), self.assertRaisesRegex(ValueError, 'mismatch'):
                    _require_layout(host, manifest, actual)
                if member.is_symlink():
                    member.unlink()
                else:
                    member.mkdir()

    def test_control_workspace_links_cannot_import_external_or_missing_payloads(self):
        modules = self.stage / 'node_modules'
        modules.mkdir()
        (self.stage / 'packages/workspace').mkdir(parents=True)
        (modules / 'gxde-plugin-workspace').symlink_to('../packages/workspace')
        _require_control_links(self.stage)
        link = modules / 'alias'
        (self.root / 'external').mkdir()
        for target in ('../scripts/browser-cache.mjs', '../../external', self.stage / 'packages/workspace', '..', 'alias'):
            link.symlink_to(target)
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'Host link: node_modules/alias'):
                _require_control_links(self.stage)
            link.unlink()

    def test_disabled_capabilities_reject_stale_declarations(self):
        slim = {'browserExecutable': None, 'versions': {}}
        for key, value in (('computerUse', None), ('browserRevision', '1243'), ('browserExecutable', '../chrome'),
                           ('versions', {'chromium': '153'}), ('versions', {'gxde-dsh-computer-use': '1.0.2'})):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'slim Host'):
                _require_layout(self.stage, {**slim, key: value}, 'slim')

    def test_candidate_node_cannot_be_its_own_verifier(self):
        node = self.stage / 'usr/bin' / APP
        alias = self.root / 'node'
        alias.symlink_to(node)
        candidate = self.stage / 'node_modules/node/bin/node'
        candidate.parent.mkdir(parents=True)
        candidate.hardlink_to(node)
        hardlink = self.root / 'node-copy'
        hardlink.hardlink_to(candidate)
        for path in (node, alias, hardlink):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'outside the candidate'):
                check_host(self.stage, 'full', build_node=path)

    def test_full_rejects_legacy_or_redirected_helper_before_loading_provider(self):
        binding = {'schemaVersion': 2, 'package': 'gxde-dsh-computer-use', 'provider': 'gxde-computer-use-linux',
                   'helper': '/usr/bin/gxde-computer-use', 'helperVersion': '1.1.0', 'helperSha256': 'b' * 64}
        for change in ({'schemaVersion': 1}, {'helper': 'bin/gxde-computer-use'}, {'helper': '../bin/helper'},
                       {'helperVersion': None}, {'helperSha256': '0' * 63}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'independent'):
                _require_provider(self.stage, {'computerUse': {**binding, **change}})

    def test_root_only_host_parent_prevents_desktop_user_access(self):
        parent = self.stage / 'usr/libexec/gxde-aios'
        (parent / 'host').mkdir(parents=True)
        parent.chmod(0o700)
        with self.assertRaisesRegex(ValueError, 'not traversable.*usr/libexec/gxde-aios'):
            verify_package(self.package(), self.root / 'inaccessible-host')

    def test_declared_old_qt_cannot_be_accepted_as_installable(self):
        with self.assertRaisesRegex(ValueError, 'older than 6.8.2'):
            verify_package(self.package('6.8.1'), self.root / 'old-qt-extract')
        accepted = verify_package(self.package('6.8.2'), self.root / 'trixie-qt-extract')
        self.assertEqual(accepted['status'], 'passed')

    def test_missing_genuine_toolkit_runtime_is_rejected_before_extraction(self):
        for missing in ('qml6-module-qtquick-controls-gxde', 'libgxde-bernese-qt6-0'):
            expression = ', '.join(part for part in self.dependencies()['depends'].split(', ')
                                   if not part.startswith(missing + ' '))
            with self.subTest(missing=missing), self.assertRaisesRegex(DependencyError, missing):
                verify_package(self.package(depends=expression), self.root / ('missing-' + missing))

    def test_old_or_optional_substitute_toolkit_dependencies_are_rejected(self):
        expression = self.dependencies()['depends']
        for changed in (expression.replace('0.1.4-4', '0.1.0'),
                        expression.replace('1.0.3-gxde6', '1.0.3-gxde1'),
                        expression.replace('qml6-module-qtquick-controls-gxde (>= 0.1.4-4)',
                                           'qml6-module-qtquick-controls-gxde (>= 0.1.4-4) | qtquick-controls-gxde')):
            with self.subTest(depends=changed), self.assertRaises(DependencyError):
                verify_package(self.package(depends=changed), self.root / 'unaccepted-toolkit')

    def test_foreign_architecture_is_not_a_label_change(self):
        other = 'arm64' if self.architecture != 'arm64' else 'amd64'
        with self.assertRaisesRegex(ValueError, 'architecture does not match'):
            inspect_payload(self.stage, other)

    def test_missing_native_helper_or_safety_menu_is_refused(self):
        for relative in ('usr/bin/' + NATIVE_HELPER, 'usr/share/applications/' + SAFETY_ENTRY):
            path = self.stage / relative
            saved, mode = path.read_bytes(), path.stat().st_mode & 0o777
            path.unlink()
            with self.subTest(path=relative), self.assertRaisesRegex(ValueError, path.name):
                inspect_payload(self.stage)
            path.write_bytes(saved)
            path.chmod(mode)

    def test_native_helper_must_be_executable_regular_elf(self):
        helper = self.stage / 'usr/bin' / NATIVE_HELPER
        for mode in (0o644, 0o700):
            helper.chmod(mode)
            with self.subTest(mode=oct(mode)), self.assertRaisesRegex(
                    ValueError, 'native helper must be an executable regular ELF'):
                inspect_payload(self.stage)
        helper.unlink()
        helper.symlink_to(APP)
        with self.assertRaisesRegex(ValueError, 'native helper must be an executable regular ELF'):
            inspect_payload(self.stage)
        helper.unlink()
        helper.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        helper.chmod(0o755)
        with self.assertRaisesRegex(DependencyError, 'Not an ELF'):
            inspect_payload(self.stage)

    def test_native_helper_object_or_core_file_is_not_an_executable(self):
        helper = self.stage / 'usr/bin' / NATIVE_HELPER
        order = inspect_elf(helper)['byte_order']
        for kind in (1, 4):
            with helper.open('r+b') as stream:
                stream.seek(16)
                stream.write(kind.to_bytes(2, order))
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'executable regular ELF'):
                inspect_payload(self.stage)

    def test_native_helper_cannot_have_a_foreign_architecture(self):
        header = bytearray(64)
        header[:7] = b'\x7fELF\x02\x01\x01'
        machine = 183 if self.architecture != 'arm64' else 62
        struct.pack_into('<HHI', header, 16, 3, machine, 1)
        struct.pack_into('<IH', header, 48, 0, 64)
        (self.stage / 'usr/bin' / NATIVE_HELPER).write_bytes(header)
        with self.assertRaisesRegex(ValueError, 'native helper ELF architecture does not match'):
            inspect_payload(self.stage)

    def test_safety_menu_cannot_redirect_hide_or_enable_control(self):
        path = self.stage / 'usr/share/applications' / SAFETY_ENTRY
        saved = path.read_text(encoding='utf-8')
        changes = (('Exec', NATIVE_HELPER + ' --supervised'), ('Exec', NATIVE_HELPER + ' --stop'),
                   ('Exec', '/tmp/' + NATIVE_HELPER + ' --safety'),
                   ('Exec', 'sh -c "' + NATIVE_HELPER + ' --safety"'),
                   ('TryExec', '/tmp/' + NATIVE_HELPER), ('Terminal', 'true'),
                   ('Hidden', 'true'), ('NoDisplay', 'true'), ('DBusActivatable', 'true'),
                   ('OnlyShowIn', 'Nonexistent;'), ('NotShowIn', 'GXDE;'))
        for key, value in changes:
            with self.subTest(key=key, value=value):
                config = configparser.ConfigParser(interpolation=None, strict=True)
                config.optionxform = str
                config.read_string(saved)
                config['Desktop Entry'][key] = value
                with path.open('w', encoding='utf-8') as stream:
                    config.write(stream, space_around_delimiters=False)
                with self.assertRaisesRegex(ValueError, 'local safety desktop entry'):
                    inspect_payload(self.stage)

    def test_missing_formal_entry_and_icon_are_refused(self):
        entry = self.stage / 'usr/share/applications/gxde-aios-portal.desktop'
        saved = entry.read_bytes(); entry.unlink()
        with self.assertRaisesRegex(ValueError, 'gxde-aios-portal.desktop'):
            inspect_payload(self.stage)
        entry.write_bytes(saved)
        icon = self.stage / 'usr/share/icons/hicolor/scalable/apps/gxde-aios-todo.svg'
        icon.unlink()
        with self.assertRaisesRegex(ValueError, 'gxde-aios-todo.svg'):
            inspect_payload(self.stage)

    def test_launcher_cannot_redirect_to_another_engine_or_shell(self):
        entry = self.stage / 'usr/share/applications/gxde-aios-desktop.desktop'
        entry.write_text(entry.read_text().replace('Exec=' + APP + ' --chat', 'Exec=/tmp/other --chat'))
        with self.assertRaisesRegex(ValueError, 'formal desktop entry'):
            desktop_entry(entry, 'chat')

    def test_todo_desktop_action_is_accepted_and_hijacked_action_is_refused(self):
        entry = self.stage / 'usr/share/applications/gxde-aios-todo.desktop'
        base = entry.read_text(encoding='utf-8')
        entry.write_text(base + 'Actions=NewTodo;\n\n[Desktop Action NewTodo]\n'
                         'Name=New To-do\nExec=' + APP + ' --todo-add\n', encoding='utf-8')
        self.assertEqual(desktop_entry(entry, 'todo')['mode'], 'todo')
        entry.write_text(base + 'Actions=NewTodo;\n\n[Desktop Action NewTodo]\n'
                         'Name=Hijack\nExec=/tmp/other --todo-add\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'formal desktop action'):
            desktop_entry(entry, 'todo')
        entry.write_text(base + '\n[Desktop Action Undeclared]\n'
                         'Name=Extra\nExec=' + APP + ' --todo-add\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'unexpected desktop section'):
            desktop_entry(entry, 'todo')

    def test_valid_external_svg_does_not_escape_package_root(self):
        outside = self.root / 'outside.svg'
        outside.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        icon = self.stage / 'usr/share/icons/hicolor/scalable/apps/gxde-aios-todo.svg'
        icon.unlink(); icon.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'leaves its extraction root'):
            inspect_payload(self.stage)

    def test_extract_never_replaces_user_directory(self):
        destination = self.root / 'user data'; destination.mkdir()
        owner = destination / 'owner'; owner.write_bytes(b'keep these bytes')
        with self.assertRaisesRegex(ValueError, 'must be new'):
            verify_package(self.package(), destination)
        self.assertEqual(owner.read_bytes(), b'keep these bytes')

    def test_archive_escape_and_maintainer_scripts_are_refused(self):
        for name in ['/etc/escape', 'usr/../../escape']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_member(tarfile.TarInfo(name))
        link = tarfile.TarInfo('usr/bin/escape'); link.type = tarfile.SYMTYPE
        link.linkname = '../../../outside'
        with self.assertRaisesRegex(ValueError, 'escapes'):
            safe_member(link)
        with self.assertRaisesRegex(ValueError, 'maintainer script'):
            safe_member(tarfile.TarInfo('postinst'), control=True)

    def test_archive_link_chain_is_rejected_before_extraction(self):
        root = tarfile.TarInfo('usr'); root.type = tarfile.DIRTYPE
        first = tarfile.TarInfo('usr/a'); first.type = tarfile.SYMTYPE; first.linkname = '..'
        second = tarfile.TarInfo('usr/a/b'); second.type = tarfile.SYMTYPE; second.linkname = '..'
        escaped = tarfile.TarInfo('usr/a/b/escaped')
        for member in (root, first, second, escaped):
            safe_member(member)
        with self.assertRaisesRegex(ValueError, 'traverses a link'):
            audit_archive(self.archive_package([root, first, second, escaped]))

    def test_duplicate_archive_paths_cannot_replace_prior_members(self):
        member = tarfile.TarInfo('usr/duplicate')
        with self.assertRaisesRegex(ValueError, 'duplicate archive member'):
            audit_archive(self.archive_package([member, member]))

    def test_identity_fields_cannot_inject_control_headers(self):
        with self.assertRaisesRegex(ValueError, 'single line'):
            validate_identity('0.1\nDepends: something', DEFAULT_MAINTAINER)
        with self.assertRaisesRegex(ValueError, 'authorized Name'):
            validate_identity('0.1+local1', 'GXDE Official')


if __name__ == '__main__':
    unittest.main()
