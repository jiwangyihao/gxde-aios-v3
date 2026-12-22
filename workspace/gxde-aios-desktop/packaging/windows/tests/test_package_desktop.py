"""Synthetic fixtures for the managed Windows x64 desktop editions."""

from __future__ import annotations

from contextlib import redirect_stderr
from itertools import combinations
import io
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

WINDOWS = Path(__file__).resolve().parents[1]
PLUGINS = WINDOWS.parents[2] / "gxde-aios-plugins"
if str(WINDOWS) not in sys.path:
    sys.path.insert(0, str(WINDOWS))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import package_desktop
import managed_capabilities as caps
import verify
from test_pe import _image


BROWSER_SCRIPTS = ('browser-cache.mjs', 'browser-runtime.mjs', 'browser-pins.json')


def _write(root: Path, relative: str, content: bytes | str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_bytes(content)
    return path


class PackageDesktopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="gxde-win-desktop-test-")
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        _write(self.source, 'package.json', (PLUGINS / 'package.json').read_bytes())
        for replacement in (patch.object(package_desktop, 'PLUGINS', self.source),
                            patch.object(caps, 'CUA', {k: dict(v) for k, v in caps.CUA.items()})):
            replacement.start()
            self.addCleanup(replacement.stop)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _build_host(self, *, computer=True, browser=True) -> Path:
        host = self.root / f'host-{computer}-{browser}'
        node_bytes = bytes(_image(dll=False, machine=0x8664))
        license_bytes = b"Synthetic official Node license fixture\n"
        _write(host, "node_modules/node/bin/node.exe", node_bytes)
        _write(host, "node_modules/node/LICENSE", license_bytes)
        for name in package_desktop.HOST_SCRIPTS:
            if computer and not browser and name in BROWSER_SCRIPTS:
                continue
            data = (PLUGINS / 'scripts' / name).read_bytes()
            _write(self.source, 'scripts/' + name, data)
            _write(host, 'scripts/' + name, data)
        deps = json.loads((PLUGINS / "package.json").read_text(encoding="utf-8"))["dependencies"]
        versions = {}
        for name, spec in deps.items():
            if computer and not browser and name in caps.BROWSER_PACKAGES:
                continue
            version = spec if spec[0].isdigit() else "0.1.0"
            versions[name] = version
            _write(host, f"node_modules/{name}/package.json",
                   json.dumps({"name": name, "version": version}))
        _write(host, "node_modules/@deepseek-ai/dsh/LICENSE", "MIT\n")
        _write(host, "node_modules/@deepseek-ai/dsh-computer-use/LICENSE", "MIT\n")
        tui_version = versions["@deepseek-harness-tui/dsh-tui"]
        _write(host, f"notices/dsh-tui-{tui_version}.THIRD_PARTY_LICENSES", "Third-party notices\n")
        for binary in package_desktop.STARTUP_BINARIES:
            _write(host, 'node_modules/' + binary, bytes(_image(dll=not binary.endswith('.exe'))))
        manifest = {
            "schemaVersion": 1,
            "platform": "win32",
            "arch": "x64",
            "node": "node_modules/node/bin/node.exe",
            "entry": "scripts/start-host.mjs",
            "versions": versions,
            'browserExecutable': None,
        }
        if computer:
            self._add_computer_use(host, manifest)
        if browser or not computer:
            browser_pins = self._browser_packages(host, manifest, include_cache=browser)
            for root in (host, self.source):
                _write(root, 'scripts/browser-pins.json', json.dumps(browser_pins))
        _write(host, 'gxde-host-runtime.json', json.dumps(manifest))
        pin = {
            "executableSha256": hashlib.sha256(node_bytes).hexdigest(),
            "licenseSha256": hashlib.sha256(license_bytes).hexdigest(),
        }
        _write(self.source, 'scripts/windows-node-release.json', json.dumps(pin))
        return host

    def test_control_only_gate_rejects_a_validator_from_the_candidate(self):
        host = self._build_host(computer=True, browser=False)
        build_node = _write(self.root, 'build/node.exe', (host / 'node_modules/node/bin/node.exe').read_bytes())
        pin = 'scripts/windows-node-release.json'
        _write(host, pin, (self.source / pin).read_bytes())
        with patch.object(package_desktop, 'PLUGINS', host), self.assertRaisesRegex(ValueError, 'validator outside'):
            package_desktop._require_control_only(host, build_node)

    def test_control_only_cannot_write_an_archive_without_external_admission(self):
        host = self._build_host(computer=True, browser=False)
        desktop = self.root / 'bin'
        _write(desktop, 'gxde-aios-desktop.exe', bytes(_image()))
        archive = self.root / 'control.zip'
        notices = self._build_notices()
        candidates = [(None, 'requires the official Windows x64 build Node'),
                      (host / 'node_modules/node/bin/node.exe', 'outside the candidate Host'),
                      (_write(self.root, 'build/node.exe', 'wrong Node'), 'pinned Windows x64 build Node')]
        for node, reason in candidates:
            with self.subTest(node=node), self.assertRaisesRegex(ValueError, reason):
                package_desktop._write_archive(archive, desktop, host, notices,
                                               edition='computer-use-only', build_node=node)
            self.assertFalse(archive.exists())

    def _add_computer_use(self, host, manifest):
        versions = manifest['versions']
        modules = host / 'node_modules'
        guard = package_desktop.read_json(caps.CONSENT / 'package.json')
        versions[caps.GUARD] = guard['version']
        for name in ('package.json', *guard['files']):
            _write(modules / caps.GUARD, name, (caps.CONSENT / name).read_bytes())

        def package(name, version, entries):
            versions[name] = version
            _write(modules / name, 'package.json', json.dumps({'name': name, 'version': version}))
            for entry in entries:
                binary = entry.endswith(('.dll', '.node'))
                _write(modules / name, entry, bytes(_image(dll=True)) if binary else 'export {};\n')

        for name, version in guard['peerDependencies'].items():
            package(name, version, ['lib/index.js'])
        _write(modules, '@deepseek-ai/dsh-computer-use/lib/types/brand.js', 'export {};\n')
        for name, pin in caps.CUA.items():
            entries = {
                '@trycua/cua-driver-win32-x64-msvc': ['cua_driver_sdk.dll', 'cua_driver_node_runtime.node', 'node-runtime-NOTICE.md'],
                '@trycua/cua-driver': ['dist/index.js', 'dist/native/node-runtime.js'],
                '@ubjs/node-win32-x64-msvc': ['uniffi-runtime-napi.win32-x64-msvc.node'],
                '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native': ['lib/index.js', 'LICENSE'],
            }.get(name, ['lib/index.js'])
            package(name, pin['version'], entries)
        bound = {}
        for name in (*caps.CUA, caps.GUARD):
            members = {}
            for path in (modules / name).rglob('*'):
                if path.is_file():
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                    members[path.relative_to(modules / name).as_posix()] = digest
                    bound[path.relative_to(host).as_posix()] = digest
            if name in caps.CUA:
                caps.CUA[name]['runtimeSha256'] = caps._tree_digest(members)
        manifest['computerUse'] = {'schemaVersion': 2, 'package': caps.GUARD, 'provider': 'cua-driver-native', 'files': bound}

    def _browser_packages(self, host, manifest, *, include_cache):
        modules = host / 'node_modules'
        versions = manifest['versions']
        browser_versions = {name: versions.get(name, '1.2.3') for name in caps.BROWSER_ENTRIES}
        for name, entries in caps.BROWSER_ENTRIES.items():
            versions[name] = browser_versions[name]
            _write(modules / name, 'package.json', json.dumps({'name': name, 'version': versions[name]}))
            for entry in (*entries, 'LICENSE'):
                _write(modules / name, entry, 'fixture\n')
            if name in ('playwright', 'playwright-core'):
                _write(modules / name, 'NOTICE', 'notice\n')
        descriptor = {'name': 'chromium', 'browserVersion': '123.0', 'revision': '999'}
        _write(modules, 'playwright-core/browsers.json', json.dumps({'browsers': [descriptor]}))
        pins = {'chromiumVersion': '123.0', 'browserRevision': '999', 'browserVersions': browser_versions}
        chrome = 'browsers/chromium-999/chrome-win/'
        tree = {}
        for name, data in [('chrome.exe', bytes(_image())), ('chrome.dll', bytes(_image(dll=True))), ('First Run', b'')]:
            if include_cache:
                _write(host, chrome + name, data)
            tree['chrome-win/' + name] = hashlib.sha256(data).hexdigest()
        exe, digest = tree['chrome-win/chrome.exe'], caps._tree_digest(tree)
        url = 'https://example.invalid/Win_x64/123/chrome-win.zip'
        if include_cache:
            versions['chromium'] = '123.0.0.0'
            manifest.update(browserExecutable=chrome + 'chrome.exe', browserRevision='999', browserSha256=exe,
                            browserTreeSha256=digest, browserSource=url)
        pins['chromiumTargets'] = {'win32-x64': {'executable': 'chrome-win/chrome.exe', 'chromiumVersion': '123.0.0.0',
                                                'url': url, 'executableSha256': exe, 'treeSha256': digest}}
        return pins

    def _build_notices(self) -> Path:
        root = self.root / "notices"
        for name in package_desktop.NOTICES:
            _write(root, name, f"Notice fixture {name}\n")
        _write(root, "qt/qtwebsockets/LGPL-3.0-only.txt", "LGPL\n")
        _write(root, "msys2/qrencode/COPYING", "LGPL\n")
        _write(root, "msys2/icu/LICENSE", "ICU\n")
        return root

    def test_selected_filters_foreign_and_debug_pty_artifacts(self) -> None:
        self.assertTrue(package_desktop.selected("node_modules/node-pty/prebuilds/win32-x64/conpty.node"))
        self.assertTrue(package_desktop.selected("node_modules/node-pty/prebuilds/win32-x64/conpty/conpty.dll"))
        self.assertTrue(package_desktop.selected("node_modules/node-pty/prebuilds/win32-x64/conpty/OpenConsole.exe"))
        self.assertFalse(package_desktop.selected("node_modules/node-pty/prebuilds/win32-x64/conpty.pdb"))
        self.assertFalse(package_desktop.selected("node_modules/node-pty/prebuilds/win32-arm64/conpty.node"))
        self.assertFalse(package_desktop.selected("node_modules/node-pty/prebuilds/linux-x64/pty.node"))
        self.assertFalse(package_desktop.selected("node_modules/node-pty/prebuilds/darwin-arm64/spawn-helper"))
        self.assertFalse(package_desktop.selected("node_modules/node-pty/third_party/conpty/1.0/win10-x64/conpty.dll"))

    def test_launchers_target_relocatable_bin_entries(self) -> None:
        for intent in ("chat", "portal", "todo"):
            self.assertEqual(
                package_desktop.launcher(intent),
                f'@start "" "%~dp0bin\\gxde-aios-desktop.exe" --{intent}\r\n'.encode("ascii"),
            )

    def test_host_files_validates_digests_scripts_arch_and_pty_pruning(self) -> None:
        host = self._build_host()
        with self.subTest('Host inventory and tampering'):
            staged = list(package_desktop.host_files(host, installed=True))
            self.assertIn("node_modules/node/bin/node.exe", staged)
            self.assertIn("node_modules/node-pty/prebuilds/win32-x64/conpty.node", staged)

            # Uninstalled staging skips foreign PTY prebuilds; installed verification rejects them.
            _write(host, "node_modules/node-pty/prebuilds/linux-x64/pty.node", b"not-pe")
            self.assertNotIn("node_modules/node-pty/prebuilds/linux-x64/pty.node",
                             list(package_desktop.host_files(host, installed=False)))
            with self.assertRaisesRegex(ValueError, "unexpected non-release PTY file"):
                list(package_desktop.host_files(host, installed=True))
            (host / "node_modules/node-pty/prebuilds/linux-x64/pty.node").unlink()

            # Foreign architecture binary in host must be rejected.
            _write(host, "node_modules/example/addon.node", bytes(_image(dll=True, machine=0xAA64)))
            with self.assertRaisesRegex(ValueError, "expected x64"):
                list(package_desktop.host_files(host, installed=True))
            (host / "node_modules/example/addon.node").unlink()

            for script in ('scripts/start-host.mjs', 'scripts/local-profile.mjs'):
                _write(host, script, b'// stale Host script\n')
                with self.assertRaisesRegex(ValueError, 'Host script does not match this source'):
                    list(package_desktop.host_files(host, installed=True))
                _write(host, script, (PLUGINS / script).read_bytes())

            # Missing DSH computer-use notice must be rejected.
            (host / "node_modules/@deepseek-ai/dsh-computer-use/LICENSE").unlink()
            with self.assertRaisesRegex(ValueError, "DSH notices"):
                list(package_desktop.host_files(host, installed=True))

    def test_complete_zip_roundtrip_and_deleted_members(self):
        host = self._build_host()
        desktop = self.root / 'bin'
        _write(desktop, 'gxde-aios-desktop.exe', bytes(_image()))
        archive = self.root / 'desktop.zip'
        package_desktop._write_archive(archive, desktop, host, self._build_notices(), edition='complete')
        moved = self.root / 'Relocated Desktop'
        with ZipFile(archive) as z:
            z.extractall(moved)
        installed = moved / 'host'
        self.assertEqual(set(package_desktop.host_files(installed, installed=True)),
                         {p.relative_to(host).as_posix() for p in host.rglob('*') if p.is_file()})
        for member in ('node_modules/gxde-dsh-windows-consent/local-safety.ps1',
                       'node_modules/@deepseek-ai/dsh-experimental-computer-use-cua-driver-native/lib/index.js',
                       'node_modules/@trycua/cua-driver/dist/native/node-runtime.js',
                       'node_modules/@trycua/cua-driver-win32-x64-msvc/cua_driver_sdk.dll',
                       'node_modules/@trycua/cua-driver-win32-x64-msvc/cua_driver_node_runtime.node',
                       'node_modules/@ubjs/node-win32-x64-msvc/uniffi-runtime-napi.win32-x64-msvc.node',
                       'node_modules/@playwright/mcp/cli.js', 'browsers/chromium-999/chrome-win/chrome.dll'):
            with self.subTest(member=member):
                path = installed / member
                data = path.read_bytes()
                path.unlink()
                with self.assertRaises(ValueError):
                    list(package_desktop.host_files(installed, installed=True))
                path.write_bytes(data)

    def test_rewritten_capability_manifest_cannot_bless_substitutions(self):
        host = self._build_host()
        original = package_desktop.read_json(host / 'gxde-host-runtime.json')
        for member in ('node_modules/gxde-dsh-windows-consent/index.mjs',
                       'node_modules/gxde-dsh-windows-consent/local.mjs',
                       'node_modules/gxde-dsh-windows-consent/local-safety.ps1',
                       'node_modules/gxde-dsh-windows-consent/gate.mjs',
                       'node_modules/@trycua/cua-driver-win32-x64-msvc/cua_driver_sdk.dll'):
            with self.subTest(member=member):
                path = host / member
                data = path.read_bytes()
                path.write_bytes(data + b'changed')
                manifest = json.loads(json.dumps(original))
                manifest['computerUse']['files'][member] = hashlib.sha256(path.read_bytes()).hexdigest()
                _write(host, 'gxde-host-runtime.json', json.dumps(manifest))
                with self.assertRaisesRegex(ValueError, 'consent file|official Windows runtime'):
                    list(package_desktop.host_files(host))
                path.write_bytes(data)
        for field, changed in [('browserExecutable', '../outside/chrome.exe'), ('browserRevision', '998'),
                               ('browserSource', 'https://example.invalid/other.zip'), ('browserSource', None),
                               ('browserTreeSha256', '0' * 64), ('computerUse', None)]:
            with self.subTest(field=field):
                _write(host, 'gxde-host-runtime.json', json.dumps({**original, field: changed}))
                with self.assertRaises(ValueError):
                    list(package_desktop.host_files(host))

    def test_slim_must_be_explicit_and_cannot_hide_a_partial_payload(self):
        host = self._build_host(computer=False, browser=False)
        self.assertIn('scripts/start-host.mjs', list(package_desktop.host_files(host, edition='slim')))
        with self.assertRaises(ValueError):
            list(package_desktop.host_files(host))
        _write(host, 'node_modules/gxde-dsh-windows-consent/index.mjs', 'export {};')
        with self.assertRaisesRegex(ValueError, 'unexpected computer-use'):
            list(package_desktop.host_files(host, edition='slim'))

    def test_each_zip_accepts_only_its_own_declared_and_installed_capabilities(self):
        editions = {'complete': (True, True), 'slim': (False, False),
                    'computer-use-only': (True, False), 'browser-use-only': (False, True)}
        desktop = self.root / 'bin'
        _write(desktop, 'gxde-aios-desktop.exe', bytes(_image()))
        notices = self._build_notices()
        for edition, (computer, browser) in editions.items():
            with self.subTest(edition=edition):
                host = self._build_host(computer=computer, browser=browser)
                archive = self.root / (edition + '.zip')
                if edition == 'computer-use-only':
                    # Exercise ZIP layout with synthetic PEs, not a substitute native release gate.
                    files = sorted(package_desktop.host_files(host, edition=edition))
                    package_desktop._write_zip(archive, desktop, host, notices, files)
                else:
                    package_desktop._write_archive(archive, desktop, host, notices, edition=edition)
                moved = self.root / ('Moved ' + edition)
                with ZipFile(archive) as z:
                    z.extractall(moved)
                installed = moved / 'host'
                members = set(package_desktop.host_files(installed, installed=True, edition=edition))
                self.assertEqual('node_modules/gxde-dsh-windows-consent/local-safety.ps1' in members, computer)
                self.assertEqual('browsers/chromium-999/chrome-win/chrome.exe' in members, browser)
                self.assertEqual('node_modules/playwright-core/index.js' in members, edition != 'computer-use-only')
                for script in BROWSER_SCRIPTS:
                    self.assertEqual('scripts/' + script in members, edition != 'computer-use-only')
                for wrong in editions.keys() - {edition}:
                    with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                        list(package_desktop.host_files(installed, installed=True, edition=wrong))

    def test_browser_scripts_are_forbidden_only_for_control_and_pinned_elsewhere(self):
        for edition, (computer, browser) in caps.EDITIONS.items():
            host = self._build_host(computer=computer, browser=browser)
            for script in BROWSER_SCRIPTS:
                path = host / 'scripts' / script
                with self.subTest(edition=edition, script=script):
                    if edition == 'computer-use-only':
                        for name in (script, script.upper()):
                            extra = _write(host, 'scripts/' + name, (PLUGINS / 'scripts' / script).read_bytes())
                            with self.assertRaisesRegex(ValueError, 'unexpected Browser Use script or pin'):
                                list(package_desktop.host_files(host, edition=edition))
                            extra.unlink()
                    else:
                        original = path.read_bytes()
                        path.unlink()
                        with self.assertRaisesRegex(ValueError, 'missing dependency'):
                            list(package_desktop.host_files(host, edition=edition))
                        path.write_bytes(original + b' ')
                        with self.assertRaisesRegex(ValueError, 'Host script does not match'):
                            list(package_desktop.host_files(host, installed=True, edition=edition))
                        path.write_bytes(original)

    def test_single_editions_reject_missing_members_and_undeclared_copies(self):
        cases = {
            'computer-use-only': (
                ['scripts/runtime-manifest.mjs', 'scripts/computer-use-runtime.mjs', 'scripts/start-host.mjs',
                 'node_modules/gxde-dsh-windows-consent/local-safety.ps1',
                 'node_modules/@trycua/cua-driver-win32-x64-msvc/cua_driver_sdk.dll',
                 'node_modules/@trycua/cua-driver-win32-x64-msvc/node-runtime-NOTICE.md',
                 'node_modules/@deepseek-ai/dsh-experimental-computer-use-cua-driver-native/LICENSE',
                 'node_modules/@deepseek-ai/dsh-computer-use/lib/types/brand.js'],
                ['Browsers/chromium-999/First Run', 'cache/CHROME.EXE', 'node_modules/playwright/index.js',
                 'node_modules/other/node_modules/@playwright/mcp/index.js', 'node_modules/.bin/playwright-core.cmd',
                 'node_modules/.bin/Playwright-MCP.bunx', 'node_modules/other/node_modules/.bin/playwright.ps1',
                 'node_modules/@deepseek-ai/dsh-experimental-browser-use-runtime/lib/index.js']),
            'browser-use-only': (
                ['browsers/chromium-999/chrome-win/chrome.dll', 'node_modules/playwright-core/NOTICE',
                 'node_modules/@playwright/mcp/cli.js', 'node_modules/playwright-core/browsers.json'],
                ['node_modules/gxde-dsh-windows-consent/index.mjs', 'private/CUA_DRIVER_SDK.DLL',
                 'node_modules/other/node_modules/@trycua/cua-driver/package.json',
                 'node_modules/@ubjs/node-win32-x64-msvc/index.js']),
        }
        for edition, (missing, extra) in cases.items():
            host = self._build_host(computer=edition == 'computer-use-only', browser=edition == 'browser-use-only')
            for member in missing:
                with self.subTest(edition=edition, missing=member):
                    path = host / member
                    content = path.read_bytes()
                    path.unlink()
                    with self.assertRaises(ValueError):
                        list(package_desktop.host_files(host, edition=edition))
                    path.write_bytes(content)
            for member in [*extra, 'bin/gxde-computer-use', 'node_modules/@deepseek-ai/dsh-cua/package.json',
                           'node_modules/@trycua/cua-driver-win32-arm64-msvc/package.json']:
                with self.subTest(edition=edition, extra=member):
                    path = _write(host, member, 'not part of the release')
                    with self.assertRaises(ValueError):
                        list(package_desktop.host_files(host, installed=True, edition=edition))
                    path.unlink()
                    for parent in path.parents:
                        if parent == host or any(parent.iterdir()):
                            break
                        parent.rmdir()

    def test_manifest_only_claims_and_foreign_bindings_are_rejected(self):
        for computer in (True, False):
            host = self._build_host(computer=computer, browser=not computer)
            original = package_desktop.read_json(host / 'gxde-host-runtime.json')
            versions = original['versions']
            if computer:
                edition = 'computer-use-only'
                binding = original['computerUse']
                changes = [{'browserExecutable': 'chrome.exe'}, {'browserRevision': '999'},
                           {'browserTreeSha256': None}, {'browserSha256': '0' * 64},
                           {'versions': {**versions, 'chromium': '123.0'}},
                           {'versions': {**versions, 'playwright': '1.2.3'}},
                           {'computerUse': {**binding, 'helper': '/usr/bin/gxde-computer-use'}},
                           {'computerUse': {**binding, 'files': {}}}, {'computerUse': None}]
            else:
                edition = 'browser-use-only'
                changes = [{'computerUse': None}, {'computerUse': {'package': caps.GUARD}},
                           {'versions': {**versions, caps.GUARD: '1.0.0'}},
                           {'versions': {**versions, '@trycua/cua-driver': '0.28.0'}},
                           {'browserExecutable': None}, {'browserRevision': 'bad'}, {'browserSha256': '0' * 64}]
            for change in changes:
                with self.subTest(edition=edition, field=next(iter(change))):
                    _write(host, 'gxde-host-runtime.json', json.dumps({**original, **change}))
                    with self.assertRaises(ValueError):
                        list(package_desktop.host_files(host, edition=edition))

    def test_both_commands_reject_conflicting_editions_and_non_x64_releases(self):
        build = ['--build', 'b', '--qt', 'q', '--gxtk7-prefix', 'g', '--notices', 'n', '--out', 'a.zip']
        for module, args in [(package_desktop, build), (verify, ['--arch', 'x64', 'moved'])]:
            for a, b in combinations(caps.EDITIONS, 2):
                with self.subTest(command=module.__name__, flags=(a, b)), redirect_stderr(io.StringIO()) as stderr:
                    with patch.object(sys, 'argv', [module.__name__, *args, '--' + a, '--' + b]), self.assertRaises(SystemExit) as err:
                        module.main()
                    self.assertEqual(err.exception.code, 2)
                    self.assertIn('not allowed with argument', stderr.getvalue())
        for edition in caps.EDITIONS:
            with patch.object(sys, 'argv', ['verify', '--arch', 'arm64', '--' + edition, 'moved']), redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as err:
                    verify.main()
                self.assertEqual(err.exception.code, 2)
                self.assertIn('requires x64', stderr.getvalue())

    def test_zip_merges_gxtk7_notices_by_windows_path(self):
        desktop = self.root / 'bin'
        desktop.mkdir()
        bundled = WINDOWS.parents[1] / 'cmake/gxtk7/licenses'
        expected = {path.name: path.read_bytes() for path in bundled.glob('*.txt')}
        for index, directory in enumerate(('gxtk7', 'GXTK7')):
            with self.subTest(directory=directory):
                notices = self._build_notices().rename(self.root / f'notices-{index}')
                for name, data in expected.items():
                    spelling = name if directory == 'gxtk7' else name.swapcase()
                    _write(notices, f'{directory}/{spelling}', data)
                _write(notices, f'{directory}/extra.txt', b'external')
                archive = self.root / f'desktop-{index}.zip'
                package_desktop._write_zip(archive, desktop, self.root, notices, [])
                with ZipFile(archive) as z:
                    names = [name for name in z.namelist() if name.casefold().startswith('licenses/gxtk7/')]
                    self.assertCountEqual(names, ['licenses/gxtk7/' + name for name in (*expected, 'extra.txt')])
                    for name, data in expected.items():
                        self.assertEqual(z.read('licenses/gxtk7/' + name), data)
                    self.assertEqual(z.read('licenses/gxtk7/extra.txt'), b'external')
                archive.unlink()
                duplicate = notices / directory / ('Apache-2.0.txt' if index == 0 else 'aPACHE-2.0.TXT')
                duplicate.write_bytes(b'x' * duplicate.stat().st_size)
                with self.assertRaisesRegex(ValueError, 'conflicting license content for licenses/gxtk7/'):
                    package_desktop._write_zip(archive, desktop, self.root, notices, [])
                self.assertFalse(archive.exists())

    def test_notices_and_verify_release_enforce_layout_and_launchers(self) -> None:
        host = self._build_host()
        notices = self._build_notices()
        self.assertGreaterEqual(len(package_desktop.notices(notices)), len(package_desktop.NOTICES) + 3)
        (notices / "msys2/icu/LICENSE").unlink()
        with self.assertRaisesRegex(ValueError, "missing notices: msys2/icu"):
            package_desktop.notices(notices)
        _write(notices, "msys2/icu/LICENSE", "ICU\n")

        release = self.root / "release"
        release.mkdir()
        (release / "bin").mkdir()
        host.rename(release / "host")
        notices.rename(release / "licenses")
        for intent in package_desktop.INTENTS:
            _write(release, intent + ".cmd", package_desktop.launcher(intent))

        fake_verify = {"status": "passed", "platform": "Windows x64", "provenance": {"files": [{"path": "a"}]}}
        with patch.object(package_desktop, 'verify', return_value=fake_verify):
            summary = package_desktop.verify_release(release)
            self.assertEqual(summary["status"], "passed")
            self.assertEqual(summary["desktopFiles"], 1)
            self.assertFalse(summary["appLaunched"])
            _write(release, 'browser/chrome.exe', bytes(_image()))
            with self.assertRaisesRegex(ValueError, 'unexpected Windows release member'):
                package_desktop.verify_release(release)
            (release / 'browser/chrome.exe').unlink()
            (release / 'browser').rmdir()

            _write(release, "chat.cmd", b"@echo spoofed\r\n")
            with self.assertRaisesRegex(ValueError, "invalid chat entry"):
                package_desktop.verify_release(release)


if __name__ == "__main__":
    unittest.main()
