"""Private wire peers for the F142 physical-input witness.

No product modules are imported and no application state is injected.  Public
address/credential accessors are for physical input only; observations contain
counts, never request material.  ``prepare_network`` returns None and must run
once in the harness's isolated worker before entering ``Peers``.
"""

from __future__ import annotations

import base64
import binascii
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import socket
import socketserver
import ssl
import stat
import struct
import subprocess
import tempfile
import threading
from urllib.parse import parse_qsl, unquote_to_bytes, urlsplit


_SIDES = ("a", "b")
_HOSTS = {side: "f142-" + side + ".test" for side in _SIDES}
_PROXY_KEYS = ("connect", "accepted", "ownAuth", "foreignMarker", "originMarker")
_ORIGIN_METRICS = ("login", "ownLogin", "rpc", "ownCookie", "mux")
_ROUTES = ("direct", "viaA", "viaB")
_ORIGIN_KEYS = _ORIGIN_METRICS + ("foreignMarker", "proxyMarker") + tuple(
    route + metric[0].upper() + metric[1:] for route in _ROUTES for metric in _ORIGIN_METRICS)
_TRUST_ENV = ("SSL_CERT_FILE", "SSL_CERT_DIR", "OPENSSL_CONF")
_MAX_HEAD = 64 * 1024
_MAX_BODY = 1024 * 1024
_BASIC = re.compile(rb"(?i)\bbasic[ \t]+([A-Za-z0-9+/]+={0,2})")
_HEADER_NAME = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_RPC_VALUES = {
    "session/list": {"items": []},
    "workspace/list": {"items": [], "archivedSessionIds": []},
    "llm/listConfigurableProviders": [],
    "session/modelCatalog": {"groups": []},
    "permissionPresets/catalog": {"options": []},
    "credentials/describe": {
        "DEEPSEEK_API_KEY": {"configured": False, "source": "none", "writable": False},
    },
    "settings/describe": {"namespaces": []},
}
_prepared: _Network | None = None


def _require(condition: bool, stage: str) -> None:
    if not condition:
        raise RuntimeError("F142 " + stage)


def _private_root(root: Path) -> Path:
    root = Path(root).resolve(strict=True)
    attested = os.environ.get("F142_ROOT", "")
    _require(bool(attested) and Path(attested).resolve(strict=True) == root,
             "private root precondition")
    info = root.stat()
    _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
             and not info.st_mode & 0o077, "private root permissions")
    for kind, key in (("net", "NET"), ("mnt", "MNT"), ("pid", "PID")):
        outer = os.environ.get("F142_OUTER_" + key, "")
        _require(re.fullmatch(kind + r":\[[0-9]+\]", outer) is not None
                 and os.readlink("/proc/self/ns/" + kind) != outer,
                 "private namespace precondition")
    _require(os.readlink("/proc/1/ns/pid") == os.readlink("/proc/self/ns/pid"),
             "private proc precondition")
    _require({name for _, name in socket.if_nameindex()} == {"lo"},
             "loopback only precondition")
    _require(not any(key.lower() in {"http_proxy", "https_proxy", "all_proxy", "ftp_proxy", "no_proxy"}
                     for key in os.environ), "proxy environment precondition")
    return root


def _libc():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.mount.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                          ctypes.c_ulong, ctypes.c_void_p)
    libc.mount.restype = ctypes.c_int
    libc.umount2.argtypes = (ctypes.c_char_p, ctypes.c_int)
    libc.umount2.restype = ctypes.c_int
    return libc


@dataclass(repr=False)
class _Network:
    root: Path
    directory: Path
    mounts: list[bytes]
    environment: dict[str, str | None]
    claimed: bool = False

    def bind(self, source: Path, destination: str) -> None:
        # Resolve without reading the host file; never create a host mountpoint.
        target = os.fsencode(Path(destination).resolve(strict=True))
        _require(_libc().mount(os.fsencode(source), target, None, 4096, None) == 0,
                 "private mount setup")  # MS_BIND
        self.mounts.append(target)

    def close(self) -> None:
        failed = False
        for target in reversed(self.mounts):
            if _libc().umount2(target, 2) != 0:  # MNT_DETACH; worker-owned mounts only.
                failed = True
        self.mounts.clear()
        for name, previous in self.environment.items():
            if previous is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = previous
        if not failed:
            shutil.rmtree(self.directory)
        _require(not failed, "private mount cleanup")


def prepare_network(root: Path) -> None:
    """Install only worker-private resolver and CA mounts; return None.

    Requires the attested private root, separate net/mount/PID namespaces, a
    private proc, only loopback, and no proxy environment.  Existing local
    OpenSSL and Linux mount capability in the new user namespace are required.
    Preserve SSL_CERT_FILE, SSL_CERT_DIR and OPENSSL_CONF when launching Qt.
    The Peers context releases the mounts, trust overrides and private files.
    """
    global _prepared
    network = None
    try:
        _require(_prepared is None, "network already prepared")
        root = _private_root(root)
        directory = Path(tempfile.mkdtemp(prefix="f142-network-", dir=root))
        network = _Network(root, directory, [], {key: os.environ.get(key) for key in _TRUST_ENV})
        ssl_dir = directory / "ssl"
        certs = ssl_dir / "certs"
        certs.mkdir(parents=True, mode=0o700)
        ssl_dir.chmod(0o700)
        config = ssl_dir / "openssl.cnf"
        config.write_text("[req]\nprompt=no\ndistinguished_name=dn\n"
                          "[dn]\nCN=F142 private fixture\n", encoding="ascii")
        ca_config = directory / "ca.cnf"
        ca_config.write_text(config.read_text(encoding="ascii")
                             + "[ca_ext]\nbasicConstraints=critical,CA:TRUE\n"
                             "keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n",
                             encoding="ascii")
        executable = shutil.which("openssl", path=os.defpath)
        _require(executable is not None, "local certificate tool precondition")
        environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                       "HOME": str(directory), "OPENSSL_CONF": str(config)}

        def openssl(*args: str, capture: bool = False) -> bytes:
            result = subprocess.run([executable, *map(str, args)], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, env=environment, timeout=20,
                                    check=False)
            _require(result.returncode == 0, "private certificate setup")
            return result.stdout if capture else b""

        ca = certs / "ca-certificates.crt"
        ca_key = directory / "ca.key"
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "2",
                "-config", ca_config, "-extensions", "ca_ext", "-subj", "/CN=F142 private CA",
                "-keyout", ca_key, "-out", ca)
        ca_key.chmod(0o600)
        for serial, side in enumerate(_SIDES, 1):
            key, request, certificate = (directory / (side + suffix)
                                         for suffix in (".key", ".csr", ".crt"))
            extension = directory / (side + ".ext")
            extension.write_text("basicConstraints=critical,CA:FALSE\n"
                                 "keyUsage=critical,digitalSignature,keyEncipherment\n"
                                 "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:" + _HOSTS[side]
                                 + "\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n",
                                 encoding="ascii")
            openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-sha256",
                    "-subj", "/CN=" + _HOSTS[side], "-keyout", key, "-out", request)
            key.chmod(0o600)
            openssl("x509", "-req", "-in", request, "-CA", ca, "-CAkey", ca_key,
                    "-set_serial", str(serial), "-days", "2", "-sha256", "-extfile", extension,
                    "-out", certificate)
        subject_hash = openssl("x509", "-in", ca, "-noout", "-hash", capture=True).strip()
        _require(re.fullmatch(rb"[0-9a-f]{8}", subject_hash) is not None,
                 "private certificate hash")
        (certs / (subject_hash.decode("ascii") + ".0")).symlink_to(ca.name)
        (ssl_dir / "cert.pem").symlink_to("certs/ca-certificates.crt")
        hosts = directory / "hosts"
        hosts.write_text("127.0.0.1 localhost " + " ".join(_HOSTS.values())
                         + "\n::1 localhost\n", encoding="ascii")
        resolver = directory / "resolv.conf"
        resolver.write_text("# Private fixture: hosts-only resolution.\n", encoding="ascii")
        nss = directory / "nsswitch.conf"
        nss.write_text("passwd: files\ngroup: files\nshadow: files\nhosts: files\n"
                       "networks: files\nservices: files\nprotocols: files\n", encoding="ascii")
        _require(_libc().mount(None, b"/", None, (1 << 14) | (1 << 18), None) == 0,
                 "private mount propagation")  # MS_REC | MS_PRIVATE
        network.bind(hosts, "/etc/hosts")
        network.bind(resolver, "/etc/resolv.conf")
        network.bind(nss, "/etc/nsswitch.conf")
        network.bind(ssl_dir, "/etc/ssl")
        os.environ.update(SSL_CERT_FILE=str(ca), SSL_CERT_DIR=str(certs), OPENSSL_CONF=str(config))
        _prepared = network
    except Exception:
        if network is not None:
            try:
                network.close()
            except (OSError, RuntimeError):
                pass
        # This boundary must not expose subprocess arguments, paths or key data.
        raise RuntimeError("F142 private network preparation failed") from None


@dataclass(repr=False)
class _Identity:
    token: str
    cookie_name: str
    cookie_value: str
    username: str
    password: str
    client_id: str
    basic: bytes
    origin_markers: tuple[bytes, ...]
    proxy_markers: tuple[bytes, ...]
    origin_port: int = 0
    proxy_port: int = 0
    issued: bool = False

    @classmethod
    def create(cls):
        token, cookie_name, cookie_value, username, password, client_id = (
            secrets.token_hex(24) for _ in range(6))
        cookie_name = "dsh-auth-" + cookie_name
        credentials = (username + ":" + password).encode("ascii")
        basic = base64.b64encode(credentials)
        origin = tuple(value.encode("ascii") for value in (token, cookie_name, cookie_value, client_id))
        proxy = tuple(value.encode("ascii") for value in (username, password)) + (basic,)
        return cls(token, cookie_name, cookie_value, username, password, client_id, basic, origin, proxy)

    def cookie(self) -> bytes:
        return (self.cookie_name + "=" + self.cookie_value).encode("ascii")


class _ProtocolError(Exception):
    pass


class _Input:
    def __init__(self, connection: socket.socket):
        self.connection = connection
        self.buffer = bytearray()

    def head(self) -> bytes:
        while True:
            split = self.buffer.find(b"\r\n\r\n")
            if split >= 0:
                if split + 4 > _MAX_HEAD:
                    raise _ProtocolError()
                result = bytes(self.buffer[:split])
                del self.buffer[:split + 4]
                return result
            if len(self.buffer) >= _MAX_HEAD:
                raise _ProtocolError()
            chunk = self.connection.recv(8192)
            if not chunk:
                raise EOFError()
            self.buffer.extend(chunk)

    def take(self, length: int) -> bytes:
        while len(self.buffer) < length:
            chunk = self.connection.recv(min(65536, length - len(self.buffer)))
            if not chunk:
                raise EOFError()
            self.buffer.extend(chunk)
        result = bytes(self.buffer[:length])
        del self.buffer[:length]
        return result


def _parse_head(raw: bytes) -> tuple[bytes, str, dict[bytes, bytes], int]:
    lines = raw.split(b"\r\n")
    first = lines[0].split(b" ")
    if len(first) != 3 or first[2] not in (b"HTTP/1.1", b"HTTP/1.0") or len(lines) > 100:
        raise _ProtocolError()
    try:
        target = first[1].decode("ascii")
    except UnicodeDecodeError:
        raise _ProtocolError() from None
    headers = {}
    for line in lines[1:]:
        name, separator, value = line.partition(b":")
        if not separator or _HEADER_NAME.fullmatch(name) is None or any(c in value for c in (b"\0", b"\r", b"\n")):
            raise _ProtocolError()
        name = name.lower()
        if name in headers:
            raise _ProtocolError()
        headers[name] = value.strip()
    if b"transfer-encoding" in headers:
        raise _ProtocolError()
    length = headers.get(b"content-length", b"0")
    if not length.isdigit() or len(length) > 8 or int(length) > _MAX_BODY:
        raise _ProtocolError()
    return first[0], target, headers, int(length)


def _json(value) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _http(connection: socket.socket, status: int, body: bytes = b"", *,
          headers: tuple[tuple[bytes, bytes], ...] = (), keep_alive: bool = False) -> None:
    reasons = {200: b"OK", 303: b"See Other", 400: b"Bad Request", 401: b"Unauthorized",
               403: b"Forbidden", 404: b"Not Found", 405: b"Method Not Allowed",
               407: b"Proxy Authentication Required", 421: b"Misdirected Request", 502: b"Bad Gateway"}
    head = [b"HTTP/1.1 " + str(status).encode("ascii") + b" " + reasons[status],
            b"Content-Length: " + str(len(body)).encode("ascii"), b"Content-Type: application/json",
            b"Connection: " + (b"keep-alive" if keep_alive else b"close")]
    head.extend(name + b": " + value for name, value in headers)
    connection.sendall(b"\r\n".join(head) + b"\r\n\r\n" + body)


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = False
    block_on_close = True

    def __init__(self, peers, side: str, handler, context=None):
        self.peers, self.side, self.context = peers, side, context
        super().__init__(("127.0.0.1", 0), handler)

    def process_request_thread(self, request, client_address):
        if not self.peers._track(request):
            return
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.peers._forget(request)

    def handle_error(self, request, client_address):
        # socketserver's default traceback includes the request and its address.
        self.peers._broken.set()


class _Origin(socketserver.BaseRequestHandler):
    def handle(self):
        peers, side = self.server.peers, self.server.side
        connection = None
        try:
            self.request.settimeout(30)
            # Pin the accepted TCP connection before TLS can produce observations.
            route = peers._origin_route(self.request)
            connection = self.server.context.wrap_socket(self.request, server_side=True,
                                                         do_handshake_on_connect=False)
            if not peers._track(connection):
                return
            connection.do_handshake()
            reader = _Input(connection)
            raw = reader.head()
            observed = peers._observe("origin", side, raw, header=True)
            method, target, headers, length = _parse_head(raw)
            body = reader.take(length)
            peers._observe("origin", side, body, observed=observed)
            peers._origin(connection, reader, side, route, method, target, headers, body)
        except _ProtocolError:
            if connection is not None:
                try:
                    _http(connection, 400)
                except OSError:
                    pass
        except (OSError, EOFError):
            pass  # A real desktop reset may retire a handshake or in-flight reply.
        finally:
            if connection is not None:
                peers._forget(connection)
                connection.close()


class _Proxy(socketserver.BaseRequestHandler):
    def handle(self):
        peers, side = self.server.peers, self.server.side
        upstream = None
        try:
            self.request.settimeout(15)
            reader = _Input(self.request)
            while not peers._closing.is_set():
                raw = reader.head()
                peers._observe("proxy", side, raw, header=True)
                method, target, headers, length = _parse_head(raw)
                if method != b"CONNECT":
                    _http(self.request, 405)
                    return
                peers._increment("proxy", side, "connect")
                if length:
                    _http(self.request, 400)
                    return
                identity = peers._identities[side]
                authorization = headers.get(b"proxy-authorization", b"").split()
                if len(authorization) != 2 or authorization[0].lower() != b"basic" or authorization[1] != identity.basic:
                    # An actual 407, not merely an incremented rejection counter.
                    _http(self.request, 407, headers=((b"Proxy-Authenticate", b'Basic realm="F142"'),
                                                     (b"Proxy-Connection", b"keep-alive")), keep_alive=True)
                    continue
                peers._increment("proxy", side, "ownAuth")
                # The CONNECT request-target pins the port. Qt may omit that port from Host.
                destination = peers._destination(side)
                host = headers.get(b"host", b"").lower()
                expected = destination.encode("ascii")
                if target.lower() != destination or host not in (expected, expected.rsplit(b":", 1)[0]):
                    _http(self.request, 403)
                    return
                try:
                    # Never resolve, connect to or forward a client-supplied destination.
                    upstream = peers._connect_proxy(side)
                except OSError:
                    _http(self.request, 502)
                    return
                self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                peers._increment("proxy", side, "accepted")
                if reader.buffer:
                    upstream.sendall(reader.buffer)
                    reader.buffer.clear()
                # Opaque TLS bytes: markers are observed only in the CONNECT headers.
                while not peers._closing.is_set():
                    try:
                        readable, _, _ = select.select((self.request, upstream), (), (), 0.2)
                    except ValueError:
                        if peers._closing.is_set():
                            return
                        raise
                    for source in readable:
                        chunk = source.recv(65536)
                        if not chunk:
                            return
                        (upstream if source is self.request else self.request).sendall(chunk)
                return
        except _ProtocolError:
            try:
                _http(self.request, 400)
            except OSError:
                pass
        except (OSError, EOFError):
            pass
        finally:
            if upstream is not None:
                peers._forget(upstream)
                upstream.close()


def _ws_send(connection: socket.socket, opcode: int, payload: bytes) -> None:
    length = len(payload)
    if length < 126:
        head = bytes((0x80 | opcode, length))
    elif length <= 65535:
        head = bytes((0x80 | opcode, 126)) + struct.pack("!H", length)
    else:
        head = bytes((0x80 | opcode, 127)) + struct.pack("!Q", length)
    connection.sendall(head + payload)


def _ws_read(reader: _Input) -> tuple[bool, int, bytes]:
    first, second = reader.take(2)
    final, opcode = bool(first & 0x80), first & 0x0f
    if first & 0x70 or not second & 0x80 or opcode not in (0, 1, 2, 8, 9, 10):
        raise _ProtocolError()
    length = second & 0x7f
    if length == 126:
        length = struct.unpack("!H", reader.take(2))[0]
        if length < 126:
            raise _ProtocolError()
    elif length == 127:
        length = struct.unpack("!Q", reader.take(8))[0]
        if length <= 65535:
            raise _ProtocolError()
    if length > _MAX_BODY or (opcode >= 8 and (not final or length > 125)):
        raise _ProtocolError()
    mask = reader.take(4)
    payload = bytearray(reader.take(length))
    for index in range(length):
        payload[index] ^= mask[index % 4]
    return final, opcode, bytes(payload)


@dataclass(repr=False)
class _ProxyBinding:
    route: str
    connection: socket.socket
    key: tuple[tuple[str, int], tuple[str, int]]
    claimed: bool = False


class Peers:
    """Two independent TLS origins and their exact-destination CONNECT proxies.

    ``counts`` is cumulative and thread-safe; the harness must take stage deltas.
    ``rpc`` counts well-formed, authenticated, supported HTTP RPCs, never login.
    ``mux`` counts a real authenticated WebSocket's successful events/ready
    exchange, not just an attempted upgrade.  Neither counter is synthesized.
    Each origin metric is also partitioned by its accepted TCP connection's
    direct/viaA/viaB ownership.  A proxy cannot send 200 or tunnel TLS until
    the accepting origin has pinned that live socket's registered four-tuple.
    """

    def __init__(self, root: Path):
        self._root = Path(root)
        self._network = None
        self._identities = {}
        self._services = []
        self._active = set()
        self._lock = threading.Lock()
        self._routes_ready = threading.Condition(self._lock)
        self._proxy_bindings = {}
        self._bound_sockets = {}
        self._closing = threading.Event()
        self._broken = threading.Event()
        self._entered = False
        self._counts = {role + side.upper(): dict.fromkeys(keys, 0)
                        for role, keys in (("proxy", _PROXY_KEYS), ("origin", _ORIGIN_KEYS))
                        for side in _SIDES}

    def __enter__(self):
        global _prepared
        try:
            root = _private_root(self._root)
            _require(not self._entered and not self._closing.is_set() and _prepared is not None
                     and not _prepared.claimed and _prepared.root == root, "prepared network precondition")
            self._network = _prepared
            self._network.claimed = True
            self._root = root
            self._identities = {side: _Identity.create() for side in _SIDES}
            for side in _SIDES:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.minimum_version = ssl.TLSVersion.TLSv1_2
                context.set_alpn_protocols(["http/1.1"])
                context.load_cert_chain(self._network.directory / (side + ".crt"),
                                        self._network.directory / (side + ".key"))

                def sni(connection, name, supplied_context, expected=_HOSTS[side]):
                    return None if name == expected else ssl.ALERT_DESCRIPTION_UNRECOGNIZED_NAME

                context.sni_callback = sni
                server = _Server(self, side, _Origin, context)
                self._identities[side].origin_port = server.server_address[1]
                self._services.append((server, None))
            for side in _SIDES:
                server = _Server(self, side, _Proxy)
                self._identities[side].proxy_port = server.server_address[1]
                self._services.append((server, None))
            for index, (server, _) in enumerate(self._services):
                thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05},
                                          name="f142-private-peer", daemon=False)
                thread.start()
                self._services[index] = (server, thread)
            self._entered = True
            return self
        except Exception:
            try:
                self._close()
            except (OSError, RuntimeError):
                pass
            raise RuntimeError("F142 private peer startup failed") from None

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            self._close()
        except (OSError, RuntimeError):
            if exc_type is None:
                raise RuntimeError("F142 private peer cleanup failed") from None
        if exc_type is None:
            _require(not self._broken.is_set(), "private peer worker failed")
        return False

    def _close(self) -> None:
        global _prepared
        self._closing.set()
        with self._lock:
            active = tuple(self._active)
            self._routes_ready.notify_all()
        for connection in active:
            self._forget(connection)
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        for server, thread in self._services:
            if thread is not None:
                server.shutdown()
                thread.join()
            server.server_close()
        self._services.clear()
        self._identities.clear()
        self._entered = False
        if self._network is not None:
            network, self._network = self._network, None
            _prepared = None
            network.close()

    def _track(self, connection: socket.socket) -> bool:
        with self._lock:
            if self._closing.is_set():
                connection.close()
                return False
            self._active.add(connection)
            return True

    def _forget(self, connection: socket.socket) -> None:
        with self._lock:
            self._active.discard(connection)
            binding = self._bound_sockets.pop(connection, None)
            if binding is not None:
                _require(self._proxy_bindings.pop(binding.key, None) is binding,
                         "private proxy socket ownership")

    def _connect_proxy(self, side: str) -> socket.socket:
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            upstream.settimeout(15)
            upstream.bind(("127.0.0.1", 0))
            destination = ("127.0.0.1", self._identities[side].origin_port)
            binding = _ProxyBinding("via" + side.upper(), upstream,
                                    (upstream.getsockname(), destination))
            with self._routes_ready:
                if self._closing.is_set():
                    raise EOFError()
                _require(binding.key not in self._proxy_bindings,
                         "private proxy socket uniqueness")
                # Publish before connect, never after accept or after sending 200.
                self._active.add(upstream)
                self._proxy_bindings[binding.key] = binding
                self._bound_sockets[upstream] = binding
                upstream.connect(destination)
                _require(upstream.getpeername() == destination,
                         "private proxy destination ownership")
                # This is an ownership handshake, not a delay used to guess a route.
                claimed = self._routes_ready.wait_for(
                    lambda: binding.claimed or self._closing.is_set(), timeout=5)
                if self._closing.is_set():
                    raise EOFError()
                _require(claimed and binding.claimed, "private origin route registration")
            return upstream
        except BaseException:
            # Remove ownership while the binding is still live, before port reuse.
            self._forget(upstream)
            upstream.close()
            raise

    def _origin_route(self, connection: socket.socket) -> str:
        key = (connection.getpeername(), connection.getsockname())
        with self._routes_ready:
            if self._closing.is_set():
                raise EOFError()
            binding = self._proxy_bindings.get(key)
            if binding is None:
                # Every proxy registers before connecting and waits here before TLS.
                # Thus an unregistered connection that completes TLS is direct.
                return "direct"
            _require(not binding.claimed and binding.connection in self._active
                     and binding.connection.getsockname() == key[0]
                     and binding.connection.getpeername() == key[1],
                     "private origin socket ownership")
            binding.claimed = True
            self._routes_ready.notify_all()
            return binding.route

    def _increment(self, role: str, side: str, key: str) -> None:
        with self._lock:
            self._counts[role + side.upper()][key] += 1

    def _origin_increment(self, side: str, route: str, key: str) -> None:
        with self._lock:
            values = self._counts["origin" + side.upper()]
            values[key] += 1
            values[route + key[0].upper() + key[1:]] += 1

    def _observe(self, role: str, side: str, data: bytes, *, header: bool = False,
                 observed: frozenset[str] = frozenset()) -> frozenset[str]:
        if not data:
            return observed
        samples = [data]
        if b"%" in data:
            samples.append(unquote_to_bytes(data))
        for sample in tuple(samples):
            for match in _BASIC.finditer(sample):
                try:
                    samples.append(base64.b64decode(match[1], validate=True))
                except binascii.Error:
                    pass

        def present(markers):
            return any(marker in sample for marker in markers for sample in samples)

        other = self._identities["b" if side == "a" else "a"]
        found = set()
        if present(other.origin_markers + other.proxy_markers):
            found.add("foreignMarker")
        if role == "proxy":
            if any(present(identity.origin_markers) for identity in self._identities.values()) or (
                    header and re.search(rb"(?im)^(?:cookie|authorization)[ \t]*:", data)):
                found.add("originMarker")
        elif any(present(identity.proxy_markers) for identity in self._identities.values()) or (
                header and re.search(rb"(?im)^proxy-authorization[ \t]*:", data)):
            found.add("proxyMarker")
        with self._lock:
            for key in found - observed:
                self._counts[role + side.upper()][key] += 1
        return observed | frozenset(found)

    def _identity(self, side: str) -> _Identity:
        _require(side in _SIDES and self._entered, "active peer precondition")
        return self._identities[side]

    def _destination(self, side: str) -> str:
        return _HOSTS[side] + ":" + str(self._identities[side].origin_port)

    def authority(self, side: str) -> str:
        self._identity(side)
        return "https://" + self._destination(side)

    def endpoint(self, side: str) -> str:
        return "http://127.0.0.1:" + str(self._identity(side).proxy_port)

    def username(self, side: str) -> str:
        return self._identity(side).username

    def password(self, side: str) -> str:
        return self._identity(side).password

    def launch_url(self, side: str) -> str:
        return self.authority(side) + "/?token=" + self._identity(side).token

    def counts(self) -> dict[str, dict[str, int]]:
        _require(not self._broken.is_set(), "private peer worker failed")
        with self._lock:
            for side in _SIDES:
                values = self._counts["origin" + side.upper()]
                for metric in _ORIGIN_METRICS:
                    suffix = metric[0].upper() + metric[1:]
                    _require(values[metric] == sum(values[route + suffix] for route in _ROUTES),
                             "origin route counter partition")
            return {label: dict(values) for label, values in self._counts.items()}

    def _origin(self, connection, reader, side, route, method, target, headers, body):
        identity = self._identities[side]
        try:
            url = urlsplit(target)
            query = parse_qsl(url.query, keep_blank_values=True, max_num_fields=8)
        except ValueError:
            raise _ProtocolError() from None
        login = method == b"GET" and url.path == "/" and any(key == "token" for key, _ in query)
        if login:
            self._origin_increment(side, route, "login")
        # The TLS identity, request authority and login response belong to one host.
        if headers.get(b"host", b"").lower() != self._destination(side).encode("ascii"):
            _http(connection, 421)
            return
        if url.scheme or url.netloc or url.fragment or not target.startswith("/") or target.startswith("//"):
            _http(connection, 400)
            return
        if login:
            if query != [("token", identity.token)] or body:
                _http(connection, 401)
                return
            with self._lock:
                identity.issued = True
            self._origin_increment(side, route, "ownLogin")
            _http(connection, 303, headers=((b"Location", b"/"),
                  (b"Set-Cookie", identity.cookie() + b"; Path=/; Secure; HttpOnly; SameSite=Strict")))
            return
        cookie = headers.get(b"cookie", b"")
        with self._lock:
            issued = identity.issued
        if not issued or identity.cookie() not in (part.strip() for part in cookie.split(b";")):
            _http(connection, 401)
            return
        self._origin_increment(side, route, "ownCookie")
        if method == b"GET" and url.path == "/api/remote.mux" and not url.query and not body:
            self._upgrade(connection, reader, side, route, headers)
            return
        if method != b"POST" or url.query or not url.path.startswith("/api/"):
            _http(connection, 404)
            return
        try:
            envelope = json.loads(body)
        except (ValueError, UnicodeError):
            raise _ProtocolError() from None
        if not isinstance(envelope, dict):
            raise _ProtocolError()
        endpoint, rpc_id = envelope.get("method"), envelope.get("rpcId")
        payload = envelope.get("payload")
        if (envelope.get("type") != "client-request" or not isinstance(endpoint, str)
                or url.path != "/api/" + endpoint or not isinstance(rpc_id, str) or not rpc_id
                or not isinstance(payload, dict) or not isinstance(payload.get("args"), dict)):
            raise _ProtocolError()
        if endpoint not in _RPC_VALUES:
            result = {"ok": False, "error": {"code": "fixture/unsupported", "message": "Unsupported private fixture operation"}}
        else:
            result = {"ok": True, "value": _RPC_VALUES[endpoint]}
        _http(connection, 200, _json({"type": "server-response", "rpcId": rpc_id, "result": result}))
        if result["ok"]:
            self._origin_increment(side, route, "rpc")

    def _upgrade(self, connection, reader, side, route, headers):
        key = headers.get(b"sec-websocket-key", b"")
        try:
            valid_key = len(base64.b64decode(key, validate=True)) == 16
        except binascii.Error:
            valid_key = False
        if (not valid_key or headers.get(b"upgrade", b"").lower() != b"websocket"
                or b"upgrade" not in (token.strip().lower() for token in headers.get(b"connection", b"").split(b","))
                or headers.get(b"sec-websocket-version") != b"13"):
            _http(connection, 400)
            return
        accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        connection.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                           b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        streams = set()
        ready = False
        fragments = None
        try:
            while not self._closing.is_set():
                final, opcode, data = _ws_read(reader)
                if opcode >= 8:
                    self._observe("origin", side, data)
                    if opcode == 8:
                        if len(data) == 1:
                            raise _ProtocolError()
                        _ws_send(connection, 8, data)
                        return
                    if opcode == 9:
                        _ws_send(connection, 10, data)
                    continue
                if opcode == 0:
                    if fragments is None:
                        raise _ProtocolError()
                    fragments.extend(data)
                    if len(fragments) > _MAX_BODY:
                        raise _ProtocolError()
                    if not final:
                        continue
                    data, fragments = bytes(fragments), None
                elif opcode != 1 or fragments is not None:
                    raise _ProtocolError()
                elif not final:
                    fragments = bytearray(data)
                    continue
                self._observe("origin", side, data)
                try:
                    frame = json.loads(data.decode("utf-8"))
                except (ValueError, UnicodeError):
                    raise _ProtocolError() from None
                if not isinstance(frame, dict) or not isinstance(frame.get("streamId"), str) or not frame["streamId"]:
                    raise _ProtocolError()
                stream = frame["streamId"]
                if frame.get("type") == "cancel":
                    streams.discard(stream)
                    continue
                payload = frame.get("payload")
                if (frame.get("type") != "open" or stream in streams or not isinstance(payload, dict)
                        or not isinstance(payload.get("args"), dict)):
                    raise _ProtocolError()
                endpoint = frame.get("endpoint")
                streams.add(stream)
                if endpoint == "$events" and not ready:
                    value = {"type": "ready", "clientId": self._identities[side].client_id,
                             "host": {"home": str(self._root)}}
                elif endpoint == "workspace/follow" and ready:
                    value = {"type": "baseline", "value": {"items": [], "archivedSessionIds": []}}
                elif endpoint == "session/control" and ready:
                    value = {"type": "baseline", "value": {"projections": {}}}
                else:
                    _ws_send(connection, 1, _json({"type": "error", "streamId": stream,
                             "error": {"code": "fixture/unsupported", "message": "Unsupported private fixture stream"}}))
                    streams.discard(stream)
                    continue
                _ws_send(connection, 1, _json({"type": "item", "streamId": stream, "value": value}))
                if endpoint == "$events":
                    ready = True
                    self._origin_increment(side, route, "mux")
        except _ProtocolError:
            _ws_send(connection, 8, struct.pack("!H", 1002))
