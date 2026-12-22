#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Release a complete deploy_complete.py ZIP, without rebuilding or launching it.

  python3 -B release.py audit INPUT.zip --zip-sha256 HEX --baseline-sha256 HEX
  python3 -B release.py sign INPUT.zip --zip-sha256 HEX --baseline-sha256 HEX \
      --identity 'Developer ID Application: NAME (TEAMID)' --output Signed.zip
  python3 -B release.py notarize Signed.zip --zip-sha256 HEX --baseline-sha256 HEX \
      --keychain-profile PROFILE --output Stapled.zip

Each ZIP requires its sibling .chromium.json and independently trusted hashes.
Audit is offline; signature flags are not trust verification. Only sign uses a
signing identity and secure timestamping. Only notarize uploads the signed ZIP.
Use a private scratch volume (TMPDIR) and new outputs on the release Mac.
"""
import argparse
from collections import Counter
import json
import mmap
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile

from gxtk7_layout import sha
from macho import _slices
from managed_apps import _browser_tree, local_chromium_pins
from verify import APP, load_baseline, verify


BUNDLE = APP + '.app'
DEVELOPER_ID = ('anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists'
                ' and certificate leaf[field.1.2.840.113635.100.6.1.13] exists')
JIT = {'com.apple.security.cs.allow-jit': True}


def unpack(archive, directory):
    # Never let an archive link become a write path. Exclusive creation also
    # rejects duplicate names and aliases on case-insensitive release volumes.
    directory.mkdir()
    links = []
    with zipfile.ZipFile(archive) as source:
        for item in source.infolist():
            parts = item.filename.removesuffix('/').split('/')
            mode = item.external_attr >> 16
            if (parts[0] != BUNDLE or len(parts) > 1 and parts[1] != 'Contents'
                    or any(p in ('', '.', '..') or ':' in p or '\\' in p for p in parts)
                    or item.orig_filename != item.filename or mode & 0o7000
                    or not stat.S_ISLNK(mode) and mode & 0o022):
                raise ValueError('unsafe ZIP member or permissions: ' + item.filename)
            path = directory.joinpath(*parts)
            if stat.S_ISDIR(mode) and item.is_dir() and mode & 0o700 == 0o700:
                path.mkdir()
            elif stat.S_ISREG(mode) and not item.is_dir() and mode & 0o400:
                with source.open(item) as src, path.open('xb') as dest:
                    shutil.copyfileobj(src, dest)
            elif stat.S_ISLNK(mode) and not item.is_dir() and item.file_size <= 4096:
                target = source.read(item).decode('utf-8')
                if os.path.isabs(target):
                    raise ValueError('absolute ZIP link: ' + item.filename)
                links.append((path, target))
                continue
            else:
                raise ValueError('unsupported ZIP member or permissions: ' + item.filename)
            path.chmod(stat.S_IMODE(mode))
    app = directory / BUNDLE
    for path, target in links:
        path.symlink_to(target)
    for path, _ in links:
        if not path.resolve(strict=True).is_relative_to(app / 'Contents'):
            raise ValueError(f'ZIP link leaves Contents: {path}')
    return app


def signature_flags(path):
    """Read the arm64 primary CodeDirectory flags and entitlement slot presence only."""
    with path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        start, size = next((off, n) for arch, off, n in _slices(data) if arch == 'arm64')
        pos = start + 32
        for _ in range(struct.unpack_from('<I', data, start + 16)[0]):
            command, length = struct.unpack_from('<II', data, pos)
            if command == 0x1d:  # LC_CODE_SIGNATURE
                offset, count = struct.unpack_from('<II', data, pos + 8)
                base = start + offset
                if length != 16 or offset + count > size or count < 12:
                    break
                magic, total, entries = struct.unpack_from('>III', data, base)
                if magic != 0xfade0cc0 or total > count or not 1 <= entries <= (total - 12) // 8:
                    break
                slots = dict(struct.unpack_from('>II', data, base + 12 + i * 8) for i in range(entries))
                cd = slots.get(0, total)
                if cd + 16 > total or len(slots) != entries:
                    break
                magic, length, _, flags = struct.unpack_from('>IIII', data, base + cd)
                if magic != 0xfade0c02 or not 16 <= length <= total - cd:
                    break
                return flags, bool({5, 7}.intersection(slots))
            pos += length
        else:
            return None, False
    raise ValueError(f'invalid embedded signature: {path}')


def inspect_package(app, pins):
    result = verify(app, profile='complete', local_pins=pins)
    contents = app / 'Contents'
    host = result['managedHost']
    browser = contents / host['applications']['chromium']
    vendor = contents / host['applications']['computerUse']
    node = contents / host['node']
    targets = {app}
    inventory = Counter()
    jit = {node}
    for name, image in result['machO']['images'].items():
        path = contents / name
        if image['type'] == 'execute' and not path.stat().st_mode & stat.S_IXUSR:
            raise ValueError('missing executable permission: ' + name)
        flags, entitlements = signature_flags(path)
        scope = 'DSH' if path.is_relative_to(vendor) else 'Chromium' if path.is_relative_to(browser) else 'desktop'
        kind = 'unsigned' if flags is None else 'ad-hoc' if flags & 2 else 'non-ad-hoc'
        inventory[scope, kind, bool(flags and flags & 0x10000), entitlements] += 1
        if path.is_relative_to(vendor):
            continue  # Official package inventory and executable digest must not change.
        containers = [p for p in path.parents if p.is_relative_to(app)
                      and p.suffix in ('.app', '.framework', '.bundle', '.xpc')]
        targets.update(containers)
        inner = containers[0]
        if inner.suffix == '.framework':
            main = inner / inner.stem
        else:
            info = plistlib.loads((inner / 'Contents/Info.plist').read_bytes())
            main = inner / 'Contents/MacOS' / info['CFBundleExecutable']
        if main.resolve(strict=True) != path:
            targets.add(path)
        elif inner.is_relative_to(browser) and inner.name.endswith('Renderer).app'):
            jit.add(inner)
    for (scope, kind, runtime, entitlements), count in sorted(inventory.items()):
        print(f'{scope}: {count} arm64 {kind}, hardened={runtime}, entitlement slots={entitlements}')
    return sorted(targets, key=lambda p: (-len(p.parts), str(p))), jit, vendor, browser, host


def run(*command):
    subprocess.run(command, check=True)


def check_code(path, requirement, *, jit=False):
    run('/usr/bin/codesign', '--verify', '--strict', '--all-architectures', '-R', requirement, path)
    details = subprocess.check_output(['/usr/bin/codesign', '-d', '--verbose=4', path], stderr=subprocess.STDOUT)
    if not re.search(rb'(?m)^Timestamp=.+', details) or not re.search(rb'flags=0x[0-9a-f]+\([^)]*\bruntime\b', details):
        raise ValueError(f'missing secure timestamp or hardened runtime: {path}')
    raw = subprocess.check_output(['/usr/bin/codesign', '-d', '--entitlements', '-', path],
                                  stderr=subprocess.DEVNULL)
    if (plistlib.loads(raw) if raw else {}) != (JIT if jit else {}):
        raise ValueError(f'unexpected signing entitlements: {path}')


def sign(app, plan, identity, work):
    targets, jit, vendor, browser, host = plan
    match = re.fullmatch(r'Developer ID Application: .+ \(([A-Z0-9]{10})\)', identity)
    if not match:
        raise ValueError('expected full Developer ID Application name and team ID')
    requirement = DEVELOPER_ID + f' and certificate leaf[subject.OU] = "{match[1]}"'
    check_code(vendor, DEVELOPER_ID)
    policy = work / 'jit.plist'
    policy.write_bytes(plistlib.dumps(JIT))
    for path in targets:
        args = ['--entitlements', policy] if path in jit else []
        run('/usr/bin/codesign', '--force', '--sign', identity, '--timestamp', '--options', 'runtime', *args, path)
        check_code(path, requirement, jit=path in jit)
        if path == browser:
            # Rebind only after the entire browser subtree is sealed, before the outer seal.
            contents = app / 'Contents'
            cache = contents / host['root'] / 'browsers' / ('chromium-' + host['browserRevision'])
            pins = local_chromium_pins(sha(contents / host['browserExecutable']), _browser_tree(cache))
            target = pins['chromiumTargets']['darwin-arm64']
            manifest = contents / host['manifest']
            metadata = json.loads(manifest.read_bytes())
            metadata.update(browserSource=target['url'], browserSha256=target['executableSha256'],
                            browserTreeSha256=target['treeSha256'])
            manifest.write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
            (contents / host['root'] / 'scripts/browser-pins.json').write_text(
                json.dumps(pins, indent=2) + '\n', encoding='utf-8')
    return pins


def release(args):
    if args.action != 'audit' and sys.platform != 'darwin':
        raise ValueError('sign and notarize require macOS')
    if args.archive.suffix != '.zip' or args.archive.is_symlink() or not args.archive.is_file():
        raise ValueError('expected a regular ZIP with the trusted SHA-256')
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        source = args.archive
        if args.action != 'audit':
            source = work / 'input.zip'
            shutil.copyfile(args.archive, source)
        if sha(source) != args.zip_sha256:
            raise ValueError('ZIP SHA-256 mismatch')
        pins = load_baseline(args.archive.with_suffix('.chromium.json'), args.baseline_sha256, work)
        app = unpack(source, work / 'input')
        plan = inspect_package(app, pins)
        if args.action == 'audit':
            print('Static complete-package audit only; trust and notarization NOT checked.')
            return
        output = args.output
        baseline = output.with_suffix('.chromium.json')
        if output.suffix != '.zip' or os.path.lexists(output) or os.path.lexists(baseline):
            raise ValueError('choose an unused ZIP and .chromium.json sibling')
        if args.action == 'sign':
            pins = sign(app, plan, args.identity, work)
        else:
            targets, jit, vendor, _, _ = plan
            for path in [*targets, vendor]:
                check_code(path, DEVELOPER_ID, jit=path in jit)
            run('/usr/bin/codesign', '--verify', '--deep', '--strict', app)
            reply = json.loads(subprocess.check_output([
                '/usr/bin/xcrun', 'notarytool', 'submit', source, '--keychain-profile',
                args.keychain_profile, '--wait', '--output-format', 'json']))
            if reply.get('status') != 'Accepted':
                raise ValueError(f"notarization not accepted: {reply.get('id')} {reply.get('status')}")
            run('/usr/bin/xcrun', 'stapler', 'staple', app)
        with tempfile.TemporaryDirectory(dir=output.parent) as staging:
            archive = Path(staging) / 'release.zip'
            target = Path(staging) / 'release.chromium.json'
            target.write_text(json.dumps(pins['chromiumTargets']['darwin-arm64'], indent=2) + '\n', encoding='utf-8')
            run('/usr/bin/ditto', '-c', '-k', '--norsrc', '--keepParent', app, archive)
            moved = unpack(archive, work / 'relocated')
            verify(moved, profile='complete', local_pins=pins)
            run('/usr/bin/codesign', '--verify', '--deep', '--strict', moved)
            if args.action == 'notarize':
                run('/usr/bin/xcrun', 'stapler', 'validate', moved)
                run('/usr/sbin/spctl', '--assess', '--type', 'execute', moved)
            os.link(target, baseline)
            try:
                os.link(archive, output)
            except OSError:
                baseline.unlink()
                raise
        print('Signed only; NOT notarized.' if args.action == 'sign' else 'Accepted and stapled.')
        print(f'{sha(output)}  {output}\n{sha(baseline)}  {baseline}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest='action', required=True)
    for action in ('audit', 'sign', 'notarize'):
        sub = actions.add_parser(action)
        sub.add_argument('archive', type=Path)
        sub.add_argument('--zip-sha256', required=True)
        sub.add_argument('--baseline-sha256', required=True)
        if action != 'audit':
            sub.add_argument('--output', type=Path, required=True)
            sub.add_argument('--identity' if action == 'sign' else '--keychain-profile', required=True)
    try:
        release(parser.parse_args())
    except (OSError, ValueError, KeyError, RuntimeError, struct.error, zipfile.BadZipFile,
            plistlib.InvalidFileException, subprocess.SubprocessError) as error:
        sys.exit('macOS release: ' + str(error))
