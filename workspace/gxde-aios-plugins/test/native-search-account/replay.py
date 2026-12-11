"""F092 stock Host replay. `server HOST NEW_OUTPUT [alpha|beta]` creates isolation.
`inside [alpha|beta]` is for an already admitted headless executor; it never creates a namespace or acquires a seat.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HOST = Path('/mnt/host')
OUT = Path('/mnt/run')
NODE = 'node_modules/node/bin/node'
BASE = '59d08f21001601a06dbe73b4765af09e9245c195'
RUNTIME = '716ea878cbe3cd181a4208de9a329336c2c5e5f6'
HOST_ARCHIVE = '3a27713730ab9e4df4d32dfeaf8b11e14725a74051bdf5929899b06d4f1998a4'
PINS = {
    NODE: '16143bdaa79716e871d3d9b2f50ce680bca293eba7f0c3fc1d004ed2258fc839',
    'gxde-host-runtime.json': '7ddb107325ae52ac034ed3999f8aff8f729255d0dfb66816991130e1e4344b30',
    'scripts/start-host.mjs': 'debcfb8ceef62c7678a630793c9009486875a4261bff625e8a5e38fe3cd3c517',
    'scripts/local-profile.mjs': '2b6f8c67c93e35dfb17e91027af87e94e9d71e257dc00acf711ae50ce135638d',
    'node_modules/@deepseek-ai/dsh-web-search-deepseek/lib/index.js': '6bde60f4f8a8bf807d588ae3630d7374358a417b241887716fda9deb67b79ea4',
    'node_modules/@deepseek-ai/dsh-web-deepseek-api/lib/index.js': 'd0ff968faef9e949c2949da29a2eaf8c35a5ef46555e18204b5d1afb2d4ec5b6',
    'node_modules/@deepseek-ai/dsh-tool-web/lib/index.js': '129af8e6bf485d47d3f5f562877b5c266fd57f1a5cc14bfebacc2780b2837d46',
    'node_modules/@deepseek-ai/dsh-llm-pi-ai/lib/index.js': '16ae96fd3db4250e828ad5ffd7337cbb5f97b6da3133d9f4ceebd4f38a5fcf2b',
    'node_modules/@earendil-works/pi-ai/dist/api/openai-completions.js': '07ebd61617b426528fb671b776cea67410828615fc95bd82898996411ffe4792',
    'node_modules/@deepseek-ai/dsh-agent/lib/index.js': '8673b5cfadfbb6e6ce0bcb341d0ea2877adc2986eab1c2b6c8baf32726534c92',
    'node_modules/@deepseek-ai/dsh-api-session-controller/lib/index.js': '0602dd38f787d733d857c85f0a87ef299c92423fe0bbf3837de53f6b8235b5c9',
    'node_modules/@deepseek-ai/dsh-agent-default-model/lib/index.js': '3685a0d4665007cfd377f6555a2a0eeea061cd9e7eb87102430771858ac0bbcb',
    'node_modules/@deepseek-ai/dsh-session-persistence-jsonl/lib/index.js': '69efef5f84dddf947032bc1425067878fa610416c8885acde2ded9b01230c9b7',
}


class Refused(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, indent=2)
        stream.write('\n')


def admit():
    require(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 1000, 'private-nonroot-identity')
    require(os.environ.get('W9_PRODUCT_SHA') == RUNTIME and os.environ.get('W9_MATRIX_SHA') == BASE, 'unbound-runtime-or-baseline')
    home = OUT / 'home'
    require(Path.cwd() == home and os.environ.get('HOME') == str(home), 'outer-private-home')
    for path in (OUT, home):
        st = path.stat()
        require(path.resolve(strict=True) == path and path.is_dir() and st.st_uid == os.getuid() and (st.st_mode & 0o777) == 0o700, 'unsafe-result-directory')
    require(not list(home.iterdir()) and {p.name for p in OUT.iterdir()} <= {'home', 'native.private.log', 'launcher.log'}, 'used-evidence-or-profile')
    require(not any(os.getenv(k) for k in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'SSH_AUTH_SOCK', 'LD_PRELOAD', 'NODE_OPTIONS', 'DSH_WEB_SEARCH_PROVIDER')) and not any(k.lower().endswith(('_proxy', '_api_key', '_access_token')) for k in os.environ), 'ambient-inputs')
    ns = {k: os.readlink('/proc/self/ns/' + k) for k in ('net', 'pid', 'mnt')}
    for k, inner in ns.items():
        outer = os.environ.get('W9_OUTER_' + k.upper(), '')
        require(outer.startswith(k + ':[') and outer.endswith(']') and outer[len(k)+2:-1].isdigit() and outer != inner, 'unproven-' + k)
    require(os.readlink('/proc/1/ns/pid') == ns['pid'], 'wrong-proc-namespace')
    require({n for _, n in socket.if_nameindex()} == {'lo'} and len(Path('/proc/net/route').read_text().splitlines()) == 1 and all(line.split()[-1] == 'lo' for line in Path('/proc/net/ipv6_route').read_text().splitlines()), 'not-loopback-only')
    flags = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
    require(flags['NoNewPrivs'].strip() == '1' and all(int(flags['Cap'+k], 16) == 0 for k in ('Inh', 'Prm', 'Eff', 'Bnd', 'Amb')), 'process-privileges')
    mounts = {}
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        guard, volume = line.split(' - ', 1)
        fields = guard.split()
        mounts[Path(fields[4])] = (set(fields[5].split(',')), volume.split()[0])
    def mount(path):
        return mounts[max((m for m in mounts if path.is_relative_to(m)), key=lambda m: len(m.parts))]
    require(HERE.is_relative_to('/mnt/cases') and all('ro' in mount(p)[0] and all('ro' in v[0] for m, v in mounts.items() if m.is_relative_to(p)) for p in (HERE, HOST, Path('/usr'))), 'inputs-not-read-only')
    require(OUT in mounts and 'rw' in mounts[OUT][0] and all(mounts.get(Path(p), (None, None))[1] == 'tmpfs' for p in ('/tmp', '/run')) and not any(str(m).startswith(('/tmp/', '/run/')) for m in mounts), 'shared-scratch-or-services')
    for name, expected in PINS.items():
        path = HOST / name
        require(path.resolve(strict=True).is_relative_to(HOST) and digest(path) == expected, 'installed-byte-mismatch')
    return ns


def inside(selected):
    ns = admit()  # No profile writes, Host startup, listeners or children before this point.
    with tempfile.TemporaryDirectory(prefix='f092-home-', dir='/tmp') as directory:
        home = Path(directory)
        dirs = {'DSH_HOME':'dsh', 'DSH_AGENTS_HOME':'agents', 'XDG_RUNTIME_DIR':'runtime', 'XDG_CACHE_HOME':'cache', 'XDG_CONFIG_HOME':'config', 'XDG_DATA_HOME':'data', 'XDG_STATE_HOME':'state', 'TMPDIR':'tmp'}
        for name in (*dirs.values(), 'workspace'):
            (home / name).mkdir(mode=0o700)
        proof = OUT / 'f092-boundary.json'
        save(proof, {'schema':'f092-isolated-headless-v1', 'isolated':True, 'privateHome':str(home), 'uid':os.getuid(), 'selected':selected,
                     'namespaces':ns, 'interfaces':['lo'], 'sourceBaseline':BASE, 'runtimeSource':RUNTIME, 'expectedHostArchiveSha256':HOST_ARCHIVE,
                     'installed':PINS, 'inputSha256':{name:digest(HERE/name) for name in ('replay.py','run.mjs','host.mjs')}, 'deviceVerdict':None})
        env = {'HOME':str(home), 'USERPROFILE':str(home), 'PATH':'/mnt/host/node_modules/node/bin:/usr/bin:/bin', 'LANG':'C.UTF-8', 'LC_ALL':'C.UTF-8', 'TZ':'UTC',
               'F092_BOUNDARY':str(proof), 'DSH_PERMISSION_MODE':'read-only', 'DSH_TELEMETRY_DISABLED':'1', 'OTEL_SDK_DISABLED':'true', 'NO_COLOR':'1',
               **{k:str(home/v) for k,v in dirs.items()}}
        with subprocess.Popen([str(HOST/NODE), str(HERE/'run.mjs'), selected], cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, start_new_session=True) as driver:
            try:
                rc = driver.wait(timeout=78)
            except subprocess.TimeoutExpired:
                os.killpg(driver.pid, signal.SIGKILL)
                driver.wait()
                rc = 124
        save(OUT/'native.exit', rc)
        if not rc:
            value = json.loads((OUT/'observations.json').read_bytes())
            require(value.get('status') == 'PASS' and value['hot']['phase'] == 'hot' and value['cold']['phase'] == 'cold' and value['hot']['sessionId'] == value['cold']['sessionId'] and isinstance(value.get('wire'), dict), 'incomplete-native-evidence')
    save(OUT/'replay.exit', rc if rc >= 0 else 128-rc)
    return rc if rc >= 0 else 128-rc


def server(host, out, selected):
    host, out = Path(host).resolve(strict=True), Path(out).resolve()
    require(not out.is_relative_to(host) and not out.is_relative_to(HERE), 'output-inside-input')
    out.mkdir(mode=0o700)
    (out/'home').mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='f092-account-db-') as scratch:
        pw, group = Path(scratch)/'passwd', Path(scratch)/'group'
        pw.write_text('qa:x:1000:1000::/mnt/run/home:/bin/sh\n'); group.write_text('qa:x:1000:\n')
        cmd = ['/usr/bin/timeout','-k','4s','90s','/usr/bin/bwrap','--unshare-all','--unshare-user','--new-session','--die-with-parent','--clearenv','--uid','1000','--gid','1000','--cap-drop','ALL',
               '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64', '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/run','--dir','/etc',
               '--ro-bind',str(pw),'/etc/passwd','--ro-bind',str(group),'/etc/group','--ro-bind-try','/etc/ld.so.cache','/etc/ld.so.cache','--ro-bind',str(host),str(HOST),'--ro-bind',str(HERE),'/mnt/cases',
               '--bind',str(out),str(OUT),'--chdir','/mnt/run/home','--setenv','HOME','/mnt/run/home','--setenv','PATH','/usr/bin:/bin','--setenv','W9_PRODUCT_SHA',RUNTIME,'--setenv','W9_MATRIX_SHA',BASE]
        for k in ('net','pid','mnt'):
            cmd += ['--setenv','W9_OUTER_'+k.upper(),os.readlink('/proc/self/ns/'+k)]
        cmd += ['--','/usr/bin/setpriv','--no-new-privs','/usr/bin/python3','-IB','/mnt/cases/replay.py','inside',selected]
        rc = subprocess.run(cmd, env={'PATH':'/usr/bin:/bin'}, stdin=subprocess.DEVNULL).returncode
    save(out/'outer.exit', rc)
    return rc


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='command', required=True)
    outer = modes.add_parser('server');outer.add_argument('host');outer.add_argument('output')
    for mode in (outer, modes.add_parser('inside')):
        mode.add_argument('selected', choices=('alpha','beta'), nargs='?', default='beta')
    args = parser.parse_args()
    try:
        return inside(args.selected) if args.command == 'inside' else server(args.host,args.output,args.selected)
    except (Refused, OSError, ValueError, KeyError) as e:
        print('F092 refused:', str(e) if isinstance(e, Refused) else type(e).__name__, file=sys.stderr)
        return 2

if __name__ == '__main__':
    raise SystemExit(main())
