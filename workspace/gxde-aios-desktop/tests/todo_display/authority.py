"""Read-only controller for the stock native Todo authority fixture.

Only launch_env() returns a capability. Keep that dictionary in memory and pass
its entries to Gio.AppLaunchContext; never log it or put it in an argv/file.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import select
import subprocess as sp
import time
from urllib.parse import parse_qsl, urlsplit


ROUTE = '/api/gxde-todo/v1/users'
COUNT_KEYS = ('postCount', 'clientGetCount', 'observerGetCount', 'probeGetCount')


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def save(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def fingerprint(path):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        info = os.fstat(stream.fileno())
    return dict(path=str(path), sha256=digest, device=info.st_dev, inode=info.st_ino, bytes=info.st_size)


class Authority:
    """One virgin DSH owner for every part of the display journey.

    Context entry (or start()) starts tests/todo_authority/host.mjs unchanged.
    observations() is one native authenticated GET/disk/transport barrier. Its
    writes include *all* Todo POSTs; no connection is attributed to a Qt PID.
    GET receipts retain the stock client/observer/probe distinction. A client
    GET's native HTTP status is evidence, not a fabricated authentication flag.
    """

    def __init__(self, source_root, deps, state_root, artifacts):
        self.source_root = Path(source_root).resolve(strict=True)
        self.deps = Path(deps).resolve(strict=True)
        self.state_root = Path(state_root).resolve(strict=True)
        self.artifacts = Path(artifacts).resolve(strict=True)
        self.process = None
        self.ready = None
        self.final_observation = None
        self.exit_code = None
        self._closed = False
        self._buffer = bytearray()
        self._launch_url = None
        self._secrets = set()

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    @property
    def endpoint(self):
        require(self.ready is not None, 'Native Todo authority is not ready')
        return self.ready['origin'] + ROUTE

    def _read(self, timeout):
        deadline = time.monotonic() + timeout
        offset = 0
        while True:
            end = self._buffer.find(b'\n', offset)
            if end >= 0:
                message = self._buffer[:end]
                del self._buffer[:end + 1]
                # Do not include a malformed protocol line in an exception: the
                # first reply is the sole carrier of the launch capability.
                try:
                    value = json.loads(message)
                except (ValueError, UnicodeError):
                    raise RuntimeError('Invalid native Todo control reply') from None
                require(isinstance(value, dict), 'Native Todo control reply is not an object')
                return value
            offset = len(self._buffer)
            remaining = deadline - time.monotonic()
            require(remaining > 0 and select.select([self.process.stdout], [], [], remaining)[0],
                    'Native Todo control reply timed out')
            chunk = os.read(self.process.stdout.fileno(), 65536)
            require(chunk, 'Native Todo control pipe closed (exit=' + str(self.process.poll()) + ')')
            self._buffer.extend(chunk)

    def _safe(self, value):
        text = json.dumps(value, ensure_ascii=False)
        require(not any(secret in text for secret in self._secrets)
                and not re.search(r'dsh-auth-|[?&]token=|Bearer\s+\S+', text, re.I),
                'Refusing to expose native authentication material')
        return value

    def _ask(self, value, timeout=15):
        require(self.process is not None and self.process.poll() is None,
                'Native Todo authority is not running')
        self._safe(value)
        self.process.stdin.write((json.dumps(value) + '\n').encode())
        self.process.stdin.flush()
        reply = self._safe(self._read(timeout))
        require(reply.get('ready') is not False, 'Native Todo authority rejected the control operation')
        return reply

    def _listener(self, port):
        proc = Path('/proc') / str(self.process.pid)
        owned = set()
        for fd in (proc / 'fd').iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue  # A native socket may close while enumerating FDs.
            match = re.fullmatch(r'socket:\[(\d+)\]', target)
            if match:
                owned.add(match[1])
        address = '0100007F:' + format(port, '04X')
        listeners = [line.split() for line in (proc / 'net/tcp').read_text().splitlines()[1:]]
        listeners = [row for row in listeners if row[1] == address and row[3] == '0A']
        require(len(listeners) == 1 and listeners[0][9] in owned,
                'The native Todo listener is not owned by the selected DSH process')
        return dict(address='127.0.0.1', port=port, pid=self.process.pid, socketInode=listeners[0][9])

    def start(self):
        require(not self._closed, 'A closed authority cannot be restarted into the same virgin run')
        if self.process is not None:
            require(self.process.poll() is None and self.ready is not None, 'Native authority startup did not complete')
            return self
        expected_source = Path(__file__).resolve().parents[3]
        require(self.source_root == expected_source and self.source_root == Path(os.environ['F050_SOURCE_ROOT']),
                'Authority source must be the mounted registered checkout workspace')
        require(self.deps == Path('/mnt/deps') and self.state_root == Path('/mnt/profile')
                and self.artifacts == Path(os.environ['F050_RUN']), 'Use the isolated launcher profile and evidence directory')
        require(Path(os.environ['F050_STATE']) == self.state_root / 'f050'
                and Path(os.environ['DSH_HOME']) == self.state_root / 'dsh', 'Unexpected native authority state paths')
        require(not os.environ.get('GXDE_DSH_LAUNCH_URL'), 'Launch capabilities must not enter the host environment')
        host = self.source_root / 'gxde-aios-desktop/tests/todo_authority/host.mjs'
        node = self.deps / 'node_modules/node/bin/node'
        env = dict(os.environ)
        env.update(F050_SOURCE_ROOT=str(self.source_root), F050_MODULES=str(self.deps / 'node_modules'),
                   F050_STATE=str(self.state_root / 'f050'), F050_RUN=str(self.artifacts))
        # stdout is a private protocol pipe, not an evidence log. The stock host
        # already records its own capability-free journal in F050_RUN.
        self.process = sp.Popen([str(node), str(host), '1'], cwd=self.state_root / 'home', env=env,
                                stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
        try:
            reply = self._read(45)
            require(reply.get('ready') is True and isinstance(reply.get('url'), str),
                    'Native Todo authority did not become ready; inspect host-1.jsonl')
            self._launch_url = reply.pop('url')
            parsed = urlsplit(self._launch_url)
            self._secrets = {self._launch_url}
            self._secrets.update(value for key, value in parse_qsl(parsed.query)
                                 if value and re.search(r'token|auth|key|capability', key, re.I))
            require(parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.port
                    and not parsed.username and not parsed.password,
                    'Native Todo authority must bind dynamic private loopback')
            require(reply.get('pid') == self.process.pid and reply.get('generation') == 1
                    and reply.get('origin') == 'http://127.0.0.1:' + str(parsed.port),
                    'Native Todo readiness identity disagrees with its child process')
            executable = Path('/proc') / str(self.process.pid) / 'exe'
            require(executable.resolve(strict=True) == node.resolve(strict=True)
                    and os.path.samefile(executable, node), 'Native Todo owner is not the selected Node executable')
            self.ready = self._safe(reply)
            save(self.artifacts / 'authority-ready.json', self._safe(dict(
                **self.ready, listener=self._listener(parsed.port), node=fingerprint(node), host=fingerprint(host))))
            virgin = self.observations('display-virgin-authority')
            require(virgin['postCount'] == 0 and not virgin['snapshot']['items'] and not virgin['disk']['items'],
                    'The native Todo owner must start without seeded rows or POSTs')
            return self
        except BaseException:
            self._dispose()
            self._closed = True
            save(self.artifacts / 'authority-exit.json', dict(pid=self.process.pid, exitCode=self.exit_code,
                 normal=False, failure='startup', cleanup='failure-only termination if orderly EOF did not exit'))
            raise

    def launch_env(self):
        """Private Gio.AppLaunchContext overrides; never persist this return value."""
        require(not self._closed and self.ready is not None and self.process.poll() is None,
                'Cannot launch against an unavailable native Todo authority')
        return {'GXDE_DSH_LAUNCH_URL': self._launch_url}

    def observations(self, phase='checkpoint'):
        """Return the unfiltered stock authenticated GET/disk/POST/GET observation."""
        require(isinstance(phase, str) and phase, 'An observation requires a named physical-action barrier')
        value = self._ask(dict(op='observe', phase=phase))
        require(value.get('observer') == dict(method='GET', path=ROUTE, http=200, authenticated=True),
                'Observation did not use the authenticated native Todo GET route')
        return value

    def snapshot(self):
        return self.observations('display-snapshot')['snapshot']

    def disk(self):
        return self.observations('display-disk')['disk']

    def ledger(self):
        return self.observations('display-post-ledger')['writes']

    def reads(self):
        return self.observations('display-get-ledger')['gets']

    def counts(self):
        value = self.observations('display-request-counts')
        return {key: value[key] for key in COUNT_KEYS}

    def _dispose(self):
        """Failure cleanup only; these signals are never a normal-close witness."""
        if self.process.stdin and not self.process.stdin.closed:
            self.process.stdin.close()
        if self.process.poll() is None:
            try:
                self.process.wait(timeout=3)
            except sp.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except sp.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=3)
        self.exit_code = self.process.returncode
        self.process.stdout.close()
        self._buffer.clear()
        self._launch_url = None
        self._secrets.clear()

    def close(self):
        """Request stock host shutdown and require its actual normal exit receipt."""
        if self._closed or self.process is None:
            return self.exit_code
        normal = False
        failure = None
        try:
            require(self._ask(dict(op='quit'), timeout=20).get('bye') is True,
                    'Native Todo authority did not acknowledge orderly shutdown')
            self.exit_code = self.process.wait(timeout=10)
            require(self.exit_code == 0, 'Native Todo authority exited abnormally: ' + str(self.exit_code))
            records = [json.loads(line) for line in (self.artifacts / 'host-1.jsonl').read_text().splitlines()]
            final = next((row for row in reversed(records) if row.get('kind') == 'final-observation'), None)
            exited = next((row for row in reversed(records) if row.get('kind') == 'process-exit'), None)
            require(exited is not None and exited.get('code') == 0 and exited.get('shutdownComplete')
                    and exited.get('quitRequested') and exited.get('pid') == self.process.pid and final is not None,
                    'Native Todo authority is missing its completed shutdown journal')
            self.final_observation = self._safe(final)
            normal = True
        except BaseException as error:
            failure = type(error).__name__
            raise
        finally:
            self._dispose()
            self._closed = True
            save(self.artifacts / 'authority-exit.json', dict(pid=self.process.pid, exitCode=self.exit_code,
                 normal=normal, failure=failure,
                 cleanup='native quit' if normal else 'failure-only termination if orderly EOF did not exit'))
