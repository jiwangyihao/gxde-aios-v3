"""Capture the actual desktop's two output descriptors. Never log a draft or a marker."""
import hashlib
import os
from pathlib import Path
from secrets import token_hex
import tempfile
import time

# Created in each isolated test process, never passed as arguments to XTest.
COMMAND_MARK = 'F115Cmd_' + token_hex(12)
ARG_MARK = 'F115Arg_' + token_hex(12)
ENV_KEY = 'F115_KEY_' + token_hex(12)
ENV_VALUE = 'F115Value_' + token_hex(12)
NEEDLES = {name: value.encode() for name, value in (
    ('command', COMMAND_MARK), ('argument', ARG_MARK), ('envKey', ENV_KEY), ('envValue', ENV_VALUE))}
CHANNELS = ('stdout', 'stderr')
LIMIT = 8 * 1024 * 1024  # fail closed on overflow; never sample/truncate a passing capture


class OutputError(AssertionError):
    pass


class DesktopOutput:
    def __init__(self, private_root, artifacts, receipts):
        self.files = {key: tempfile.TemporaryFile(dir=private_root) for key in CHANNELS}
        self.artifacts = artifacts
        self.number = len(receipts) + 1
        self.report = {'steps': []}
        receipts.append(self.report)
        self.pid = None

    def attach(self, pid):
        self.pid = pid
        self.report['pid'] = pid
        self.report['descriptorsMatch'] = all(os.path.samestat(os.fstat(self.files[key].fileno()),
            os.stat(Path('/proc') / str(pid) / 'fd' / str(fd))) for fd, key in enumerate(CHANNELS, 1))
        if not self.report['descriptorsMatch']:
            raise OutputError('desktop-output-not-attached')

    def offsets(self):
        return {key: os.fstat(f.fileno()).st_size for key, f in self.files.items()}

    def read(self, start=None):
        result = {}
        for key, end in self.offsets().items():
            offset = start[key] if start is not None else 0
            if offset > end or end > LIMIT:
                raise OutputError('desktop-output-incomplete-or-oversize')
            # pread never changes the file offset used by the child's fd 1 or 2.
            data = os.pread(self.files[key].fileno(), end - offset, offset)
            if len(data) != end - offset:
                raise OutputError('desktop-output-short-read')
            result[key] = data
        return result

    def control(self, event):
        level = 'warning' if event == 'rejected' else 'info'
        return f'{self.pid}|gxde.desktop.mcp.settings|{level}|{event}'.encode()

    @staticmethod
    def hits(data):
        # Count across the complete, unfiltered stream, not just allowlisted log records.
        return {name: data.count(needle) for name, needle in NEEDLES.items()}

    def after(self, step, event, start):
        wanted = self.control(event)
        deadline = time.monotonic() + 4
        while True:
            raw = self.read(start)
            controls = raw['stderr'].split(b'\n')[:-1].count(wanted)
            if controls or time.monotonic() >= deadline:
                break
            time.sleep(.02)
        hits = {key: self.hits(raw[key]) for key in CHANNELS}
        self.report['steps'].append({'step': step, 'controlCount': controls, 'markerHits': hits})
        if controls != 1:
            raise OutputError('missing-or-duplicate-desktop-log-control')
        if any(n for row in hits.values() for n in row.values()):
            raise OutputError('marker-in-desktop-action-output')

    def finish(self, require_control):
        try:
            blocks = self.read()
            summary = self.report['streams'] = {key: {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
                'markerHits': self.hits(data)} for key, data in blocks.items()}
            if any(n for row in summary.values() for n in row['markerHits'].values()):
                raise OutputError('marker-in-desktop-lifetime-output')
            # The startup-failure cases never export raw logs, even on a clean scan.
            if self.artifacts is not None:
                for key, data in blocks.items():
                    name = f'desktop-{self.number}.{key}'
                    with (self.artifacts / name).open('xb') as output:
                        output.write(data)
                    summary[key]['original'] = name
            if require_control and not any(s['controlCount'] == 1 for s in self.report['steps']):
                raise OutputError('no-positive-log-control-for-desktop')
        finally:
            for f in self.files.values():
                f.close()
