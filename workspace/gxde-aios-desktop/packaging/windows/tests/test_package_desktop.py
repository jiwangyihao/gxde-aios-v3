"""Synthetic fixtures for the complete Windows x64 desktop packager."""

from __future__ import annotations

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
from test_pe import _image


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

    def _build_host(self, *, slim=False) -> Path:
        host = self.root / "host"
        node_bytes = bytes(_image(dll=False, machine=0x8664))
        license_bytes = b"Synthetic official Node license fixture\n"
        _write(host, "node_modules/node/bin/node.exe", node_bytes)
        _write(host, "node_modules/node/LICENSE", license_bytes)
        for name in package_desktop.HOST_SCRIPTS:
            original = PLUGINS / 'scripts' / name
            data = original.read_bytes() if original.exists() else f'// synthetic Host fixture: {name}\n'.encode()
            _write(self.source, 'scripts/' + name, data)
            _write(host, 'scripts/' + name, data)
        deps = json.loads((PLUGINS / "package.json").read_text(encoding="utf-8"))["dependencies"]
        versions = {}
        for name, spec in deps.items():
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
        browser_pins = {} if slim else self._add_capabilities(host, manifest)
        for root in (host, self.source):
            _write(root, 'scripts/browser-pins.json', json.dumps(browser_pins))
        _write(host, 'gxde-host-runtime.json', json.dumps(manifest))
        pin = {
            "executableSha256": hashlib.sha256(node_bytes).hexdigest(),
            "licenseSha256": hashlib.sha256(license_bytes).hexdigest(),
        }
        _write(self.source, 'scripts/windows-node-release.json', json.dumps(pin))
        return host

    def _add_capabilities(self, host, manifest):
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
                '@trycua/cua-driver-win32-x64-msvc': ['cua_driver_sdk.dll', 'cua_driver_node_runtime.node'],
                '@trycua/cua-driver': ['dist/index.js', 'dist/native/node-runtime.js'],
                '@ubjs/node-win32-x64-msvc': ['uniffi-runtime-napi.win32-x64-msvc.node'],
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

        browser_versions = {name: versions.get(name, '1.2.3') for name in caps.BROWSER_ENTRIES}
        for name, entries in caps.BROWSER_ENTRIES.items():
            package(name, browser_versions[name], entries)
        descriptor = {'name': 'chromium', 'browserVersion': '123.0', 'revision': '999'}
        _write(modules, 'playwright-core/browsers.json', json.dumps({'browsers': [descriptor]}))
        versions['chromium'] = descriptor['browserVersion']
        chrome = 'browsers/chromium-999/chrome-win64/'
        tree = {}
        for name, data in [('chrome.exe', bytes(_image())), ('chrome.dll', bytes(_image(dll=True))), ('First Run', b'')]:
            _write(host, chrome + name, data)
            tree['chrome-win64/' + name] = hashlib.sha256(data).hexdigest()
        exe, digest = tree['chrome-win64/chrome.exe'], caps._tree_digest(tree)
        manifest.update(browserExecutable=chrome + 'chrome.exe', browserRevision='999', browserSha256=exe, browserTreeSha256=digest)
        return {'chromiumVersion': '123.0', 'browserRevision': '999', 'browserVersions': browser_versions,
                'targets': {'win32-x64': {'target': 'win64', 'executableSha256': exe, 'treeSha256': digest}}}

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
        package_desktop._write_archive(archive, desktop, host, self._build_notices(), slim=False)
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
                       'node_modules/@playwright/mcp/cli.js', 'browsers/chromium-999/chrome-win64/chrome.dll'):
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
                               ('browserTreeSha256', '0' * 64), ('computerUse', None)]:
            with self.subTest(field=field):
                _write(host, 'gxde-host-runtime.json', json.dumps({**original, field: changed}))
                with self.assertRaises(ValueError):
                    list(package_desktop.host_files(host))

    def test_slim_must_be_explicit_and_cannot_hide_a_partial_payload(self):
        host = self._build_host(slim=True)
        self.assertIn('scripts/start-host.mjs', list(package_desktop.host_files(host, slim=True)))
        with self.assertRaisesRegex(ValueError, 'complete Windows release'):
            list(package_desktop.host_files(host))
        _write(host, 'node_modules/gxde-dsh-windows-consent/index.mjs', 'export {};')
        with self.assertRaisesRegex(ValueError, 'unexpected computer-use'):
            list(package_desktop.host_files(host, slim=True))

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

            _write(release, "chat.cmd", b"@echo spoofed\r\n")
            with self.assertRaisesRegex(ValueError, "invalid chat entry"):
                package_desktop.verify_release(release)


if __name__ == "__main__":
    unittest.main()
