#!/usr/bin/env python3
"""Exercise the Darwin capability matrix with local Mach-O specimens, never upstream binaries."""
from contextlib import redirect_stderr
import io
import itertools
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_deploy_inputs import TemporaryInputs, write_arm64_executable, write_input
import deploy
import managed_apps as managed
from gxtk7_layout import fingerprint, sha
from verify import HOST_ROOT, PLUGINS, REQUIRED_HOST_PACKAGES, audit_host


PROFILES = {'slim': set(), 'complete': {'computerUse', 'chromium'},
            'computer-use-only': {'computerUse'}, 'browser-use-only': {'chromium'}}


class HostProfiles(TemporaryInputs):
    def setUp(self):
        super().setUp()
        # Signature checks create a hard link beside the relocated .app on its staging volume.
        self.root = self.root.resolve() / 'GXDE AIOS moved.app' / 'Contents'
        self.host = self.root / HOST_ROOT
        self.manifest = self.host / 'gxde-host-runtime.json'
        self.versions = {name: '1.0.0' for name in REQUIRED_HOST_PACKAGES}
        self.metadata = {'schemaVersion': 1, 'platform': 'darwin', 'arch': 'arm64', 'versions': self.versions,
                         'entry': 'scripts/start-host.mjs', 'node': 'bin/node', 'browserExecutable': None}
        self.executable('bin/node')
        for script in ('start-host', 'local-profile', 'runtime-manifest', 'computer-use-runtime',
                       'native-runtime', 'windows-runtime'):
            name = f'scripts/{script}.mjs'
            path = self.host / name
            path.parent.mkdir(exist_ok=True)
            shutil.copyfile(PLUGINS / name, path)

    def pin(self, name, value):
        # Replace only the upstream trust anchors with digests of these synthetic inputs.
        change = patch.object(managed, name, value)
        change.start()
        self.addCleanup(change.stop)

    def executable(self, name):
        path = write_input(self.host, name, '')
        write_arm64_executable(path)
        path.chmod(0o755)
        return path

    def app(self, directory, name, identifier):
        main = self.executable(directory / 'Contents/MacOS' / name)
        info = {'CFBundlePackageType': 'APPL', 'CFBundleExecutable': name, 'CFBundleIdentifier': identifier,
                'LSMinimumSystemVersion': '14.0', 'CFBundleShortVersionString': '1.0'}
        (main.parents[1] / 'Info.plist').write_bytes(plistlib.dumps(info))
        return main

    def install(self):
        for name, version in self.versions.items():
            if name != 'chromium':
                write_input(self.host, f'node_modules/{name}/package.json', json.dumps({'name': name, 'version': version}))
        self.manifest.write_text(json.dumps(self.metadata))

    def control(self):
        self.versions['@deepseek-ai/cordis'] = '4.1.0'
        for name in (*managed.PACKAGES, '@deepseek-ai/dsh-computer-use'):
            self.versions[name] = managed.CUA_VERSION
            write_input(self.host, f'node_modules/{name}/lib/index.js', name)
        self.install()
        write_input(self.host, f'node_modules/{managed.BUNDLE}/cordis.patch.yml', 'permission bundle')
        native = Path('node_modules') / managed.ADAPTER / 'native/bin/darwin-arm64'
        write_input(self.host, native / 'current.json', json.dumps({'bundle': managed.CUA_BUNDLE}))
        write_input(self.host, 'node_modules/@deepseek-ai/cordis/lib/index.js', 'peer')
        main = self.app(native / managed.CUA_BUNDLE / 'DSH Computer Use.app', 'dsh-cua-native',
                        'com.deepseek.harness.computer-use')
        write_input(main.parents[1], '_CodeSignature/CodeResources', 'signature specimen')
        files = {p.relative_to(self.host).as_posix(): sha(p) for name in managed.PACKAGES
                 for p in (self.host / 'node_modules' / name).rglob('*') if p.is_file()}
        self.pin('CUA_SHA256', sha(main))
        self.pin('CUA_INVENTORY', fingerprint(files))
        self.metadata['computerUse'] = {'schemaVersion': 2, 'package': managed.ADAPTER, 'provider': 'dsh-cua', 'files': files}
        return main

    def browser_scripts(self):
        for name in ('browser-cache.mjs', 'browser-runtime.mjs', 'browser-pins.json'):
            shutil.copyfile(PLUGINS / 'scripts' / name, self.host / 'scripts' / name)

    def browser(self, *, snapshot=False):
        self.browser_scripts()
        pins = json.loads(managed.PINS.read_text())
        self.versions.update(pins['browserVersions'], chromium='1.0')
        for name in pins['browserVersions']:
            entry = 'lib/index.js' if name.startswith('@deepseek-ai/') else 'cli.js' if name == '@playwright/mcp' else 'index.js'
            write_input(self.host, f'node_modules/{name}/{entry}', name)
        descriptor = {'name': 'chromium', 'revision': '1', 'browserVersion': '1.1' if snapshot else '1.0'}
        write_input(self.host, 'node_modules/playwright-core/browsers.json', json.dumps({'browsers': [descriptor]}))
        cache = Path('browsers/chromium-1')
        if snapshot:
            main = self.app(cache / 'chrome-mac/Chromium.app', 'Chromium', 'org.chromium.Chromium')
            self.metadata['browserSource'] = 'https://example.org/chrome-mac.zip'
            target = {'url': self.metadata['browserSource'], 'folder': 'chrome-mac', 'chromiumVersion': '1.0',
                      'executable': main.relative_to(self.host / cache).as_posix()}
            pins['chromiumTargets'] = {'darwin-arm64': target}
        else:
            main = self.app(cache / 'chrome-mac-arm64' / (managed.CHROME + '.app'), managed.CHROME, 'com.google.chrome.for.testing')
            target = pins['targets']['darwin-arm64']
        tree = managed._browser_tree(self.host / cache)
        pins.update(browserRevision='1', chromiumVersion=descriptor['browserVersion'])
        target.update(executableSha256=sha(main), treeSha256=tree)
        config = json.dumps(pins)
        self.pin('PINS', write_input(self.root, 'pins.json', config))
        write_input(self.host, 'scripts/browser-pins.json', config)
        self.metadata.update(browserExecutable=main.relative_to(self.host).as_posix(), browserRevision='1',
                             browserSha256=sha(main), browserTreeSha256=tree)
        return main

    def check_profile(self, profile):
        self.install()
        for expected in (None, profile):
            receipt, runtime = audit_host(self.root, profile=expected)
            self.assertEqual(receipt['profile'], profile)
            self.assertEqual(set(receipt['applications']), PROFILES[profile])
            self.assertEqual(receipt['computerUseProvider'], 'dsh-cua' if 'computerUse' in PROFILES[profile] else None)
            self.assertEqual(bool(receipt['browserExecutable']), 'chromium' in PROFILES[profile])
        for wrong in PROFILES.keys() - {profile}:
            with self.subTest(actual=profile, requested=wrong), self.assertRaisesRegex(ValueError, 'found --' + profile):
                audit_host(self.root, profile=wrong)
        return runtime['apps']

    def test_slim_preserves_legacy_browser_peers_but_never_a_browser(self):
        self.browser_scripts()
        self.versions.update(json.loads(managed.PINS.read_text())['browserVersions'])
        self.check_profile('slim')
        self.metadata['browserRevision'] = '1'
        self.install()
        with self.assertRaisesRegex(ValueError, 'undeclared browser'):
            audit_host(self.root)

    def test_control_only_checks_signed_helper_and_permission_ui(self):
        main = self.control()
        apps = self.check_profile('computer-use-only')
        calls = []
        deploy.verify_upstream(apps, calls.append)
        self.assertEqual(calls, [['/usr/bin/codesign', '--verify', '--deep', '--strict', main.parents[2]]])
        ui = 'node_modules/@deepseek-ai/dsh-cua/lib/index.js'
        (self.host / ui).write_text('substituted permission UI')
        with self.assertRaisesRegex(ValueError, 'computerUse.files'):
            audit_host(self.root)
        self.metadata['computerUse']['files'][ui] = sha(self.host / ui)
        self.install()
        with self.assertRaisesRegex(ValueError, 'permission UI'):
            audit_host(self.root)

    def test_browser_only_needs_no_control_and_rejects_missing_executable(self):
        main = self.browser()
        apps = self.check_profile('browser-use-only')
        deploy.verify_upstream(apps, lambda cmd: self.fail(f'unexpected CUA signing check: {cmd}'))
        calls = []
        self.assertEqual(deploy.verify_chromium_images(self.root, apps['chromium'], [main.relative_to(self.root)], calls.append), 1)
        self.assertIn('--strict', calls[0])
        with self.assertRaisesRegex(ValueError, 'no Chromium images'):
            deploy.verify_chromium_images(self.root, apps['chromium'], ['unrelated'], calls.append)
        main.unlink()
        with self.assertRaisesRegex(ValueError, 'missing or broken'):
            audit_host(self.root)

    def test_complete_snapshot_binds_source_and_actual_version_separately_from_driver(self):
        self.browser(snapshot=True)
        self.control()
        self.check_profile('complete')
        self.versions['chromium'] = '1.1'
        self.install()
        with self.assertRaisesRegex(ValueError, 'release pins'):
            audit_host(self.root)
        self.versions['chromium'] = '1.0'
        self.metadata['browserSource'] += '.other'
        self.install()
        with self.assertRaisesRegex(ValueError, 'Chromium source'):
            audit_host(self.root)

    def test_complete_checks_both_upstreams(self):
        browser = self.browser()
        control = self.control()
        self.check_profile('complete')
        sidecar = write_input(browser.parents[1], 'resource', 'modified tree')
        with self.assertRaisesRegex(ValueError, 'tree differs'):
            audit_host(self.root)
        sidecar.unlink()
        control.unlink()
        with self.assertRaisesRegex(ValueError, 'computerUse.files'):
            audit_host(self.root)

    def test_control_only_requires_both_the_binding_and_the_local_consent_bundle(self):
        self.control()
        self.metadata['computerUse']['provider'] = 'another-provider'
        self.install()
        with self.assertRaisesRegex(ValueError, 'official DSH'):
            audit_host(self.root)
        self.metadata['computerUse']['provider'] = 'dsh-cua'
        self.install()
        (self.host / 'node_modules' / managed.BUNDLE / 'cordis.patch.yml').unlink()
        with self.assertRaisesRegex(ValueError, 'computerUse.files'):
            audit_host(self.root)
        del self.metadata['computerUse']
        self.install()
        with self.assertRaisesRegex(ValueError, 'unexpected capability package'):
            audit_host(self.root)

    def test_control_only_rejects_browser_scripts_even_as_links(self):
        self.control()
        self.install()
        for name in ('browser-cache.mjs', 'browser-runtime.mjs', 'browser-pins.json'):
            path = self.host / 'scripts' / name
            for target in (None, 'start-host.mjs', 'missing'):
                with self.subTest(script=name, target=target):
                    if target is None:
                        shutil.copyfile(PLUGINS / 'scripts' / name, path)
                    else:
                        path.symlink_to(target)
                    with self.assertRaisesRegex(ValueError, 'unexpected browser component.*' + name):
                        audit_host(self.root, profile='computer-use-only')
                    path.unlink()

    def test_control_only_requires_the_matching_validator_and_its_imports(self):
        self.control()
        self.install()
        for name in ('runtime-manifest', 'computer-use-runtime', 'native-runtime', 'windows-runtime'):
            path = self.host / 'scripts' / (name + '.mjs')
            with self.subTest(script=name):
                path.unlink()
                with self.assertRaisesRegex(ValueError, 'missing or broken.*' + name):
                    audit_host(self.root)
                path.write_text('throw Error("stale module")')
                with self.assertRaisesRegex(ValueError, 'does not match this source.*' + name):
                    audit_host(self.root)
                shutil.copyfile(PLUGINS / 'scripts' / path.name, path)

    def test_control_only_permits_workspace_links_but_not_browser_aliases(self):
        self.control()
        self.install()
        modules = self.host / 'node_modules'
        package = modules / 'gxde-plugin-workspace'
        (self.host / 'packages').mkdir()
        package.rename(self.host / 'packages/workspace')
        package.symlink_to('../packages/workspace')
        write_input(self.host, 'node_modules/default-browser/inspector/third_party/chromium/LICENSE', 'license')
        write_input(self.host, 'tools/other', 'ordinary launcher')
        (modules / '.bin').symlink_to('../tools')
        self.check_profile('computer-use-only')
        for path, target in (('tools/playwright-core.cmd', 'other'),
                             ('node_modules/playwright', '../packages/workspace'),
                             ('node_modules/other/node_modules/@playwright', '../../../packages/workspace'),
                             ('node_modules/@deepseek-ai/dsh-browser-use', '../../packages/workspace'),
                             ('node_modules/.bin/escape', '../../outside')):
            with self.subTest(link=path):
                link = self.host / path
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(target)
                with self.assertRaisesRegex(ValueError, 'unexpected|symlink leaves'):
                    audit_host(self.root)
                link.unlink()

    def test_reject_extra_browser_in_control_only(self):
        self.control()
        self.install()
        for path in ('browsers/chromium-1/extra', 'extra/Google Chrome for Testing.app/unlisted',
                     'extra/libwidevinecdm.dylib', 'node_modules/playwright-core/index.js',
                     'node_modules/.bin/playwright-mcp', 'node_modules/other/node_modules/@playwright/mcp/cli.js',
                     'node_modules/nested/node_modules/.bin/Playwright.BUNX', 'node_modules/.bin/playwright-mcp.ps1',
                     'node_modules/.bin/playwright-core.exe', 'node_modules/@playwright/another/index.js',
                     'node_modules/@deepseek-ai/dsh-experimental-browser-use-runtime/index.js',
                     'node_modules/other/node_modules/@deepseek-ai/dsh-experimental-browser-use-playwright-mcp/lib/index.js'):
            with self.subTest(extra=path):
                created = self.host / path
                while not created.parent.exists():
                    created = created.parent
                write_input(self.host, path, 'extra')
                with self.assertRaisesRegex(ValueError, 'undeclared browser|unexpected'):
                    audit_host(self.root)
                shutil.rmtree(created)
        self.versions['playwright'] = '1.0'
        self.install()
        with self.assertRaisesRegex(ValueError, 'unexpected capability package version'):
            audit_host(self.root)

    def test_browser_profiles_require_all_browser_scripts(self):
        self.browser()
        for profile in ('browser-use-only', 'complete'):
            if profile == 'complete':
                self.control()
            self.install()
            for name in ('browser-cache.mjs', 'browser-runtime.mjs', 'browser-pins.json'):
                with self.subTest(profile=profile, script=name):
                    path = self.host / 'scripts' / name
                    original = path.read_bytes()
                    path.unlink()
                    with self.assertRaisesRegex(ValueError, 'missing or broken.*' + name):
                        audit_host(self.root, profile=profile)
                    path.write_bytes(original)

    def test_browser_only_rejects_undeclared_control_or_foreign_backend(self):
        self.browser()
        self.install()
        for name in (*managed.PACKAGES, '@trycua', 'gxde-dsh-windows-consent'):
            with self.subTest(package=name):
                folder = self.host / 'node_modules' / name
                folder.mkdir(parents=True)
                with self.assertRaisesRegex(ValueError, 'unexpected capability package'):
                    audit_host(self.root)
                folder.rmdir()
        self.metadata['computerUse'] = None
        self.install()
        with self.assertRaisesRegex(ValueError, 'official DSH'):
            audit_host(self.root)

    def test_deployment_defaults_and_mutual_exclusion(self):
        self.assertEqual(deploy.arguments(self.cli()).profile, 'complete')
        for name in PROFILES:
            self.assertEqual(deploy.arguments(self.cli() + ['--' + name]).profile, name)
        for left, right in itertools.combinations(PROFILES, 2):
            flags = ['--' + left, '--' + right]
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                deploy.arguments(self.cli() + flags)
            self.assertEqual(error.exception.code, 2)
            result = subprocess.run([sys.executable, '-B', Path(deploy.__file__).with_name('verify.py'), *flags, self.root],
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
