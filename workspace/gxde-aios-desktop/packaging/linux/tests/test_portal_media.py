#!/usr/bin/env python3
"""Bounded PortalMedia packaging regressions; fixture binaries are never executed."""
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import zipfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_deb
import dependencies
import portal_media as media


class MediaPackageContract(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='portal-media-contract-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.host = self.root / 'host'; self.host.mkdir()
        self.assets = self.root / 'assets'; self.assets.mkdir()
        self.output = self.root / 'prepared'
        self.lock = copy.deepcopy(media.LOCK)
        self.demucs_assets = self.root / 'demucs-assets'; self.demucs_assets.mkdir()
        self.wheelhouse = self.root / 'wheels'; self.wheelhouse.mkdir()
        self.demucs_lock = copy.deepcopy(media.demucs_runtime.LOCK)
        abi = sys.implementation.cache_tag
        model = b'metadata-only model fixture, never executed'
        self.demucs_lock['model'].update(bytes=len(model), sha256=sha256(model).hexdigest())
        (self.demucs_assets / self.demucs_lock['model']['name']).write_bytes(model)
        wheel = self.wheelhouse / 'fixture-1-py3-none-any.whl'
        members = {'fixture.py': b'# metadata-only library fixture\n', 'fixture-1.dist-info/LICENSE': b'fixture license\n'}
        with zipfile.ZipFile(wheel, 'w') as archive:
            for name, content in members.items():
                archive.writestr(name, content)
        self.demucs_lock['wheels'] = {abi: [{'name': 'fixture', 'version': '1',
            'url': 'https://example.invalid/' + wheel.name, 'sha256': media.digest(wheel)}]}
        self.demucs_lock['inventorySha256'] = {abi: media.demucs_runtime.inventory_digest(
            {name: sha256(content).hexdigest() for name, content in members.items()})}
        for key, asset in self.lock['assets'].items():
            data = ('bounded-metadata-fixture-' + key).encode()
            asset.update(bytes=len(data), sha256=sha256(data).hexdigest())
            (self.assets / asset['name']).write_bytes(data)
        self.addCleanup(patch.stopall)
        patch.object(media, 'LOCK', self.lock).start()
        background = copy.deepcopy(media.BACKGROUND_LOCK)
        for key, asset in background['assets'].items():
            data = ('bounded-background-fixture-' + key).encode()
            asset.update(bytes=len(data), sha256=sha256(data).hexdigest())
            (self.assets / asset['name']).write_bytes(data)
        patch.object(media, 'BACKGROUND_LOCK', background).start()
        patch.object(media.demucs_runtime, 'LOCK', self.demucs_lock).start()
        self.put('gxde-host-runtime.json', {'platform': 'linux', 'arch': 'x64'})
        for name, version in ((self.lock['provider'], self.lock['providerVersion']), ('sherpa-onnx-node', self.lock['sherpaVersion'])):
            self.put('node_modules/' + name + '/package.json', {'name': name, 'version': version})
        provider = 'node_modules/' + self.lock['provider']
        self.put(provider + '/runtime/assets.json', {'models': {'int8': self.upstream('model')},
                                                   'tokens': self.upstream('tokens'), 'vad': self.upstream('vad')})
        self.put(provider + '/lib/worker.js', 'metadata-only worker, not executed')
        node = self.put('node_modules/node/bin/node', 'metadata-only ELF fixture, not executed')
        node.chmod(0o755)

    def upstream(self, key):
        return {name: self.lock['assets'][key][name] for name in ('name', 'url', 'bytes', 'sha256')}

    def put(self, name, value):
        path = self.host / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def prepare(self):
        return media.prepare_media(self.host, self.assets, self.output,
                                   demucs_assets=self.demucs_assets, wheelhouse=self.wheelhouse)

    def test_corrupt_weight_is_not_published_and_input_is_preserved(self):
        path = self.assets / self.lock['assets']['model']['name']
        damaged = b'x' * path.stat().st_size
        path.write_bytes(damaged)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.prepare()
        self.assertFalse(self.output.exists())
        self.assertEqual(path.read_bytes(), damaged)

    def test_missing_or_corrupt_background_model_is_never_published(self):
        for role, asset in media.BACKGROUND_LOCK['assets'].items():
            with self.subTest(role=role):
                path = self.assets / asset['name']
                original = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(ValueError, 'regular file'):
                    self.prepare()
                self.assertFalse(self.output.exists())
                damaged = b'x' * asset['bytes']
                path.write_bytes(damaged)
                with self.assertRaisesRegex(ValueError, 'background model SHA-256'):
                    self.prepare()
                self.assertFalse(self.output.exists())
                self.assertEqual(path.read_bytes(), damaged)
                path.write_bytes(original)

    def test_existing_output_and_linked_asset_are_never_replaced_or_followed(self):
        self.output.mkdir()
        sentinel = self.output / 'keep'; sentinel.write_text('keep')
        with self.assertRaisesRegex(ValueError, 'must be new'):
            self.prepare()
        self.assertEqual(sentinel.read_text(), 'keep')
        shutil.rmtree(self.output)
        asset = self.assets / self.lock['assets']['tokens']['name']
        moved = asset.with_suffix('.original'); asset.rename(moved); asset.symlink_to(moved)
        with self.assertRaisesRegex(ValueError, 'regular file'):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_host_or_packaged_weight_drift_is_rejected(self):
        self.prepare()
        worker = self.host / ('node_modules/' + self.lock['provider'] + '/lib/worker.js')
        original = worker.read_bytes(); worker.write_bytes(b'changed worker')
        with self.assertRaisesRegex(ValueError, 'Host binding'):
            media.inspect_media(self.output, self.host, required=True)
        worker.write_bytes(original)
        model = self.output / 'sensevoice' / self.lock['assets']['model']['name']
        model.write_bytes(b'x' * model.stat().st_size)
        with self.assertRaisesRegex(ValueError, 'digest'):
            media.inspect_media(self.output, self.host, required=True)

    def test_demucs_corrupt_model_or_wheel_is_not_published(self):
        for path in (self.demucs_assets / self.demucs_lock['model']['name'],
                     next(self.wheelhouse.glob('*.whl'))):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(b'x' * len(original))
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    self.prepare()
                self.assertFalse(self.output.exists())
                self.assertEqual(path.read_bytes(), b'x' * len(original))
                path.write_bytes(original)

    def test_rewriting_runtime_manifest_cannot_bless_modified_dependencies(self):
        self.prepare()
        runtime = self.output / 'demucs'
        library = runtime / 'python/fixture.py'
        library.write_bytes(b'changed')
        record = json.loads((runtime / 'runtime.json').read_text())
        record['files']['fixture.py'] = media.digest(library)
        (runtime / 'runtime.json').write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, 'inventory'):
            media.inspect_media(self.output, self.host, required=True)

    @unittest.skipUnless(shutil.which('cmake'), 'CMake is required for component installation')
    def test_real_component_install_retains_processors_models_and_full_licenses(self):
        self.prepare()
        project = self.root / 'cmake'; project.mkdir()
        component = Path(__file__).resolve().parents[3] / 'cmake/PortalMedia.cmake'
        (project / 'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.22)\nproject(MediaInstall NONE)\n'
            'set(CMAKE_INSTALL_LIBEXECDIR libexec)\ninclude("' + str(component) + '")\n')
        build = self.root / 'build'
        subprocess.run(['cmake', '-S', project, '-B', build, '-DCMAKE_INSTALL_PREFIX=/usr',
                        '-DGXDE_PORTAL_MEDIA_RUNTIME_DIR=' + str(self.output)], check=True, capture_output=True)
        stage = self.root / 'installed'
        subprocess.run(['cmake', '--install', build, '--component', 'PortalMedia'],
                       env={**os.environ, 'DESTDIR': str(stage)}, check=True, capture_output=True)
        shutil.copytree(self.host, stage / media.HOST_PATH)
        result = media.inspect_stage(stage, required=True)
        self.assertEqual(set(result['runtimePackages']), {'python3', 'python3-pil', 'python3-numpy', 'python3-onnxruntime', 'ffmpeg'})
        installed = stage / media.MEDIA_PATH
        for name in media.SOURCE_FILES:
            self.assertEqual((installed / name).read_bytes(), (media.SOURCE / name).read_bytes())
        self.assertTrue((installed / 'gxde-portal-media').stat().st_mode & 0o001)
        for path in installed.rglob('*'):
            self.assertTrue(path.stat().st_mode & (0o001 if path.is_dir() else 0o004), str(path))


class ReleaseMediaRequirements(unittest.TestCase):
    def test_project_release_cannot_silently_omit_component(self):
        for profile in ('full', 'computer-use-only', 'browser-use-only'):
            args = SimpleNamespace(profile=profile, dsh_runtime_dir=Path('/unused'), portal_media_dir=None)
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, '--portal-media-dir'):
                build_deb.build_package(args)

    def test_required_dependencies_cannot_be_replaced_by_optional_alternatives(self):
        names = media.RUNTIME_PACKAGES
        dependencies.require_portal_media_depends(', '.join(name + (' (= 1.21.0)' if name == 'python3-onnxruntime' else ' (>= 1)') for name in names))
        for missing in names:
            with self.subTest(missing=missing):
                with self.assertRaises(dependencies.DependencyError):
                    dependencies.require_portal_media_depends(', '.join(name for name in names if name != missing))
                with self.assertRaises(dependencies.DependencyError):
                    dependencies.require_portal_media_depends(', '.join(name if name != missing else name + ' | replacement' for name in names))

    def test_background_runtime_must_match_the_verified_package(self):
        prefix = ', '.join(name for name in media.RUNTIME_PACKAGES if name != 'python3-onnxruntime')
        for dependency in ('python3-onnxruntime', 'python3-onnxruntime (>= 1.21.0)', 'python3-onnxruntime (= 1.20.0)'):
            with self.subTest(dependency=dependency), self.assertRaises(dependencies.DependencyError):
                dependencies.require_portal_media_depends(prefix + ', ' + dependency)


if __name__ == '__main__':
    unittest.main()
