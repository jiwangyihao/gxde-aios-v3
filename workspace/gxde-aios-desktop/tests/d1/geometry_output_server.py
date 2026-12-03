"""Owned, headless Xorg/RandR session for measuring two independent outputs."""
from pathlib import Path
import json
import os
import re
import secrets
import socket
import struct
import subprocess as sp
import time

from attachments.verify import line, require, stop


def until(get, why, timeout=6):
    end = time.monotonic() + timeout
    while True:
        value = get()
        if value:
            return value
        require(time.monotonic() < end, why)
        time.sleep(.06)


def run(*cmd):
    return sp.check_output([str(c) for c in cmd], text=True, timeout=5).strip()


class Outputs:
    def __init__(self, args, root, stack):
        self.xr = args.xrandr
        auth = root / 'Xauthority'
        def field(b):
            return struct.pack('!H', len(b)) + b
        auth.write_bytes(struct.pack('!H', 65535) + field(b'') + field(b'') + field(b'MIT-MAGIC-COOKIE-1') + field(secrets.token_bytes(16)))
        auth.chmod(0o600)
        empty = root / 'xorg.d'
        empty.mkdir(mode=0o700)
        env = dict(os.environ)
        private_lib = env.pop('GXDE_TEST_XORG_LIBDIR', None)
        if private_lib:
            env['LD_LIBRARY_PATH'] = private_lib
        argv = [args.xorg, '-displayfd', '1', '-config', Path(__file__).with_name('geometry_dummy.conf'),
                '-configdir', empty, '-modulepath', args.modules, '-logfile', args.artifacts/'xorg.log',
                '-auth', auth, '-nolock', '-nolisten', 'tcp', '-noreset', 'vt1']
        server = sp.Popen(argv, env=env, stdout=sp.PIPE, stderr=stack.enter_context((args.artifacts/'server.stderr').open('wb')))
        stack.callback(stop, server)
        number = line(server.stdout.fileno(), 10)
        require(number.isdecimal(), 'Private display server did not allocate a display')
        os.environ.update(DISPLAY=':'+number, XAUTHORITY=str(auth))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(b'\0/tmp/.X11-unix/X'+number.encode())
            pid, uid, _ = struct.unpack('3i', s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        require(pid == server.pid and uid == os.getuid() and (Path('/proc')/str(pid)/'exe').resolve() == args.xorg,
                'Private X socket does not belong to the selected Xorg')
        require({r['ifname'] for r in json.loads(run('ip','-j','link'))} == {'lo'}, 'Unexpected network interface')
        run(self.xr, '--addmode', 'DUMMY1', '2048x1536')
        self.layout(reversed_order=False, dense=False)
        wm = sp.Popen(['openbox','--sm-disable'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        stack.callback(stop, wm)
        until(lambda: 'window id #' in run('xprop','-root','_NET_SUPPORTING_WM_CHECK'), 'Private WM did not start')

    def layout(self, *, reversed_order, dense):
        a, b = ('2048x0', '0x0') if reversed_order else ('0x0', '1600x0')
        run(self.xr,'--output','DUMMY0','--primary','--mode','A1600','--pos',a,
            '--output','DUMMY1','--mode','2048x1536','--pos',b)
        for name, mm in [('DUMMY0',(423,265)), ('DUMMY1',(271,203) if dense else (542,406))]:
            run(self.xr,'--output',name,'--set','WIDTH_MM',str(mm[0]),'--set','HEIGHT_MM',str(mm[1]))
        raw = run(self.xr,'--query')
        rows = {}
        for match in re.finditer(r'^(\S+) connected (primary )?(\d+)x(\d+)\+(\d+)\+(\d+).*? (\d+)mm x (\d+)mm', raw, re.M):
            name, primary, width, height, x, y, mmx, mmy = match.groups()
            rows[name] = {'nativePx':[int(x),int(y),int(width),int(height)], 'millimetres':[int(mmx),int(mmy)],
                          'physicalDpi':[round(int(width)*25.4/int(mmx),2), round(int(height)*25.4/int(mmy),2)], 'primary':bool(primary)}
        require(set(rows) == {'DUMMY0','DUMMY1'} and rows['DUMMY0']['primary'], 'Both independent RandR outputs are required')
        require(rows['DUMMY1']['nativePx'] == [0 if reversed_order else 1600,0,2048,1536], 'Wrong secondary origin or mode')
        self.rows = rows
        return rows
