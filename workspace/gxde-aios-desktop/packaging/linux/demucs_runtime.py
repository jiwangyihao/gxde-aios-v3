"""Offline library-only wheel deployment for the pinned Portal Demucs engine."""
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import sysconfig
from urllib.parse import unquote, urlsplit
import zipfile

SOURCE = Path(__file__).resolve().parents[2].parent / 'gxde-aios-plugins/packages/portal/media'
LOCK_FILE = SOURCE / 'demucs-lock.json'
LOCK = json.loads(LOCK_FILE.read_text(encoding='utf-8'))


def digest(path):
    with Path(path).open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def inventory_digest(files):
    return sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def regular(root, name):
    path = root / name
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('Demucs requires an in-tree regular file: ' + str(path))
    return path


def prepare(assets, wheelhouse, output):
    abi = sys.implementation.cache_tag
    if sysconfig.get_platform() != LOCK['platform'] or abi not in LOCK['wheels']:
        raise ValueError('Demucs requires Linux x86_64 CPython 3.13')
    assets, wheelhouse, output = Path(assets), Path(wheelhouse), Path(output)
    model = LOCK['model']
    source = regular(assets, model['name'])
    if source.stat().st_size != model['bytes'] or digest(source) != model['sha256']:
        raise ValueError('Demucs model byte count/SHA-256 mismatch')
    archives = []
    for wheel in LOCK['wheels'][abi]:
        name = unquote(urlsplit(wheel['url']).path.rsplit('/', 1)[-1])
        path = regular(wheelhouse, name)
        if digest(path) != wheel['sha256']:
            raise ValueError('Demucs wheel SHA-256 mismatch: ' + name)
        archives.append(path)
    output.mkdir(mode=0o755)
    python = output / 'python'; python.mkdir(mode=0o755)
    files = {}
    for path in archives:
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                name = PurePosixPath(member.filename)
                if (name.is_absolute() or '..' in name.parts or '\\' in member.filename
                        or stat.S_ISLNK(member.external_attr >> 16) or member.filename in files):
                    raise ValueError('Invalid or duplicate Demucs wheel member: ' + member.filename)
                # These locked wheels place all importable code at their root.
                # Preserve ancillary man pages and dist-info licenses as well; no CLI scripts are installed.
                target = python / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as src, target.open('wb') as dst:
                    shutil.copyfileobj(src, dst)
                target.chmod(0o644)
                files[member.filename] = digest(target)
    if inventory_digest(files) != LOCK['inventorySha256'][abi]:
        raise ValueError('Demucs library inventory mismatch')
    shutil.copyfile(source, output / model['name'])
    (output / model['name']).chmod(0o644)
    for path in python.rglob('*'):
        if path.is_dir():
            path.chmod(0o755)
    record = {'schema': 'gxde.portal-demucs-runtime.v1', 'python': abi, 'platform': LOCK['platform'],
              'lockSha256': digest(LOCK_FILE), 'files': files}
    (output / 'runtime.json').write_text(json.dumps(record, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    (output / 'runtime.json').chmod(0o644)


def expected_files(root):
    root = Path(root)
    record = json.loads(regular(root, 'runtime.json').read_text(encoding='utf-8'))
    abi = record.get('python')
    if (record.get('schema') != 'gxde.portal-demucs-runtime.v1' or abi not in LOCK['wheels']
            or record.get('platform') != LOCK['platform'] or record.get('lockSha256') != digest(LOCK_FILE)
            or inventory_digest(record.get('files', {})) != LOCK['inventorySha256'][abi]):
        raise ValueError('Demucs runtime lock/inventory mismatch')
    expected = {'demucs/python/' + name: sha for name, sha in record['files'].items()}
    expected['demucs/' + LOCK['model']['name']] = LOCK['model']['sha256']
    expected['demucs/runtime.json'] = digest(root / 'runtime.json')
    return expected
