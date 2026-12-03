#!/usr/bin/env python3
"""Exercise the static deployment gate on genuinely linked test images (not a GXDE build).

Requires a Darwin linker (Apple ld, ld64.lld or rust-lld). Without --objects, clang
cross-compiles the trivial C input. --output and its parent must be new/existing respectively.
The test never executes a Mach-O or imports Qt. It retains its moved specimen and receipts.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from macho import inspect
from verify import APP, verify


MODULES = {'QML': (), 'QtQml': ('QML', 'QtQml.Models'), 'QtQml.Models': ('QML',),
           'QtCore': ('QtQml',), 'QtQuick': ('QtQml',), 'QtQuick.Window': ('QtQuick',),
           'QtQuick.Layouts': ('QtQuick',), 'QtQuick.Templates': ('QtQuick',),
           'QtQuick.Controls': ('QtQuick',), 'QtQuick.Controls.Fusion': ('QtQuick.Controls.Basic',),
           'QtQuick.Controls.Basic': ('QtQuick.Templates',)}
FRAMEWORKS = ('QtCore', 'QtGui', 'QtWidgets', 'QtNetwork', 'QtWebSockets', 'QtQml', 'QtQuick', 'QtQuickControls2', 'QtSvg')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--linker', required=True, type=Path)
    parser.add_argument('--objects', type=Path, help='precompiled arm64.o, x86_64.o and ios-arm64.o, each defining main')
    parser.add_argument('--qt-qml', type=Path, help='copy real Qt qmldir descriptors instead of writing test descriptors')
    args = parser.parse_args()
    out = args.output.resolve(); out.mkdir(mode=0o700)
    linker = [str(args.linker.resolve(strict=True))]
    if args.linker.name in ('rust-lld', 'lld'):
        linker += ['-flavor', 'darwin']
    objdir = args.objects.resolve(strict=True) if args.objects else out/'objects'
    if not args.objects:
        objdir.mkdir(); cc = shutil.which('clang')
        if not cc:
            raise SystemExit('clang is required unless --objects is supplied')
        for target, name in [('arm64-apple-macos12', 'arm64'), ('x86_64-apple-macos12', 'x86_64'), ('arm64-apple-ios16', 'ios-arm64')]:
            subprocess.run([cc, '-target', target, '-x', 'c', '-c', '-ffreestanding', '-o', objdir/(name+'.o'), '-'],
                           input=b'int main(void) { return 0; }\n', check=True)
    def link(path, install_id=None, deps=(), rpaths=(), arch='arm64', osname='macos'):
        path.parent.mkdir(parents=True, exist_ok=True)
        ver = '12.0' if osname == 'macos' else '16.0'
        obj = objdir/(('ios-' if osname == 'ios' else '') + arch + '.o')
        argv = [*linker, '-arch', arch, '-platform_version', osname, ver, ver, '-headerpad_max_install_names',
                *(['-dylib', '-install_name', install_id] if install_id else ['-e', '_main']), '-o', path, obj]
        for dep in deps: argv.extend(['-needed_library', dep])
        for rp in rpaths: argv.extend(['-rpath', rp])
        subprocess.run(argv, check=True)
        return path
    bundle = out/'first prefix'/(APP+'.app'); c = bundle/'Contents'; fw = c/'Frameworks'
    res = c/'Resources'; res.mkdir(parents=True); (c/'Info.plist').write_bytes(plistlib.dumps({'CFBundlePackageType':'APPL', 'CFBundleExecutable':APP}))
    (res/'qt.conf').write_text('[Paths]\nPlugins = PlugIns\nQmlImports = Resources/qml\nImports = Resources/qml\n')
    system = link(out/'link-inputs/libc++.1.dylib', '/usr/lib/libc++.1.dylib')  # SDK stand-in, never copied to the bundle.
    def dylib(leaf, deps=()): return link(fw/leaf, '@rpath/'+leaf, deps)
    data = dylib('libicudata.79.dylib'); uc = dylib('libicuuc.79.dylib', [data,system]); icu = dylib('libicui18n.79.dylib', [uc]); qr = dylib('libqrencode.4.dylib')
    frameworks = {}
    for name in FRAMEWORKS:
        path = f'{name}.framework/Versions/A/{name}'
        image = link(fw/path, '@rpath/'+path, [frameworks['QtCore']] if frameworks else [system]); frameworks[name] = image
        (image.parent.parent/'Current').symlink_to('A', target_is_directory=True)
        (fw/(name+'.framework')/name).symlink_to('Versions/Current/'+name)
    def plugin(folder, name, owner):
        return link(c/'PlugIns'/folder/name, '@loader_path/'+name, [frameworks[owner]])
    plugin('platforms','libqcocoa.dylib','QtGui'); plugin('imageformats','libqsvg.dylib','QtSvg')
    seen = set(); todo = list(MODULES)
    while todo:
        uri = todo.pop()
        if uri in seen: continue
        seen.add(uri); folder = Path(*uri.split('.')); md = res/'qml'/folder; md.mkdir(parents=True, exist_ok=True)
        if args.qt_qml:
            descriptor = (args.qt_qml/folder/'qmldir').read_text()
        else:
            descriptor = 'module '+uri+'\n'+''.join('import '+dep+' auto\n' for dep in MODULES[uri])
            if uri != 'QML': descriptor += 'plugin '+uri.replace('.','').lower()+'plugin\n'
        (md/'qmldir').write_text(descriptor)
        todo += re.findall(r'^(?:default )?(?:import|depends) ([\w.]+)', descriptor, re.M)
        for name in re.findall(r'^(?:optional )?plugin (\w+)', descriptor, re.M):
            libname = 'lib'+name+'.dylib'; real = c/'PlugIns/quick'/libname
            if not real.exists(): plugin('quick', libname, 'QtQml')
            (md/libname).symlink_to(os.path.relpath(real, md))
    main = link(c/'MacOS'/APP, deps=[*frameworks.values(),icu,qr], rpaths=['@executable_path/../Frameworks'])
    assert 'arm64' in inspect(main).architectures
    before = verify(bundle)
    relocated = out/'moved prefix'/(APP+'.app'); relocated.parent.mkdir(); bundle.rename(relocated); bundle.parent.rmdir()
    after = verify(relocated); assert before == after, 'audit depends on the original bundle location'
    c = relocated/'Contents'; main = c/'MacOS'/APP
    report = {'scope':'test binaries linked for macOS, not the GXDE executable or Apple Qt distribution; no image executed',
              'relocatedBundle':str(relocated.relative_to(out)), 'missingOrInvalid':{}, 'accepted':after}
    def reject(label, expected):
        try: verify(relocated)
        except (ValueError, OSError) as err:
            assert expected in str(err), (label, expected, str(err)); report['missingOrInvalid'][label] = str(err)
        else: raise AssertionError('invalid bundle accepted: '+label)
    @contextmanager
    def absent(path):
        backup = out/'displaced'; path.rename(backup)
        try: yield
        finally: backup.rename(path)
    with absent(c/'Frameworks/libicudata.79.dylib'): reject('missing indirect ICU', 'libicudata.79.dylib')
    with absent(c/'Frameworks/libqrencode.4.dylib'): reject('missing QR library','libqrencode.4.dylib')
    with absent(c/'PlugIns/platforms/libqcocoa.dylib'): reject('missing Cocoa','libqcocoa.dylib')
    with absent(c/'PlugIns/imageformats/libqsvg.dylib'): reject('missing SVG','libqsvg.dylib')
    with absent(c/'Resources/qml/QtQuick/Controls/Fusion/qmldir'): reject('missing dynamic Fusion import','QtQuick/Controls/Fusion/qmldir')
    fusion_link = next((c/'Resources/qml/QtQuick/Controls/Fusion').glob('*.dylib'))
    with absent(fusion_link): reject('missing declared QML plugin', fusion_link.name)
    conf = c/'Resources/qt.conf'
    with absent(conf):
        conf.write_text('[Paths]\nPlugins=/build/Qt/plugins\nQmlImports=Resources/qml\n'); reject('SDK plugin root','bundle-relative'); conf.unlink()
    outside = c/'Resources/escaped'; outside.symlink_to('../../../link-inputs')
    try: reject('external symlink','symlink')
    finally: outside.unlink()
    with absent(main):
        link(main,arch='x86_64'); reject('wrong executable architecture','arm64'); main.unlink()
        link(main,osname='ios'); reject('wrong Apple platform','macOS'); main.unlink()
        link(main,rpaths=['/build/Qt/lib']); reject('external runpath','/build/Qt/lib'); main.unlink()
        qr_moved = c/'Frameworks/libqrencode.4.dylib'
        link(main,deps=[qr_moved],rpaths=['@executable_path/wrong']); reject('present but unreachable library','unresolved @rpath/libqrencode.4.dylib'); main.unlink()
        host_only = link(out/'link-inputs/libhostonly.dylib','/build/Qt/libhostonly.dylib')
        link(main,deps=[host_only]); reject('absolute build install name','/build/Qt/libhostonly.dylib'); main.unlink()
    # Universal container backed by two real, independently linked slices.
    arm = main.read_bytes(); intel = link(out/'intel-main',arch='x86_64').read_bytes(); align=16384
    off1=align; off2=((off1+len(arm)+align-1)//align)*align
    fat=bytearray(off2+len(intel)); struct.pack_into('>II',fat,0,0xcafebabe,2)
    for i,raw,offset in [(0,arm,off1),(1,intel,off2)]:
        cpu,sub=struct.unpack_from('<II',raw,4); struct.pack_into('>IIIII',fat,8+20*i,cpu,sub,offset,len(raw),14);fat[offset:offset+len(raw)]=raw
    with absent(main):
        main.write_bytes(fat); main.chmod(0o755)
        assert verify(relocated)['machO']['images']['MacOS/'+APP]['slices']==('arm64','x86_64')
        report['universalSlices']=['arm64','x86_64']; main.unlink()
    assert verify(relocated) == after
    (out/'checks.json').write_text(json.dumps(report,indent=2)+'\n')
    print('PASS: verified relocated linked specimen, universal arm64 slice and',len(report['missingOrInvalid']),'negative cases;',out/'checks.json')


if __name__ == '__main__':
    main()
