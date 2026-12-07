"""Loopback-only test front door for one real DSH service; never fabricate a Todo snapshot."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Lock, Thread
from urllib.parse import urlsplit

TODO = '/api/gxde-todo/v1/users'


class ReadGate:
    def __init__(self, launch):
        self.upstream = urlsplit(launch)
        assert self.upstream.scheme == 'http' and self.upstream.hostname == '127.0.0.1' and self.upstream.port
        self.lock = Lock()
        self.reads = []
        self.mode = 'pass'
        self.held = Event()
        self.release = Event()
        self.server = None
        self.port = 0
        gate = self

        class Forward(BaseHTTPRequestHandler):
            def log_message(self, *_): pass  # Do not record capabilities, paths with queries or cookies.

            def forward(self):
                tracked = self.command == 'GET' and self.path == TODO
                headers = {k:self.headers[k] for k in ('Cookie','Content-Type','Accept') if k in self.headers}
                if tracked: headers['X-GXDE-Readstate'] = 'desktop'
                body = self.rfile.read(int(self.headers.get('Content-Length',0))) if self.command == 'POST' else None
                upstream = HTTPConnection('127.0.0.1',gate.upstream.port,timeout=12)
                try:
                    upstream.request(self.command,self.path,body=body,headers=headers)
                    res = upstream.getresponse()
                    status, data, fields = res.status,res.read(),res.getheaders()
                finally:
                    upstream.close()
                if tracked:
                    with gate.lock:
                        mode = gate.mode
                        assert status == 200 and json.loads(data)['ok'] is True
                        entry = dict(sequence=len(gate.reads)+1, upstream=status, delivered=None,
                                     ids=[r['id'] for r in json.loads(data)['snapshot']['items']])
                        gate.reads.append(entry)
                    if mode == 'hold':
                        gate.held.set()
                        if not gate.release.wait(24):return
                    if mode == '503': status, data, fields = 503,b'',[]
                self.send_response(status)
                for k,v in fields:
                    if k.lower() in ('content-type','content-encoding','location','set-cookie'): self.send_header(k,v)
                self.send_header('Content-Length',str(len(data)));self.end_headers()
                if data: self.wfile.write(data)
                if tracked:
                    with gate.lock: entry['delivered'] = status
            do_GET = do_POST = forward
        self.handler = Forward

    def listen(self):
        self.server = ThreadingHTTPServer(('127.0.0.1',self.port),self.handler)
        self.port = self.server.server_port
        self.thread = Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        return self.upstream._replace(netloc=f'127.0.0.1:{self.port}').geturl()

    def offline(self):
        if self.server:
            self.server.shutdown();self.server.server_close();self.thread.join();self.server = None

    def arm(self, mode):
        assert mode in ('pass','hold','503')
        with self.lock:
            self.mode = mode
            if mode == 'hold': self.release.clear();self.held.clear()
            else: self.release.set()

    def ledger(self):
        with self.lock: return [dict(r) for r in self.reads]

    def __enter__(self):
        self.listen();return self

    def __exit__(self,*_):
        self.release.set();self.offline()
