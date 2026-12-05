"""Run the real Qt consumer on the build host in the installed Windows, .app and Linux layouts."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1]
HARNESS = SOURCE / 'tests/relocation'
ID = 'spark.sparky'
POLICY = json.loads((SOURCE / f'{ID}.approval.json').read_bytes())
MANIFEST = json.loads((SOURCE / ID / 'mascot.json').read_bytes())
NOTICE = (SOURCE / ID / 'licenses/ATTRIBUTION.txt').read_bytes()


def run(*args, **kw):
    result = subprocess.run(list(map(str, args)), stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    if result.returncode:
        raise RuntimeError(f'{args}: {result.stderr.decode(errors="replace")}\n{result.stdout.decode(errors="replace")}')
    return result.stdout


class Relocation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='mascot-layout-build-')
        cls.addClassCleanup(temp.cleanup)
        cls.build = Path(temp.name)
        run('cmake', '-G', 'Ninja', '-S', HARNESS, '-B', cls.build / 'reader')
        run('cmake', '--build', cls.build / 'reader', '--parallel', '4')

    def exercise(self, system, executable, resources, integrated_root=Path()):
        with tempfile.TemporaryDirectory(prefix='mascot-layout-') as temporary:
            work = Path(temporary)
            source_parent, dest_parent = work / '原始 目录', work / '搬移 之后 Ω'
            suffix = '.app' if system == 'Darwin' else ''
            original = source_parent / ('GXDE 桌面' + suffix)
            moved = dest_parent / ('Another 名称' + suffix)
            shared = Path('share/gxde-aios/mascots')
            # Valid, same-ID approved packs in the old fallback location and the process CWD.
            for parent in (source_parent, dest_parent):
                shutil.copytree(SOURCE / ID, parent / shared / ID)
            env = dict(os.environ, HOME=str(work / 'home'), XDG_CONFIG_HOME=str(work / 'cfg'),
                       XDG_DATA_HOME=str(work / 'data'), XDG_CACHE_HOME=str(work / 'cache'))
            binary = self.build / 'reader' / ('probe-' + system + ('.exe' if os.name == 'nt' else ''))
            (original / executable).parent.mkdir(parents=True)
            shutil.copy2(binary, original / executable)
            config = work / 'asset-build'
            run('cmake', '-S', SOURCE, '-B', config, '-DCMAKE_SYSTEM_NAME=' + system)

            def inspect(prefix, pref='default', choice=None):
                cmd = [prefix / executable, work / (pref + '.ini')]
                if choice is not None:
                    cmd.append(choice)
                return json.loads(run(*cmd, cwd=dest_parent, env=env))

            def available(state, root):
                self.assertEqual(Path(state['root']), root)
                self.assertEqual((state['id'], state['enabled'], state['error']), (ID, True, ''))
                self.assertEqual(set(state['themes']), {'light', 'dark'})
                for theme, actual in state['themes'].items():
                    expected = MANIFEST['assets'][theme]
                    self.assertEqual(actual['displaySha256'], POLICY['files'][expected['path']])
                    self.assertEqual(actual['licenseText'].encode('utf-8'), NOTICE)
                    for name in ('path', 'author', 'source', 'license', 'licenseFile', 'copyright', 'changes'):
                        self.assertEqual(actual[name], expected[name])

            def absent(state, root):
                self.assertEqual((Path(state['root']), state['id'], state['enabled'], state['themes']),
                                 (root, '', False, {}))

            run('cmake', '--install', config, '--prefix', original, '--component', 'Desktop')
            absent(inspect(original), original / resources / 'mascots')
            run('cmake', '--install', config, '--prefix', original, '--component', 'MascotSparky')
            available(inspect(original), original / resources / 'mascots')
            self.assertFalse(inspect(original, 'disabled', 'off')['enabled'])
            original.rename(moved)
            self.assertFalse(original.exists())
            available(inspect(moved), moved / resources / 'mascots')
            self.assertEqual((moved / resources / 'mascot-approvals' / f'{ID}.json').read_bytes(),
                             (SOURCE / f'{ID}.approval.json').read_bytes())
            off = inspect(moved, 'disabled')
            self.assertFalse(off['enabled'])
            self.assertEqual(off['themes'], {})
            explicit = dest_parent / shared
            available(inspect(moved, 'user-choice', explicit), explicit)
            shutil.rmtree(moved / resources / 'mascots' / ID)
            absent(inspect(moved), moved / resources / 'mascots')
            available(inspect(moved, 'user-choice'), explicit)

            # Stage the actual component as a Desktop subproject under the common --prefix.
            run('cmake', '-S', HARNESS, '-B', work / 'integrated', '-DSTAGE_LAYOUT=' + system)
            prefix = work / '完整 安装'
            run('cmake', '--install', work / 'integrated', '--component', 'MascotSparky', '--prefix', prefix)
            distribution = prefix / integrated_root
            installed_exe = distribution / executable
            installed_exe.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(binary, installed_exe)
            available(inspect(distribution), distribution / resources / 'mascots')

    def test_windows_portable(self):
        self.exercise('Windows', 'gxde-aios-desktop.exe', Path('share/gxde-aios'), Path('bin'))

    def test_macos_app(self):
        resources = Path('Contents/Resources/gxde-aios')
        self.exercise('Darwin', 'Contents/MacOS/gxde-aios-desktop', resources, Path('gxde-aios-desktop.app'))

    def test_linux_prefix(self):
        self.exercise('Linux', 'bin/gxde-aios-desktop', Path('share/gxde-aios'))


if __name__ == '__main__':
    unittest.main()
