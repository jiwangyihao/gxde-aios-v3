"""F090/F091: server HOST NEW_OUTPUT ROW, or inside ROW in an admitted private role.
The parent owns the actual outer wait and cleanup. No seat or device operations.
"""
import argparse
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HOST = Path('/mnt/host')
CASES = Path('/mnt/cases')
OUT = Path('/mnt/run')
NODE = 'node_modules/node/bin/node'
FILES = ('host.mjs', 'pins.json', 'replay.py', 'install.py', 'index.mjs', 'shared.mjs', 'google.mjs', 'dashscope.mjs', 'vectors.mjs')
PIN_SHA = 'db05b8f1ae428a3134449c559295ee3ee17fdcfccc477c1dbf4e19b572b7bce5'
CHROME = Path('/mnt/browser/chrome')
CHROME_SHA = '045558b2f167db04624e36d952496705418a85d87ff9b5fb55a8c40cc59201ae'
CARDS = Path('/mnt/grounded-cards.mjs')
MIXED = 'F090-F091'
WEB_INPUTS = {
    'node_modules/@deepseek-ai/dsh-client-ui-tool/lib/client.js': 'd4b0ee6d04a583f63e5e701de989b7d1645d17d09a85b43338e4a11748ea23ac',
    'node_modules/@deepseek-ai/dsh-client-ui-chat/lib/client.js': 'b7e645f2461231e8ece31381f026db2df72d058e425eaef19265f215c823d84e',
    'node_modules/@deepseek-ai/dsh-client-ui-conversation/lib/client.js': '9a37949cc76603ea3a965ce4d0d6ca65885de4a9808345c38748e595ac396378',
    'node_modules/@deepseek-ai/dsh-client-ui-trajectory/lib/client.js': '25e7a1b6530a222fed6fe6b07441bcf67c1685eb279ffe687a581074b4b81e61',
    'node_modules/@deepseek-ai/dsh-web-frontend/dist/assets/index-BgUyXZcc.js': 'c7e9821660f7e0f0524cc7cb1a375a5171eebbe68e167b80d290bd2ea391286d',
    'node_modules/playwright/package.json': '36ff5105063fe264930f2a897d7f242396582fcb55b2538353e1fa6b17859294',
    'node_modules/playwright-core/package.json': '82118e484cfd69f7422a3a85129da5d7a61068d4f8e8217800c511baa175d470',
}
DEFAULT_ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'HOME': str(OUT / 'home')}


class Refused(Exception):
    pass


def need(ok, reason):
    if not ok:
        raise Refused(reason)


def save(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def pins(row):
    raw = (HERE / 'pins.json').read_bytes()
    need(hashlib.sha256(raw).hexdigest() == PIN_SHA, 'wrong-pin-set')
    frozen = json.loads(raw)
    if row == MIXED:
        # A directly installed ordinary Host, not the older archived bundle.
        frozen.update(product='6a86cb603d0ed6f033b000c2e803439c8ac40c0b',
                      scenario='c6ae4791bda5d115896311bd6e6bdb6a65c2141c', archiveSha256=None)
        frozen['files'].update({
            'gxde-host-runtime.json': '17f59c18a99243e6f5565fa29fc09265b40064872b4419000a74537a9f7d5960',
            'packages/workspace/dist/accounts.js': '087c814322388aa4df975460cef12f5794c8c6489261cea33f89c8c2823bab9c',
            'packages/workspace/dist/token-plan-capacity.js': '43982c5e614f9912e18c98eb6b452cc82cfe43a6a015ca71d85503f8677bcc93',
            'packages/workspace/dist/index.js': 'b8d5c4072f21a380bd198ac5425d3bd8478ff1b468eae7f04ee0ce67ef9a9f15',
            'packages/workspace/package.json': '9ab449ed6e1c3b0573db9d9370a04ed873eb1dc0b1bd8c29239f001dab80fdaf',
            'node_modules/@deepseek-ai/dsh-client-connection/lib/client.browser.js': 'de753beed29e72e8613807ace62cd66db4407631119960f6ff865f551ff83d4f',
        })
    return frozen


def admit(frozen, row):
    cases = CASES / row
    need(HERE == cases and {p.name for p in HERE.iterdir()} == set(FILES)
         and all(stat.S_ISREG((HERE / n).lstat().st_mode) for n in FILES), 'case-members')
    need(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000, 'private-identity')
    home = OUT / 'home'
    env = {**DEFAULT_ENV, 'W9_PRODUCT_SHA': frozen['product'], 'W9_MATRIX_SHA': frozen['scenario']}
    namespaces = {kind: os.readlink('/proc/self/ns/' + kind) for kind in ('pid', 'net', 'mnt')}
    for kind, current in namespaces.items():
        key = 'W9_OUTER_' + kind.upper()
        env[key] = os.environ.get(key, '')
        need(re.fullmatch(kind + r':\[[1-9][0-9]*\]', env[key]) and env[key] != current
             and os.readlink('/proc/1/ns/' + kind) == current, 'unproven-' + kind)
    need(os.environ.get('PWD', str(home)) == str(home) and set(os.environ) <= set(env) | {'PWD'}
         and all(os.environ.get(k) == v for k, v in env.items()), 'unexpected-environment')
    need(Path.cwd() == home and set(os.listdir(OUT)) == {'home'} and not os.listdir(home), 'used-home')
    for directory in (OUT, home):
        info = directory.lstat()
        need(stat.S_ISDIR(info.st_mode) and info.st_uid == 1000 and stat.S_IMODE(info.st_mode) == 0o700,
             'not-private')
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    need(status['NoNewPrivs'].strip() == '1' and all(int(status['Cap'+k], 16) == 0
         for k in ('Inh', 'Prm', 'Eff', 'Bnd', 'Amb')), 'process-privileges')
    need(not any(os.isatty(fd) or stat.S_ISSOCK(os.fstat(fd).st_mode) for fd in (0, 1, 2)), 'stdio')
    need([n for _, n in socket.if_nameindex()] == ['lo'] and len(Path('/proc/net/route').read_text().splitlines()) == 1
         and all(line.split()[-1] == 'lo' for line in Path('/proc/net/ipv6_route').read_text().splitlines()), 'network')
    mounts = {}
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        guard, volume = line.split(' - ', 1)
        fields = guard.split()
        need(not any(v.startswith('shared:') for v in fields[6:]), 'shared-mount')
        mounts[Path(fields[4])] = (fields[5].split(','), volume.split()[0])
    for path in (Path('/usr'), HOST, cases):
        need(path in mounts and all('ro' in v[0] for m, v in mounts.items() if m.is_relative_to(path)), 'input-mount')
    need(OUT in mounts and 'rw' in mounts[OUT][0] and mounts[Path('/proc')][1] == 'proc'
         and all(mounts[Path(p)][1] == 'tmpfs' for p in ('/tmp', '/run'))
         and not any(str(m).startswith(('/tmp/', '/run/')) for m in mounts), 'private-mounts')
    for name, expected in frozen['files'].items():
        path = HOST / name
        need(path.resolve(strict=True) == path and path.is_file() and digest(path) == expected, 'wrong-host:' + name)
    return namespaces


def run_host(home, phase):
    env = {**DEFAULT_ENV, 'HOME': home, 'USERPROFILE': home, 'TZ': 'UTC', 'CI': 'true',
           'CHOKIDAR_USEPOLLING': 'true', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:abstract=grounded-no-system',
           'DBUS_SESSION_BUS_ADDRESS': 'unix:abstract=grounded-no-session'}
    for key, name in {'DSH_HOME': 'dsh', 'DSH_AGENTS_HOME': 'agents', 'XDG_STATE_HOME': 'state',
                      'XDG_CONFIG_HOME': 'config', 'XDG_DATA_HOME': 'data', 'XDG_RUNTIME_DIR': 'runtime',
                      'XDG_CACHE_HOME': 'cache', 'TMPDIR': 'tmp'}.items():
        env[key] = str(Path(home) / name)
    with subprocess.Popen([str(HOST / NODE), str(HERE / 'host.mjs'), phase], cwd=home, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, start_new_session=True) as child:
        try:
            return child.wait(timeout=36)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            return 124


def inside(frozen, row, paired, turns, batch, counts):
    cards = row == MIXED or turns or batch or counts
    if cards:
        need(all(os.statvfs(p).f_flag & os.ST_RDONLY for p in (CARDS, CHROME.parent))
             and digest(CHROME) == CHROME_SHA, 'wrong-browser')
        frozen['files'].update(WEB_INPUTS)
    namespaces = admit(frozen, row)
    spec = importlib.util.spec_from_file_location('grounded_install', HERE / 'install.py')
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    patch = installer.install(HOST, Path('/tmp/grounded'))
    for name in installer.FILES:
        need(digest(patch.parent / name) == digest(HERE / name), 'installed-byte-mismatch')
    with tempfile.TemporaryDirectory(prefix='grounded-', dir='/tmp') as home:
        proof = {'schema': 'grounded-search-v1', 'row': row, 'registrationSha256': digest(patch), 'product': frozen['product'], 'scenario': frozen['scenario'],
                 'expectedArchiveSha256': frozen['archiveSha256'], 'installed': frozen['files'],
                 'inputSha256': {n: digest(HERE / n) for n in FILES}, 'uid': os.getuid(),
                 'namespaces': namespaces, 'home': home, 'interfaces': ['lo'], 'deviceVerdict': None}
        if paired:
            proof['paired'] = True
        if cards:
            if counts:
                proof['dashCounts'] = counts
            elif turns or batch:
                proof['googleBatch' if batch else 'googleTurns'] = batch or turns
            proof['browserSha256'] = CHROME_SHA
            proof['inputSha256'][CARDS.name] = digest(CARDS)
        save(OUT / 'boundary.json', proof)
        reports = {}
        for phase in ('hot', 'cold'):
            rc = run_host(home, phase)
            save(OUT / (phase + '.exit'), rc)
            if rc:
                break
            report = json.loads((OUT / (phase + '.json')).read_bytes())
            need(report['row'] == row and report['phase'] == phase and report['status'] == 'PASS' and report['disposed']
                 and report['boundarySha256'] == digest(OUT / 'boundary.json')
                 and report['blocked'] == report['invalidRequests'] == 0, 'incomplete-' + phase)
            reports[phase] = report
        save(OUT / 'native.exit', rc)
        if rc == 0:
            hot, cold = reports['hot'], reports['cold']
            need(hot['pid'] != cold['pid'] and hot['sessionId'] == cold['sessionId']
                 and hot['history'] == cold['history'] and not cold['wire'], 'cold-replay')
            provider = 'google' if row == 'F090' else 'dashscope'
            if cards:
                if row == MIXED or counts:
                    targets = ['google'] * 3 + ['dashscope'] * 2 + ['api'] if row == MIXED else ['dashscope', 'api']
                    calls = len(targets)
                    expected = [peer for target in targets for peer in ('model', target, 'model')]
                    need(hot['web']['turnCounts'] == cold['web']['turnCounts'] == [1] * calls, 'wrong-tool-count')
                    if row == MIXED:
                        need([r['searchCount'] for r in hot['history']['records']] == [None, None, None, 3, None, None],
                             'wrong-search-count')
                else:
                    calls = 1 if batch else 2
                    expected = ['model', 'google', 'google', 'model'] if batch else ['model', 'google', 'model'] * 2
                need([r['receiver'] for r in hot['wire']] == expected
                     and hot['liveToolResults'] == calls and cold['liveToolResults'] == 0, 'wrong-dispatch')
                need(hot['web']['cards'] == cold['web']['cards'] and len(hot['web']['cards']) == calls
                     and hot['webExit'] == cold['webExit'] == 0, 'wrong-turn-display')
            else:
                need([item['receiver'] for item in hot['wire']] == ['model', provider, 'model']
                     and hot['history']['searchCount'] == (2 if paired else 1) and hot['history']['toolCalls'] == 1
                     and hot['history']['replySha256'] == hot['wire'][-1]['replySha256'], 'wrong-dispatch')
            save(OUT / 'observations.json', {'schema': 'grounded-session-search-v1', 'row': row, 'status': 'PASS',
                 'boundarySha256': digest(OUT / 'boundary.json'), 'deviceVerdict': None,
                 'results': {k: digest(OUT / (k + '.json')) for k in reports}})
    code = rc if rc >= 0 else 128 - rc
    save(OUT / 'role.exit', code)
    return code


def server(frozen, host, output, row, paired, turns, batch, counts, chromium):
    cases = CASES / row
    host, output = Path(host).resolve(strict=True), Path(output).resolve()
    need(not output.is_relative_to(host) and not output.is_relative_to(HERE), 'output-inside-input')
    output.mkdir(mode=0o700)
    (output / 'home').mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='grounded-stage-') as temp:
        scratch = Path(temp)
        pw, group = scratch / 'passwd', scratch / 'group'
        pw.write_text('qa:x:1000:1000::/mnt/run/home:/bin/sh\n')
        group.write_text('qa:x:1000:\n')
        cmd = ['/usr/bin/timeout', '-k', '3s', '120s', '/usr/bin/bwrap', '--unshare-all', '--unshare-user',
               '--new-session', '--die-with-parent', '--clearenv', '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL',
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
               '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run',
               '--dir', '/etc', '--ro-bind', str(pw), '/etc/passwd', '--ro-bind', str(group), '/etc/group',
               '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind', str(host), str(HOST),
               '--ro-bind', str(HERE), str(cases), '--bind', str(output), str(OUT), '--chdir', DEFAULT_ENV['HOME']]
        if row == MIXED or turns or batch or counts:
            browser = Path(chromium).resolve(strict=True)
            need(browser.name == CHROME.name and not output.is_relative_to(browser.parent), 'browser-path')
            cmd.extend(['--ro-bind', str(browser.parent), str(CHROME.parent), '--tmpfs', '/dev/shm',
                        '--ro-bind-try', '/etc/fonts', '/etc/fonts',
                        '--ro-bind', str(HERE.parent / CARDS.name), str(CARDS)])
        env = {**DEFAULT_ENV, 'W9_PRODUCT_SHA': frozen['product'], 'W9_MATRIX_SHA': frozen['scenario'],
               **{'W9_OUTER_' + k.upper(): os.readlink('/proc/self/ns/' + k) for k in ('net', 'pid', 'mnt')}}
        for k, v in env.items():
            cmd.extend(['--setenv', k, v])
        cmd.extend(['--', '/usr/bin/setpriv', '--no-new-privs', '/usr/bin/python3', '-IB', str(cases / 'replay.py'), 'inside', row])
        if paired:
            cmd.append('--paired')
        if turns or batch:
            cmd.extend(['--batch' if batch else '--turns', batch or turns])
        if counts:
            cmd.extend(['--counts', counts])
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env={'PATH': '/usr/bin:/bin'})
    rc = result.returncode
    if result.stderr:
        sys.stderr.buffer.write(result.stderr)
    save(output / 'outer.exit', rc)
    return rc


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    outer = commands.add_parser('server')
    outer.add_argument('host')
    outer.add_argument('output')
    outer.add_argument('--chromium', help='Pinned Chromium for F090-F091, --turns, --batch or --counts')
    for cmd in (outer, commands.add_parser('inside')):
        cmd.add_argument('row', choices=('F090', 'F091', MIXED))
        scenario = cmd.add_mutually_exclusive_group()
        scenario.add_argument('--paired', action='store_true', help='F091: two completed search IDs, one repeated in final output')
        scenario.add_argument('--turns', choices=('overlap', 'missing'), help='F090: two turns in one session')
        scenario.add_argument('--batch', choices=('overlap', 'missing'), help='F090: two queries in one web_search')
        scenario.add_argument('--counts', choices=('reported', 'unreported', 'unattributed'),
                              help='F091: DashScope followed by explicit external search in the same session')
    args = parser.parse_args()
    if args.paired and args.row != 'F091':
        parser.error('--paired requires F091')
    if args.counts and args.row != 'F091':
        parser.error('--counts requires F091')
    if (args.turns or args.batch) and args.row != 'F090':
        parser.error('--turns and --batch require F090')
    if args.command == 'server' and bool(args.chromium) != bool(args.row == MIXED or args.turns or args.batch or args.counts):
        parser.error('supply --chromium with F090-F091, --turns, --batch or --counts')
    try:
        frozen = pins(args.row)
        if args.command == 'inside':
            return inside(frozen, args.row, args.paired, args.turns, args.batch, args.counts)
        return server(frozen, args.host, args.output, args.row, args.paired, args.turns, args.batch, args.counts, args.chromium)
    except (Refused, OSError, ValueError, KeyError, TypeError) as exc:
        print('GROUNDED_REFUSED', str(exc) if isinstance(exc, Refused) else type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
