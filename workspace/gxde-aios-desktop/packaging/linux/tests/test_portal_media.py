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
        for key, asset in self.lock['assets'].items():
            data = ('bounded-metadata-fixture-' + key).encode()
            asset.update(bytes=len(data), sha256=sha256(data).hexdigest())
            (self.assets / asset['name']).write_bytes(data)
        self.addCleanup(patch.stopall)
        patch.object(media, 'LOCK', self.lock).start()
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
        return media.prepare_media(self.host, self.assets, self.output)

    def test_corrupt_weight_is_not_published_and_input_is_preserved(self):
        path = self.assets / self.lock['assets']['model']['name']
        damaged = b'x' * path.stat().st_size
        path.write_bytes(damaged)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.prepare()
        self.assertFalse(self.output.exists())
        self.assertEqual(path.read_bytes(), damaged)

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
        self.assertEqual(set(result['runtimePackages']), {'python3', 'python3-pil', 'python3-numpy', 'ffmpeg'})
        installed = stage / media.MEDIA_PATH
        for name in media.SOURCE_FILES:
            self.assertEqual((installed / name).read_bytes(), (media.SOURCE / name).read_bytes())
        self.assertTrue((installed / 'gxde-portal-media').stat().st_mode & 0o001)
        for path in installed.rglob('*'):
            self.assertTrue(path.stat().st_mode & (0o001 if path.is_dir() else 0o004), str(path))


class ReleaseMediaRequirements(unittest.TestCase):
    def test_project_release_cannot_silently_omit_component(self):
        with self.assertRaisesRegex(ValueError, '--portal-media-dir'):
            build_deb.build_package(SimpleNamespace(project_release=True, dsh_runtime_dir=Path('/unused'), portal_media_dir=None))

    def test_required_dependencies_cannot_be_replaced_by_optional_alternatives(self):
        names = media.RUNTIME_PACKAGES
        dependencies.require_portal_media_depends(', '.join(name + ' (>= 1)' for name in names))
        for missing in names:
            with self.subTest(missing=missing):
                with self.assertRaises(dependencies.DependencyError):
                    dependencies.require_portal_media_depends(', '.join(name for name in names if name != missing))
                with self.assertRaises(dependencies.DependencyError):
                    dependencies.require_portal_media_depends(', '.join(name if name != missing else name + ' | replacement' for name in names))


if __name__ == '__main__':
    unittest.main()
