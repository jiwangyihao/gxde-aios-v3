"""Synthetic fixtures for the complete Windows x64 desktop packager."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

WINDOWS = Path(__file__).resolve().parents[1]
PLUGINS = WINDOWS.parents[2] / "gxde-aios-plugins"
if str(WINDOWS) not in sys.path:
    sys.path.insert(0, str(WINDOWS))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import package_desktop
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

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _build_host(self) -> tuple[Path, dict]:
        host = self.root / "host"
        node_bytes = bytes(_image(dll=False, machine=0x8664))
        license_bytes = b"Synthetic official Node license fixture\n"
        _write(host, "node_modules/node/bin/node.exe", node_bytes)
        _write(host, "node_modules/node/LICENSE", license_bytes)
        for name in ("start-host.mjs", "start-portal.mjs", "local-profile.mjs",
                     "runtime-manifest.mjs", "windows-runtime.mjs"):
            _write(host, "scripts/" + name, (PLUGINS / "scripts" / name).read_bytes())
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
        _write(host, "node_modules/node-pty/prebuilds/win32-x64/conpty.node",
               bytes(_image(dll=True, machine=0x8664)))
        _write(host, "gxde-host-runtime.json", json.dumps({
            "schemaVersion": 1,
            "platform": "win32",
            "arch": "x64",
            "node": "node_modules/node/bin/node.exe",
            "entry": "scripts/start-host.mjs",
            "versions": versions,
        }))
        pin = {
            "executableSha256": hashlib.sha256(node_bytes).hexdigest(),
            "licenseSha256": hashlib.sha256(license_bytes).hexdigest(),
        }
        return host, pin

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
        host, pin = self._build_host()
        real_read_json = package_desktop.read_json

        def fake_read_json(path: Path):
            if path.name == "windows-node-release.json":
                return pin
            return real_read_json(path)

        with patch.object(package_desktop, "read_json", side_effect=fake_read_json):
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

            # Tampered Host script must be rejected.
            _write(host, "scripts/start-host.mjs", b"// modified\n")
            with self.assertRaisesRegex(ValueError, "Host script does not match this source"):
                list(package_desktop.host_files(host, installed=True))
            _write(host, "scripts/start-host.mjs", (PLUGINS / "scripts/start-host.mjs").read_bytes())

            # Missing DSH computer-use notice must be rejected.
            (host / "node_modules/@deepseek-ai/dsh-computer-use/LICENSE").unlink()
            with self.assertRaisesRegex(ValueError, "DSH notices"):
                list(package_desktop.host_files(host, installed=True))

    def test_notices_and_verify_release_enforce_layout_and_launchers(self) -> None:
        host, pin = self._build_host()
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

        real_read_json = package_desktop.read_json
        fake_verify = {"status": "passed", "platform": "Windows x64", "provenance": {"files": [{"path": "a"}]}}
        with patch.object(package_desktop, "verify", return_value=fake_verify), \
             patch.object(package_desktop, "read_json", side_effect=lambda p: pin if p.name == "windows-node-release.json" else real_read_json(p)):
            summary = package_desktop.verify_release(release)
            self.assertEqual(summary["status"], "passed")
            self.assertEqual(summary["desktopFiles"], 1)
            self.assertFalse(summary["appLaunched"])

            _write(release, "chat.cmd", b"@echo spoofed\r\n")
            with self.assertRaisesRegex(ValueError, "invalid chat entry"):
                package_desktop.verify_release(release)


if __name__ == "__main__":
    unittest.main()
