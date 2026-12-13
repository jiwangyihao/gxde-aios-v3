"""Private registry witness. Only the installed pair case requests fixed owned read-only tools."""

import ctypes
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import select
import socket
import stat
import struct
import time
import uuid


_TOOL = 'mcp__f115_note__public_note'
_prepared = {}
_pins = {}


def _require(value, message):
    if not value:
        raise AssertionError('F115: ' + message)


def _private_dir(path):
    _require(path.is_absolute() and path.resolve(strict=True) == path, 'non-canonical private directory')
    info = path.lstat()
    _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
             and info.st_mode & 0o077 == 0, 'directory is not privately owned')


def _sha256(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _process(pid):
    fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
    return int(fields[1]), fields[19]


def prepare(root: Path, dsh_home: Path, *, node: Path, cli: Path, entry: Path, paired=False, model=None) -> dict[str, str]:
    """Prepare only the official home overlay, before Qt or its host is started.

    The caller owns unshare, private X11/dbus, and the Qt process. Capture
    F115_OUTER_NET/PID before unshare; call here inside the new namespaces.
    Use the runtime paths selected by the launcher; merge the returned private
    environment before starting Qt with cwd=root. No host is run here.
    """
    root, dsh_home = Path(root), Path(dsh_home)
    _private_dir(root)
    _private_dir(dsh_home)
    _require(root != dsh_home and dsh_home.is_relative_to(root), 'DSH home is outside the private root')
    _require(root not in _prepared and not any(dsh_home.iterdir()), 'DSH home is not fresh')
    socket_path = root / 'f115-registry.sock'
    _require(len(os.fsencode(socket_path)) < 104, 'private root is too long for the observer socket')
    _require(not socket_path.exists() and not (root / 'f115-host-exit.json').exists(), 'witness root is not fresh')
    namespaces, outer = {}, {}
    for kind in ('net', 'pid'):
        namespaces[kind] = os.readlink(f'/proc/self/ns/{kind}')
        outer[kind] = os.environ.get('F115_OUTER_' + kind.upper(), '')
        _require(outer[kind].startswith(kind + ':[') and outer[kind] != namespaces[kind],
                 kind + ' namespace is not isolated')
    # Use the exact runtime selected for this case, not a site-specific installation.
    from ui_output import ARG_MARK, COMMAND_MARK
    sample_command = root / COMMAND_MARK
    _require(sample_command.is_symlink() and sample_command.resolve(strict=True) == node.resolve(strict=True),
             'public sample command is not the selected node')
    _require(node.is_absolute() and cli.is_absolute(), 'stock runtime paths must be absolute')
    package = json.loads((cli.parent.parent / 'package.json').read_text())
    _require(package['version'] == '0.2.2-rc.1', 'unexpected stock CLI version')
    _require(not (paired or model) or entry != cli, 'paired case requires the installed managed Host')
    _require(not (paired and model), 'chat must not load the direct dispatcher')
    observer = Path(__file__).resolve().with_name('observer.mjs')
    sample = observer.with_name('readonly.mjs')
    config = {
        'root': str(root), 'dshHome': str(dsh_home), 'socket': str(socket_path),
        'uid': os.getuid(), 'ownerPid': os.getpid(),
        'namespaces': namespaces, 'outer': outer,
        'nodeEntry': str(node), 'node': str(node.resolve(strict=True)),
        'sampleCommandHash': hashlib.sha256(os.fsencode(sample_command)).hexdigest(),
        'sampleArgumentHash': hashlib.sha256(os.fsencode(ARG_MARK)).hexdigest(),
        'cli': str(entry), 'observer': str(observer), 'sample': str(sample),
        'preloaded': entry == cli,
        'paired': paired,
        'chat': model is not None,
    }
    _require(os.access(config['node'], os.X_OK), 'stock Node is not executable')
    config['hashes'] = {key: _sha256(config[key]) for key in ('node', 'cli', 'observer', 'sample')}
    # Keep the stock HMR and client-HMR entries. Only unrelated providers,
    # telemetry, git/workspace observers and OS launchers are disabled.
    disabled = (
        'session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'llm-pi-ai',
        'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http',
        'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
        'workspace-changes', 'tool-working-directory', 'directory-picker',
        'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis',
    )
    patches = [{'id': entry, 'disabled': True} for entry in disabled if not (model and entry == 'llm-pi-ai')]
    if model:
        patches.extend(model.patches)
    patches += [
        # Qt consumes the real authenticated ready line privately. Suppressing
        # it would prevent the shipping OwnedEngine from connecting.
        {'id': 'web-runtime', 'config': {'openBrowser': False, 'printUrl': True, 'surfaceContext': False}},
        {'id': 'session-controller', 'config': {'nativeOpen': False}},
        {'insert': [{'id': 'f115-registry-observer', 'name': observer.as_uri()}]},
    ]
    overlay = dsh_home / 'cordis.patch.yml'
    fd = os.open(overlay, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(patches, stream, separators=(',', ':'))
        stream.write('\n')
    env = {
        'HOME': str(root), 'DSH_HOME': str(dsh_home),
        'F115_WITNESS': json.dumps(config, separators=(',', ':')),
        # The public handshake must come from the MCP row, not inheritance.
        'F115_SAMPLE': '',
        'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
        'NODE_USE_ENV_PROXY': '0', 'NO_PROXY': '*', 'no_proxy': '*',
    }
    if model:
        env.update(model.environment)
    if config['preloaded']:
        env['NODE_OPTIONS'] = '--import=' + observer.as_uri()
    for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        env[key] = ''
    for key, name in (('XDG_CONFIG_HOME', 'config'), ('XDG_CACHE_HOME', 'cache'),
                      ('XDG_DATA_HOME', 'data'), ('XDG_STATE_HOME', 'state'),
                      ('XDG_RUNTIME_DIR', 'runtime')):
        directory = root / ('xdg-' + name)
        directory.mkdir(mode=0o700, exist_ok=True)
        _private_dir(directory)
        env[key] = str(directory)
    _prepared[root] = config
    return env

def arguments(dsh_home):
    overlay = Path(dsh_home) / 'gxde-desktop-mcp-stdio.json'
    base = ['web', '--no-open', '--host', '127.0.0.1', '--port', '0']
    return base + (['--patch', str(overlay)] if overlay.exists() else [])


def release(root):
    del _pins[root]
    (root / 'f115-host-exit.json').unlink()


def _connect(root, deadline):
    """Wait for a real socket creation/listen event, never a sleep-based absence."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.inotify_init1.argtypes = [ctypes.c_int]
    libc.inotify_init1.restype = ctypes.c_int
    libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
    libc.inotify_add_watch.restype = ctypes.c_int
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if fd < 0:
        raise OSError(ctypes.get_errno(), 'F115 inotify initialization failed')
    try:
        # Watch before attempting connect: no lost socket-creation wakeup.
        if libc.inotify_add_watch(fd, os.fsencode(root), 0x000003C4) < 0:
            raise OSError(ctypes.get_errno(), 'F115 root watch failed')
        path = root / 'f115-registry.sock'
        while True:
            remaining = deadline - time.monotonic()
            _require(remaining > 0, 'observer socket deadline expired')
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                info = path.lstat()
                _require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()
                         and info.st_mode & 0o077 == 0, 'observer socket is not privately owned')
                connection.settimeout(remaining)
                connection.connect(str(path))
                after = path.lstat()
                _require((info.st_dev, info.st_ino) == (after.st_dev, after.st_ino), 'observer socket was replaced')
                return connection
            except OSError as error:
                connection.close()
                if error.errno not in (errno.ENOENT, errno.ECONNREFUSED):
                    raise
            except BaseException:
                connection.close()
                raise
            remaining = deadline - time.monotonic()
            _require(remaining > 0 and select.select([fd], [], [], remaining)[0], 'observer did not become ready')
            os.read(fd, 65536)
    finally:
        os.close(fd)


def snapshot(root: Path, expected: bool, timeout: float = 20) -> dict:
    """Wait for definitions()/get() to agree on the requested live registry state.

    A missing host, missing socket, startup failure or deadline is an error,
    never evidence of an absent tool. The first successful observation pins
    the actual process; later enable/disable/remove observations cannot move
    to another process or PID incarnation.
    """
    return _query(root, expected, timeout, False)


def exercise_pair(root: Path, repaired: bool) -> dict:
    """Require the real managed Host to execute only the fixture's available public notes."""
    return _query(root, repaired, 20, True)


def _query(root, expected, timeout, paired):
    root = Path(root)
    _private_dir(root)
    _require(root in _prepared, 'prepare was not called for this root')
    _require(type(expected) is bool and math.isfinite(timeout) and timeout > 0, 'invalid snapshot request')
    config = _prepared[root]
    _require(config['paired'] is paired, 'unexpected operation for this witness')
    deadline = time.monotonic() + timeout
    with _connect(root, deadline) as connection:
        peer_pid, peer_uid, _ = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        _require(peer_pid > 0 and peer_uid == os.getuid(), 'observer peer ownership mismatch')
        ppid, started = _process(peer_pid)
        _require(_process(ppid)[0] == config['ownerPid'], 'stock host is not a direct Qt child')
        for kind, namespace in config['namespaces'].items():
            _require(os.readlink(f'/proc/{peer_pid}/ns/{kind}') == namespace
                     and os.readlink(f'/proc/self/ns/{kind}') == namespace, 'observer namespace ownership mismatch')
        executable = Path(f'/proc/{peer_pid}/exe')
        _require(str(executable.resolve(strict=True)) == config['node'], 'observer is not stock Node')
        argv = [os.fsdecode(part) for part in Path(f'/proc/{peer_pid}/cmdline').read_bytes().split(b'\0') if part]
        _require(len(argv) >= 2 and str(Path(argv[0]).resolve()) == config['node']
                 and str(Path(argv[1]).resolve()) == config['cli']
                 and argv[2:] == arguments(config['dshHome']), 'host is not the expected web entry')
        identity = (peer_pid, ppid, started)
        if root in _pins:
            _require(_pins[root] == identity, 'host PID or incarnation changed')
        else:
            _require(_sha256(executable) == config['hashes']['node'], 'actual host executable hash mismatch')
            _require(_sha256(config['cli']) == config['hashes']['cli'], 'stock CLI hash changed')
        request = uuid.uuid4().hex
        remaining = deadline - time.monotonic()
        _require(remaining > 0, 'observer identity deadline expired')
        connection.settimeout(remaining)
        operation = 'owned-notes' if paired else 'snapshot'
        connection.sendall((json.dumps({'op': operation, 'request': request, 'expected': expected,
                                        'timeoutMs': min(2147483647, math.ceil(remaining * 1000))}) + '\n').encode())
        data = bytearray()
        while not data.endswith(b'\n'):
            _require(len(data) < 65536, 'oversized observer response')
            part = connection.recv(65536 - len(data))
            _require(part, 'observer closed without registry evidence')
            data.extend(part)
        response = json.loads(data)
    if paired and response.get('request') == request and response.get('error') == 'owned-note-check-failed':
        from ui_output import OutputError
        line, count = response.get('line'), response.get('resultCount')
        if type(line) is int and type(count) is int:
            raise OutputError(f'owned-note-line-{line}-results-{count}')
    _require(response.get('request') == request and response.get('ok') is True, 'live registry observation failed')
    result = response['snapshot']
    _require(result['pid'] == peer_pid and result['ppid'] == ppid and result['startTime'] == started,
             'registry and socket process identities disagree')
    _require(_process(peer_pid) == (ppid, started), 'host exited during observation')
    _require(result['node'] == config['node'] and result['hashes'] == config['hashes'], 'observer image hashes disagree')
    if paired:
        tools = [_TOOL] + (['mcp__f115_peer__public_note'] if expected else [])
        _require(result['tools'] == tools and [r['name'] for r in result['calls']] == tools,
                 'wrong pair registry or native calls')
        _require(result['modelRequests'] == 0 and result['hostToolResults'] == result['executions'],
                 'unexpected model request or unmatched tool execution')
        _pins[root] = identity
        return result
    _require(result['tools'] == ([_TOOL] if expected else []), 'unexpected owned registry namespace')
    _require(result['toolCalls'] == 0 and result['hostToolResults'] == 0 and result['denied'] == 0,
             'forbidden operation was attempted')
    if config['preloaded'] and expected:
        _require(result['toolLists'] > 0 and result['handshakes'] > 0, 'registry appeared without the stdio handshake')
    elif config['preloaded'] and root not in _pins:
        _require(result['sampleSpawns'] == 0 and result['toolLists'] == 0,
                 'initially disabled sample was executed')
    _pins[root] = identity
    return result
