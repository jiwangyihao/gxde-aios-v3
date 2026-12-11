"""Pack or install the optional official native search providers; never edit the Host/profile."""
import argparse
import base64
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
from urllib.request import urlopen


HERE = Path(__file__).resolve().parent
PROVIDERS = ('exa', 'perplexity')
HOST_PACKAGES = {'@deepseek-ai/cordis': '4.1.0', '@deepseek-ai/schemastery': '3.19.0',
                 '@deepseek-ai/dsh-web': '0.2.2-rc.1', '@deepseek-ai/dsh-launch-environment': '0.2.2-rc.1'}
REPLAY_FILES = ('release.py', 'README.md', 'run.sh', 'installed-search.mjs', 'exa/cases.mjs',
                'stage-result.mjs', 'check-exit.py', 'perplexity/fixtures.json', 'cited-sources.mjs')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()


def upstream(archives):
    for vendor in PROVIDERS:
        pin = json.loads((HERE / vendor / 'release.json').read_bytes())
        name = f'dsh-web-search-{vendor}'
        filename = f'{name}-{pin["version"]}.tgz'
        require(pin['name'] == '@deepseek-ai/' + name and pin['version'] == '0.2.2-rc.1'
                and pin['tarball'] == f'https://registry.npmjs.org/@deepseek-ai/{name}/-/{filename}', 'Unexpected release identity')
        if archives is None:
            with urlopen(pin['tarball'], timeout=20) as response:
                data = response.read()
        else:
            data = (archives / filename).read_bytes()
        sri = 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode('ascii')
        require(sri == pin['integrity'], f'{filename}: npm integrity mismatch')
        yield vendor, filename, pin, data


def read_patch(path, pin):
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == pin['sha256'], 'Distribution patch mismatch')
    return data


def pack(output, archives):
    files = {p: (HERE / p).read_bytes() for p in REPLAY_FILES}
    for vendor, filename, pin, data in upstream(archives):
        files['tarballs/' + filename] = data
        if delta := pin.get('distributionPatch'):
            path = f'{vendor}/{delta["file"]}'
            files[path] = read_patch(HERE / path, delta)
        for name in ('release.json', 'LICENSE'):
            files[f'{vendor}/{name}'] = (HERE / vendor / name).read_bytes()
    with output.open('xb') as stream, gzip.GzipFile(fileobj=stream, mode='wb', filename='', mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode='w', format=tarfile.USTAR_FORMAT) as archive:
            for name, data in sorted(files.items()):
                entry = tarfile.TarInfo('vendor-search/' + name)
                entry.size, entry.mode = len(data), 0o755 if name == 'run.sh' else 0o644
                archive.addfile(entry, io.BytesIO(data))
    return {'file': str(output), 'sha256': hashlib.sha256(output.read_bytes()).hexdigest()}


def install(host, target, archives):
    host, target = host.resolve(strict=True), target.resolve()
    require(not target.is_relative_to(host), 'Use a new add-on directory outside the managed Host')
    manifest = json.loads((host / 'gxde-host-runtime.json').read_bytes())
    require(manifest['schemaVersion'] == 1 and manifest['versions']['@deepseek-ai/dsh'] == '0.2.2-rc.1', 'Incompatible managed Host')
    peers = {}
    for name, version in HOST_PACKAGES.items():
        directory = (host / 'node_modules' / name).resolve(strict=True)
        package = json.loads((directory / 'package.json').read_bytes())
        require(directory.is_relative_to(host) and (package['name'], package['version']) == (name, version), f'Incompatible Host package: {name}')
        peers[name] = directory
    require((host / manifest['entry']).is_file() and (host / manifest['node']).is_file(), 'Missing installed launcher or Node')
    releases = list(upstream(archives))
    # mkdir is exclusive; cleanup below only ever removes the new directory this invocation created.
    target.mkdir(mode=0o700)
    try:
        for name, directory in peers.items():
            link = target / 'node_modules' / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(directory, target_is_directory=True)
        entries = []
        for vendor, _, pin, data in releases:
            vendor_dir = target / vendor
            with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
                members = tar.getmembers()
                require(all(m.isfile() and m.name.startswith('package/') and '..' not in Path(m.name).parts for m in members), 'Unexpected npm archive layout')
                tar.extractall(vendor_dir, members=members, filter='data')
            package = vendor_dir / 'package'
            entry = package / 'lib/index.js'
            require(hashlib.sha256(entry.read_bytes()).hexdigest() == pin['entrySha256'] and
                    hashlib.sha256((package / 'LICENSE').read_bytes()).hexdigest() == pin['licenseSha256'], 'Published code/notice mismatch')
            if delta := pin.get('distributionPatch'):
                patch = read_patch(HERE / vendor / delta['file'], delta)
                # Apply only inside this new add-on; the npm archive, shared peers and Host stay immutable.
                subprocess.run(['patch', '--batch', '--forward', '--fuzz=0', '--no-backup-if-mismatch', str(entry)],
                               input=patch, check=True, stdout=subprocess.DEVNULL)
                require(hashlib.sha256(entry.read_bytes()).hexdigest() == delta['installedEntrySha256'],
                        'Patched entry mismatch')
            row = {'id': 'web-search-' + vendor, 'name': str(entry)}
            entries.append(row)
            (target / (vendor + '.patch.json')).write_bytes(encode([{'insert': [row]}]))
        (target / 'both.patch.json').write_bytes(encode([{'insert': entries}]))
    except BaseException:
        shutil.rmtree(target)
        raise
    return {'directory': str(target), 'registrationOverlays': ['exa.patch.json', 'perplexity.patch.json', 'both.patch.json']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    build = commands.add_parser('pack', help='Make a deterministic kit; --archives uses local fixed tarballs instead of npm HTTPS')
    build.add_argument('output', type=Path)
    build.add_argument('--archives', type=Path)
    setup = commands.add_parser('install', help='Install offline from the kit; no dependency installation, key or settings writes')
    setup.add_argument('host', type=Path)
    setup.add_argument('target', type=Path)
    setup.add_argument('--archives', type=Path, default=HERE / 'tarballs')
    args = parser.parse_args()
    print(json.dumps(pack(args.output, args.archives) if args.action == 'pack' else install(args.host, args.target, args.archives)))
