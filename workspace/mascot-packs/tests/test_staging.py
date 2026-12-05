"""No package is rebuilt: exercise the staging rules used by cmake --install and CPack."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1]
ID = 'spark.sparky'
NOTICE = 'licenses/ATTRIBUTION.txt'


class Staging(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='sparky-stage-')
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.source = self.work / 'source'
        self.pack = self.source / ID
        self.policy = self.source / f'{ID}.approval.json'
        self.build = self.work / 'build'
        self.prefix = self.work / 'install'
        shutil.copytree(SOURCE / ID, self.pack)
        for name in ('CMakeLists.txt', 'InstallLayout.cmake', 'CheckRelease.cmake', self.policy.name):
            shutil.copy2(SOURCE / name, self.source / name)
        subprocess.run(['cmake', '-S', self.source, '-B', self.build], check=True, capture_output=True)

    def install(self):
        return subprocess.run(['cmake', '--install', self.build, '--prefix', self.prefix,
                               '--component', 'MascotSparky'], capture_output=True, text=True)

    def rejected_before_copy(self, filename):
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(filename, result.stderr)
        self.assertFalse(any(p.is_file() or p.is_symlink() for p in self.prefix.rglob('*')))

    def test_reviewed_inputs_install_with_their_approved_bytes(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        resources = self.prefix / ('Contents/Resources' if sys.platform == 'darwin' else 'share')
        installed = resources / 'gxde-aios/mascots' / ID
        policy = json.loads((resources / 'gxde-aios/mascot-approvals' / f'{ID}.json').read_bytes())
        for name, sha in {'mascot.json': policy['manifestSha256'], **policy['files']}.items():
            self.assertEqual(hashlib.sha256((installed / name).read_bytes()).hexdigest(), sha)
        for name in ('figure.png', 'figure-dark.png'):
            self.assertEqual((installed / 'originals' / name).read_bytes(), (SOURCE / ID / 'originals' / name).read_bytes())
        if sys.platform.startswith('linux'):
            self.assertEqual((installed / NOTICE).read_bytes(),
                             (self.prefix / 'share/doc/gxde-aios-mascot-sparky/copyright').read_bytes())

    def test_post_configure_changes_do_not_get_staged(self):
        for name in (NOTICE, 'mascot.json', 'art/figure-dark.png', 'originals/figure.png'):
            with self.subTest(name=name):
                path = self.pack / name
                original = path.read_bytes()
                try:
                    with path.open('ab') as stream:
                        stream.write(b'changed after configure')
                    self.rejected_before_copy(name)
                finally:
                    path.write_bytes(original)

    def test_repinning_a_changed_notice_is_not_release_approval(self):
        notice = self.pack / NOTICE
        notice.write_text('replacement notice', encoding='utf-8')
        policy = json.loads(self.policy.read_bytes())
        policy['files'][NOTICE] = hashlib.sha256(notice.read_bytes()).hexdigest()
        self.policy.write_text(json.dumps(policy), encoding='utf-8')
        self.rejected_before_copy(self.policy.name)

    def test_missing_or_linked_source_is_not_a_package_file(self):
        name = 'originals/figure-dark.png'
        path = self.pack / name
        path.unlink()
        self.rejected_before_copy(name)
        path.symlink_to(SOURCE / ID / name)  # Even a link to the right bytes is not a self-contained original.
        self.rejected_before_copy(name)


if __name__ == '__main__':
    unittest.main()
