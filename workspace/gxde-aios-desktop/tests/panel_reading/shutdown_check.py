#!/usr/bin/env python3
"""Check only the panel witness's Host shutdown contract, without launching Qt."""
from contextlib import ExitStack
import json
from pathlib import Path
import signal
import subprocess as sp
import sys

from window import Host, finish_host, require, seat


def stock_host(report, interrupt=False):
    with ExitStack() as stack:
        host = Host(stack, report)
        require(host.command() == {'revision': 0, 'readingPosts': 0, 'usagePosts': 0,
                                   'actions': [], 'usageUpdates': 0}, 'stock-host-not-idle')
        if interrupt:
            # Keep the command pipe open until the actual stock SIGTERM handler exits.
            report['testSignal'] = 'SIGTERM'
            host.child.send_signal(signal.SIGTERM)
            host.child.wait(timeout=12)
        accepted = host.close()
    result = report['hostShutdown']
    require(result['exitCode'] == 0 and not result['timedOut'] and not result['terminationRequested'],
            'unexpected-stock-exit')
    require(result['completionMatched'] == (not interrupt) and accepted == (not interrupt),
            'stock-shutdown-verdict')
    return host.run_id


def controlled_child(run_id, marker, exit_code, stall=False):
    # Real pipe, FIN, and process exit. The stall case even writes the right
    # receipt before hanging, then handles the cleanup SIGTERM with exit 0.
    program = """import os, signal, sys
signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
print('ready', flush=True)
sys.stdin.buffer.read()
if sys.argv[1]: print(sys.argv[1], flush=True)
if sys.argv[3] == 'stall': signal.pause()
sys.exit(int(sys.argv[2]))
"""
    message = json.dumps({'shutdownComplete': marker}, separators=(',', ':')) if marker else ''
    with sp.Popen([sys.executable, '-I', '-c', program, message, str(exit_code), 'stall' if stall else 'exit'],
                  stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0) as child:
        try:
            require(seat.bounded_line(child.stdout.fileno(), 4) == b'ready', 'control-child-not-ready')
            return finish_host(child, run_id, timeout=1 if stall else 4)
        finally:
            seat.stop(child)


def check(cases):
    seat.isolated()
    normal = cases['stockNormal'] = {}
    first = stock_host(normal)
    # Both genuine Host boots require an empty /work/host. /work is this
    # launcher's private tmpfs; keep the first profile intact until it unmounts.
    home = Path('/work/host')
    home.rename('/work/closed-host')
    home.mkdir(mode=0o700)
    forced = cases['stockInterrupt'] = {}
    second = stock_host(forced, interrupt=True)
    require(first != second, 'reused-host-run-id')
    for label, marker, code, stall in (('missingReceipt', None, 0, False),
                                        ('previousRunReceipt', first, 0, False),
                                        ('nonzeroAfterReceipt', second, 7, False),
                                        ('timeoutAfterReceipt', second, 0, True)):
        result = cases[label] = controlled_child(second, marker, code, stall)
        require(result['completionMatched'] == (marker == second) and result['exitCode'] == code,
                label + '-precondition')
        require(result['timedOut'] == stall and result['terminationRequested'] == stall and not result['orderly'],
                label + '-not-rejected')


if __name__ == '__main__':
    record = {'schemaVersion': 1, 'scenario': 'host-shutdown-only', 'cases': {}, 'passed': False}
    try:
        check(record['cases'])
        record['passed'] = True
    except Exception as exc:
        record['errorType'] = type(exc).__name__
        raise
    finally:
        print(json.dumps(record, separators=(',', ':')), flush=True)
