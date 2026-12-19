#!/usr/bin/env python3
"""Prepare and inspect the offline PortalMedia component; never install or download."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

import demucs_runtime

sys.dont_write_bytecode = True
SOURCE = Path(__file__).resolve().parents[2].parent / 'gxde-aios-plugins/packages/portal/media'
MEDIA_PATH = 'usr/libexec/gxde-aios/portal-media'
HOST_PATH = 'usr/libexec/gxde-aios/host'
MANIFEST = 'gxde-portal-media.json'
SOURCE_FILES = ('gxde-portal-media', 'audio.py', 'transcribe.cjs', 'background.py', 'vocals.py', 'model-lock.json',
                'background-lock.json', 'licenses/Background-Apache-2.0.txt', 'licenses/rembg-MIT.txt',
                'demucs-lock.json', 'licenses/Demucs-MIT.txt',
                'licenses/FunASR-MODEL-LICENSE.txt', 'licenses/Silero-MIT.txt', 'licenses/NOTICE.txt')
LOCK = json.loads((SOURCE / 'model-lock.json').read_text(encoding='utf-8'))
BACKGROUND_LOCK = json.loads((SOURCE / 'background-lock.json').read_text(encoding='utf-8'))
RUNTIME_PACKAGES = ('python3', 'python3-pil', 'python3-numpy', 'python3-onnxruntime', 'ffmpeg')


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def regular(root, name):
    path = root / name
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('PortalMedia requires an in-tree regular file: ' + str(path))
    return path


def host_binding(host):
    host = Path(host).resolve(strict=True)
    manifest = json.loads(regular(host, 'gxde-host-runtime.json').read_text(encoding='utf-8'))
    if manifest.get('platform') != 'linux' or manifest.get('arch') not in ('x64', 'arm64'):
        raise ValueError('PortalMedia requires a prepared native Linux Host')
    provider = 'node_modules/' + LOCK['provider']
    for name, version in ((LOCK['provider'], LOCK['providerVersion']), ('sherpa-onnx-node', LOCK['sherpaVersion'])):
        package = json.loads(regular(host, 'node_modules/' + name + '/package.json').read_text(encoding='utf-8'))
        if package.get('name') != name or package.get('version') != version:
            raise ValueError('PortalMedia Host package version mismatch: ' + name)
    assets = json.loads(regular(host, provider + '/runtime/assets.json').read_text(encoding='utf-8'))
    for key, upstream in (('model', assets['models']['int8']), ('tokens', assets['tokens']), ('vad', assets['vad'])):
        if upstream != {k: LOCK['assets'][key][k] for k in ('name', 'url', 'bytes', 'sha256')}:
            raise ValueError('PortalMedia Host model lock mismatch: ' + key)
    node = regular(host, 'node_modules/node/bin/node')
    if not node.stat().st_mode & 0o001:
        raise ValueError('PortalMedia requires a public executable managed Node')
    return {'platform': manifest['platform'], 'arch': manifest['arch'],
            'provider': LOCK['provider'], 'providerVersion': LOCK['providerVersion'],
            'sherpaVersion': LOCK['sherpaVersion'], 'nodeSha256': digest(node),
            'workerSha256': digest(regular(host, provider + '/lib/worker.js'))}


def inspect_media(media, host, *, required=False):
    """Validate bytes and provenance without executing anything in the supplied tree."""
    media = Path(media)
    if not media.exists() and not media.is_symlink():
        if required:
            raise ValueError('project release requires the prepared PortalMedia component')
        return None
    if media.is_symlink() or not media.is_dir():
        raise ValueError('PortalMedia directory must not be a link')
    record = json.loads(regular(media, MANIFEST).read_text(encoding='utf-8'))
    expected = {name: digest(SOURCE / name) for name in SOURCE_FILES}
    for asset in LOCK['assets'].values():
        name = 'sensevoice/' + asset['name']
        if regular(media, name).stat().st_size != asset['bytes']:
            raise ValueError('PortalMedia model byte count mismatch: ' + name)
        expected[name] = asset['sha256']
    for asset in BACKGROUND_LOCK['assets'].values():
        name = 'rembg/' + asset['name']
        if regular(media, name).stat().st_size != asset['bytes']:
            raise ValueError('PortalMedia background model byte count mismatch: ' + name)
        expected[name] = asset['sha256']
    expected.update(demucs_runtime.expected_files(media / 'demucs'))
    if (record.get('schema') != 'gxde.portal-media.v1' or record.get('files') != expected
            or record.get('host') != host_binding(host)):
        raise ValueError('PortalMedia manifest/source/Host binding mismatch')
    members = set()
    for path in media.rglob('*'):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError('PortalMedia contains a linked or special member: ' + str(path))
        if path.is_file():
            members.add(path.relative_to(media).as_posix())
    if members != {*expected, MANIFEST}:
        raise ValueError('PortalMedia has missing or unmanaged members')
    for name, expected_sha in expected.items():
        path = regular(media, name)
        if digest(path) != expected_sha or not path.stat().st_mode & 0o004:
            raise ValueError('PortalMedia file digest/permission mismatch: ' + name)
    if not regular(media, 'gxde-portal-media').stat().st_mode & 0o001:
        raise ValueError('PortalMedia helper is not publicly executable')
    return {'schema': record['schema'], 'manifestSha256': digest(media / MANIFEST),
            'files': expected, 'host': record['host'], 'runtimePackages': list(RUNTIME_PACKAGES)}


def inspect_stage(stage, *, required=False):
    stage = Path(stage)
    return inspect_media(stage / MEDIA_PATH, stage / HOST_PATH, required=required)


def prepare_media(host, assets, output, *, background_assets=None, demucs_assets, wheelhouse):
    host, assets = Path(host).resolve(strict=True), Path(assets).resolve(strict=True)
    background_assets = Path(background_assets or assets).resolve(strict=True)
    demucs_assets, wheelhouse = Path(demucs_assets).resolve(strict=True), Path(wheelhouse).resolve(strict=True)
    output = Path(output)
    output = output.parent.resolve(strict=True) / output.name
    for source in (host, assets, background_assets, demucs_assets, wheelhouse, SOURCE.resolve()):
        if output.is_relative_to(source) or source.is_relative_to(output):
            raise ValueError('PortalMedia output must not overlap an input')
    if os.path.lexists(output):
        raise ValueError('PortalMedia output must be new; nothing was replaced')
    binding = host_binding(host)
    with tempfile.TemporaryDirectory(prefix='.portal-media-', dir=output.parent) as directory:
        stage = Path(directory)
        stage.chmod(0o755)
        files = {}
        for name in SOURCE_FILES:
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(regular(SOURCE, name), target)
            target.chmod(0o755 if name == 'gxde-portal-media' else 0o644)
            files[name] = digest(target)
        (stage / 'sensevoice').mkdir(mode=0o755)
        for asset in LOCK['assets'].values():
            name = 'sensevoice/' + asset['name']
            source = regular(assets, asset['name'])
            if source.stat().st_size != asset['bytes']:
                raise ValueError('PortalMedia model byte count mismatch: ' + asset['name'])
            shutil.copyfile(source, stage / name)
            (stage / name).chmod(0o644)
            if digest(stage / name) != asset['sha256']:
                raise ValueError('PortalMedia model SHA-256 mismatch: ' + asset['name'])
            files[name] = asset['sha256']
        (stage / 'rembg').mkdir(mode=0o755)
        for asset in BACKGROUND_LOCK['assets'].values():
            source = regular(background_assets, asset['name'])
            if source.stat().st_size != asset['bytes']:
                raise ValueError('PortalMedia background model SHA-256/byte count mismatch: ' + asset['name'])
            name = 'rembg/' + asset['name']
            shutil.copyfile(source, stage / name)
            (stage / name).chmod(0o644)
            if digest(stage / name) != asset['sha256']:
                raise ValueError('PortalMedia background model SHA-256 mismatch: ' + asset['name'])
            files[name] = asset['sha256']
        demucs_runtime.prepare(demucs_assets, wheelhouse, stage / 'demucs')
        files.update(demucs_runtime.expected_files(stage / 'demucs'))
        for path in stage.rglob('*'):
            if path.is_dir():
                path.chmod(0o755)
        (stage / MANIFEST).write_text(json.dumps({'schema': 'gxde.portal-media.v1', 'host': binding,
                                                 'files': files}, sort_keys=True, indent=2) + '\n', encoding='utf-8')
        (stage / MANIFEST).chmod(0o644)
        if os.path.lexists(output):
            raise ValueError('PortalMedia output appeared; nothing was replaced')
        stage.rename(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    prepare = sub.add_parser('prepare', help='copy only pinned local assets and product processors into a new capsule')
    prepare.add_argument('--host-dir', required=True, type=Path)
    prepare.add_argument('--assets-dir', required=True, type=Path)
    prepare.add_argument('--background-assets-dir', type=Path, help='local pinned U2-Net and SAM assets; defaults to --assets-dir')
    prepare.add_argument('--demucs-assets-dir', required=True, type=Path)
    prepare.add_argument('--demucs-wheel-dir', required=True, type=Path)
    prepare.add_argument('--output', required=True, type=Path)
    inspect = sub.add_parser('inspect', help='statically verify a prepared or installed component')
    inspect.add_argument('--host-dir', required=True, type=Path)
    inspect.add_argument('--media-dir', required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'prepare':
            media = prepare_media(args.host_dir, args.assets_dir, args.output, background_assets=args.background_assets_dir,
                                  demucs_assets=args.demucs_assets_dir, wheelhouse=args.demucs_wheel_dir)
        else:
            media = args.media_dir
        print(json.dumps({'status': 'passed', 'media': str(media),
                          'component': inspect_media(media, args.host_dir, required=True)}, indent=2))
    except (OSError, ValueError, KeyError) as error:
        print('PortalMedia: ' + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
