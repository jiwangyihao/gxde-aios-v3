#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the complete GXDE AIOS arm64 desktop ZIP on native macOS, with local Chromium.

Use the built release plugins checkout and populated Bun/npm caches. No downloads.
  python3 -B deploy_complete.py --chromium-src /build/src --qt QT --gxtk7-prefix SDK \
    --icu ICU --qrencode QR --addon-inputs ADDONS --notices NOTICES --output GXDE-AIOS.zip
NOTICES must include chromium/LICENSE from src and the matching Chromium third-party
credits in chromium/credits.html. Supply all other redistribution notices alongside.
Keep the printed baseline SHA-256 independently. After moving or extracting the ZIP:
  python3 -B verify.py --complete --local-chromium-baseline GXDE-AIOS.chromium.json \
    --baseline-sha256 HEX gxde-aios-desktop.app
Only local ad-hoc signing; not a Developer ID or notarized distribution.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile

from deploy import SOURCE, require_separate_output, sha, verify_chromium_images
from macho import MACOS_TARGET, bundle_images
from managed_apps import PINS, _application, _browser_tree, local_chromium_pins
from verify import APP, PLUGINS, check_chromium_credits


OFFLINE = '(version 1)(allow default)(deny network-outbound (remote ip "*:*"))'


def stage_chromium(src, notices, cache):
    pins = json.loads(PINS.read_text(encoding='utf-8'))
    snapshot = pins['chromiumTargets']['darwin-arm64']
    version = snapshot['chromiumVersion']
    fields = dict(line.split('=', 1) for line in (src / 'chrome/VERSION').read_text().splitlines() if line)
    if '.'.join(fields[key] for key in ('MAJOR', 'MINOR', 'BUILD', 'PATCH')) != version:
        raise ValueError(f'expected Chromium source version {version}')
    if sha(src / 'DEPS') != '8e2163378d9fd7e1c2bb9956246e2d523faa70583c5a8ba978077b48fdbe2748':
        raise ValueError('wrong Chromium Mac_Arm 1681088 source dependencies')
    if sha(notices / 'chromium/LICENSE') != sha(src / 'LICENSE'):
        raise ValueError('Chromium notice does not match the source LICENSE')
    credits = notices / 'chromium/credits.html'
    out = src / 'out/Relink'
    effective = subprocess.check_output([src / 'buildtools/mac/gn', 'args', 'out/Relink',
                                         '--list=generate_about_credits', '--short'], cwd=src, text=True)
    if effective.split() != ['generate_about_credits', '=', 'true']:
        raise ValueError('rebuild with generate_about_credits = true')
    if credits.is_symlink() or sha(credits) != sha(out / 'gen/components/resources/about_credits.html'):
        raise ValueError('Chromium credits do not match the Relink output')

    source = out / 'Chromium.app'
    if source.resolve(strict=True) != source:
        raise ValueError('expected a real local out/Relink/Chromium.app')
    revision = cache / ('chromium-' + pins['browserRevision'])
    folder = snapshot['folder']
    executable = Path(snapshot['executable'])
    # Freeze before hashing. The source tree may still be used by the native build.
    app = shutil.copytree(source, revision / folder / source.name, symlinks=True)
    images = bundle_images(app)
    framework = app / 'Contents/Frameworks/Chromium Framework.framework'
    binary = (framework / 'Chromium Framework').resolve(strict=True)
    current = (framework / 'Versions/Current').resolve(strict=True)
    if (current.parent != framework / 'Versions' or binary != current / 'Chromium Framework'
            or binary not in images or images[binary].kind != 'dylib'):
        raise ValueError('invalid Chromium Framework version links or native image')
    check_chromium_credits(app, credits)
    if any(image.architectures != ('arm64',) or image.minos > MACOS_TARGET for image in images.values()):
        raise ValueError('Chromium requires native arm64 images compatible with the desktop deployment target')
    _, info = _application(revision, executable, 'org.chromium.Chromium')
    if info.get('CFBundleShortVersionString') != version:
        raise ValueError(f'expected Chromium.app version {version}')
    verify_chromium_images(revision, app, images, lambda command: subprocess.run(command, check=True))
    return local_chromium_pins(sha(revision / executable), _browser_tree(revision))


def release_view(work, pins):
    # Both verifiers resolve their trust root relative to their own source. Give
    # them one private release view, separate from the Host they will inspect.
    plugins = work / PLUGINS.name
    for name in ('scripts', 'patches', 'vendor'):
        shutil.copytree(PLUGINS / name, plugins / name, symlinks=True)
    for name in ('package.json', 'bun.lock', 'bunfig.toml'):
        shutil.copyfile(PLUGINS / name, plugins / name)
    # package-host enumerates real workspace directories and copies their built exports.
    shutil.copytree(PLUGINS / 'packages', plugins / 'packages', symlinks=True,
                    ignore=shutil.ignore_patterns('node_modules', '.git'))
    pin_file = plugins / 'scripts' / PINS.name
    if pin_file.is_symlink():
        raise ValueError('expected regular release pins')
    pin_file.write_text(json.dumps(pins, indent=2) + '\n', encoding='utf-8')
    desktop = work / SOURCE.name
    macos = desktop / 'packaging/macos'
    macos.mkdir(parents=True)
    for script in Path(__file__).resolve().parent.glob('*.py'):
        shutil.copyfile(script, macos / script.name)
    # ManagedHostRuntime.cmake invokes ../packaging/macos/check_host.py. A cmake
    # symlink would resolve that parent back into the upstream-only checkout.
    shutil.copytree(SOURCE / 'cmake', desktop / 'cmake')
    for item in SOURCE.iterdir():
        if item.name not in ('packaging', 'cmake'):
            (desktop / item.name).symlink_to(item)
    for name in ('contracts', 'mascot-packs', 'gxde-aios-platform'):
        (work / name).symlink_to(SOURCE.parent / name)
    return plugins, macos


def package(args):
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise ValueError('native arm64 macOS required for complete desktop packaging')
    output = args.output.parent.resolve(strict=True) / args.output.name
    baseline = output.with_suffix('.chromium.json')
    if output.suffix != '.zip' or os.path.lexists(output) or os.path.lexists(baseline):
        raise ValueError('choose a new .zip output and unused .chromium.json sibling')
    require_separate_output(output, (SOURCE.parent, args.chromium_src, args.notices, args.addon_inputs,
                                     args.qt, args.gxtk7_prefix, args.icu, args.qrencode))
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        cache, host, prefix = work / 'cache', work / 'host', work / 'desktop'
        pins = stage_chromium(args.chromium_src.resolve(strict=True), args.notices, cache)
        target = work / 'chromium.json'
        target.write_text(json.dumps(pins['chromiumTargets']['darwin-arm64'], indent=2) + '\n', encoding='utf-8')
        digest = sha(target)
        plugins, macos = release_view(work, pins)
        env = dict(os.environ, npm_config_offline='true', PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD='1')
        for command in (['scripts/browser-cache.mjs', 'verify', '--browser-cache', cache],
                        ['scripts/package-host.mjs', '--output', host, '--browser-cache', cache, '--computer-use']):
            subprocess.run(['/usr/bin/sandbox-exec', '-p', OFFLINE, 'node', *command], cwd=plugins, env=env, check=True)
        subprocess.run([sys.executable, '-B', macos / 'deploy.py', '--complete', '--prefix', prefix,
                        '--host-runtime', host, '--qt', args.qt, '--gxtk7-prefix', args.gxtk7_prefix,
                        '--icu', args.icu, '--qrencode', args.qrencode, '--addon-inputs', args.addon_inputs,
                        '--notices', args.notices], check=True)
        archive = work / 'desktop.zip'
        subprocess.run(['/usr/bin/ditto', '-c', '-k', '--norsrc', '--keepParent', prefix / (APP + '.app'), archive],
                       check=True)
        # Re-open the deliverable with the original checkout, not the private pins.
        unpacked = work / 'unpacked'
        subprocess.run(['/usr/bin/ditto', '-x', '-k', archive, unpacked], check=True)
        app = unpacked / (APP + '.app')
        subprocess.run([sys.executable, '-B', Path(__file__).resolve().with_name('verify.py'), '--complete',
                        '--local-chromium-baseline', target, '--baseline-sha256', digest, app],
                       stdout=subprocess.DEVNULL, check=True)
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', app], check=True)
        os.link(target, baseline)
        try:
            os.link(archive, output)
        except OSError:
            baseline.unlink()
            raise
    print(f'{digest}  {baseline}')
    print(f'{sha(output)}  {output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for flag in ('chromium-src', 'qt', 'gxtk7-prefix', 'icu', 'qrencode', 'addon-inputs', 'notices', 'output'):
        parser.add_argument('--' + flag, required=True, type=Path)
    try:
        package(parser.parse_args())
    except (OSError, ValueError, KeyError, RuntimeError, plistlib.InvalidFileException, subprocess.SubprocessError) as error:
        sys.exit('complete macOS packaging: ' + str(error))
