#!/usr/bin/env python3
"""Real managed Linux TUI QA; run only inside the parent's OS sandbox.

Usage: python3 f113-pty.py --cli /installed/bin/gxde-aios-cli --output /new/evidence
The parent supplies mount/process/network isolation and runtime binaries on PATH.
This probe creates its own HOME, DSH_HOME, XDG directories and working directory
under --output. It never writes product settings: only native keyboard actions do.
No prompt is submitted, no credentials are inherited, and no package install is
permitted by the test. Exact PTY input/output, screens and diagnostics stay there.
"""

import argparse
import codecs
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import time
import traceback
import unicodedata

COLS, ROWS = 100, 32
MAX_BYTES = 8 * 1024 * 1024
LANDING = 'Say something, or type / for commands'
WELCOME = 'Welcome to dsh-TUI'
HELP = ('? for this help', 'commands:', 'PgUp/PgDn page')


class Failure(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Failure(message)


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


class Screen:
    """Bounded VT text projection, not a UI mock; raw bytes remain authoritative."""

    def __init__(self):
        self.grid = self.blank()
        self.x = self.y = 0
        self.top, self.bottom = 0, ROWS - 1
        self.saved = (0, 0)
        self.primary = None
        self.state, self.seq, self.last = 'text', '', ' '
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')

    @staticmethod
    def blank():
        return [[' '] * COLS for _ in range(ROWS)]

    def text(self):
        return '\n'.join(''.join(row).rstrip() for row in self.grid)

    def scroll(self, amount):
        region = self.grid[self.top:self.bottom + 1]
        n = min(abs(amount), len(region))
        blanks = [[' '] * COLS for _ in range(n)]
        self.grid[self.top:self.bottom + 1] = (region[n:] + blanks if amount > 0
                                                else blanks + region[:len(region) - n])

    def newline(self):
        if self.y == self.bottom:
            self.scroll(1)
        else:
            self.y = min(ROWS - 1, self.y + 1)

    def put(self, ch):
        if unicodedata.combining(ch) or ch in ('\u200d', '\ufe0e', '\ufe0f'):
            return
        width = 2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1
        if self.x + width > COLS:
            self.x = 0
            self.newline()
        self.grid[self.y][self.x] = ch
        if width == 2:
            self.grid[self.y][self.x + 1] = ''
        self.x += width
        self.last = ch

    def csi(self, final):
        raw = self.seq
        args = [int(p) if p.isdigit() else 0 for p in raw.lstrip('?=>').split(';')]
        n = min(args[0] or 1, max(COLS, ROWS))
        x = min(self.x, COLS - 1)
        if final in 'ABCD':
            self.y = max(0, min(ROWS - 1, self.y + (n if final == 'B' else -n if final == 'A' else 0)))
            self.x = max(0, min(COLS - 1, x + (n if final == 'C' else -n if final == 'D' else 0)))
        elif final in 'EF':
            self.y = max(0, min(ROWS - 1, self.y + (n if final == 'E' else -n)))
            self.x = 0
        elif final in 'Hf':
            self.y = min(ROWS - 1, (args[0] or 1) - 1)
            self.x = min(COLS - 1, ((args[1] if len(args) > 1 else 1) or 1) - 1)
        elif final in 'G`':
            self.x = min(COLS - 1, n - 1)
        elif final == 'd':
            self.y = min(ROWS - 1, n - 1)
        elif final == 'J':
            if args[0] == 2:
                self.grid = self.blank()
            elif args[0] == 0:
                self.grid[self.y][x:] = [' '] * (COLS - x)
                for row in range(self.y + 1, ROWS):
                    self.grid[row] = [' '] * COLS
            elif args[0] == 1:
                for row in range(self.y):
                    self.grid[row] = [' '] * COLS
                self.grid[self.y][:x + 1] = [' '] * (x + 1)
        elif final == 'K':
            start, end = (0 if args[0] in (1, 2) else x), (x + 1 if args[0] == 1 else COLS)
            self.grid[self.y][start:end] = [' '] * (end - start)
        elif final in '@PX':
            row, n = self.grid[self.y], min(n, COLS - x)
            if final == '@':
                row[x:] = [' '] * n + row[x:COLS - n]
            elif final == 'P':
                row[x:] = row[x + n:] + [' '] * n
            else:
                row[x:x + n] = [' '] * n
        elif final in 'ST':
            self.scroll(n if final == 'S' else -n)
        elif final in 'LM' and self.top <= self.y <= self.bottom:
            top, self.top = self.top, self.y
            self.scroll(-n if final == 'L' else n)
            self.top = top
        elif final == 'r' and not raw.startswith('?'):
            top = (args[0] or 1) - 1
            bottom = ((args[1] if len(args) > 1 else ROWS) or ROWS) - 1
            if 0 <= top < bottom < ROWS:
                self.top, self.bottom, self.x, self.y = top, bottom, 0, 0
        elif final == 's':
            self.saved = (self.x, self.y)
        elif final == 'u' and not raw:
            self.x, self.y = self.saved
        elif final == 'b':
            for _ in range(n):
                self.put(self.last)
        elif final in 'hl' and raw.startswith('?') and any(a in (47, 1047, 1049) for a in args):
            if final == 'h' and self.primary is None:
                self.primary = (self.grid, self.x, self.y)
                self.grid, self.x, self.y = self.blank(), 0, 0
            elif final == 'l' and self.primary is not None:
                self.grid, self.x, self.y = self.primary
                self.primary = None

    def feed(self, data):
        replies = []
        for ch in self.decoder.decode(data):
            if self.state == 'csi':
                if '@' <= ch <= '~':
                    if ch == 'n' and self.seq in ('6', '?6'):
                        prefix = '?' if self.seq.startswith('?') else ''
                        replies.append(f'\x1b[{prefix}{self.y + 1};{min(self.x, COLS - 1) + 1}R'.encode())
                    elif ch == 'c' and self.seq in ('', '0', '>0', '>'):
                        replies.append(b'\x1b[>0;0;0c' if self.seq.startswith('>') else b'\x1b[?1;2c')
                    self.csi(ch)
                    self.state, self.seq = 'text', ''
                else:
                    self.seq += ch
                    require(len(self.seq) <= 1024, 'oversized terminal control sequence')
            elif self.state == 'string':
                if ch == '\x07':
                    self.state = 'text'
                elif ch == '\x1b':
                    self.state = 'string-escape'
            elif self.state == 'string-escape':
                self.state = 'text' if ch == '\\' else 'string'
            elif self.state == 'charset':
                self.state = 'text'
            elif self.state == 'escape':
                self.state = 'text'
                if ch == '[':
                    self.state, self.seq = 'csi', ''
                elif ch in ']P_^X':
                    self.state = 'string'
                elif ch in '()*+':
                    self.state = 'charset'
                elif ch == '7':
                    self.saved = (self.x, self.y)
                elif ch == '8':
                    self.x, self.y = self.saved
                elif ch in 'DE':
                    self.newline()
                    if ch == 'E':
                        self.x = 0
                elif ch == 'M':
                    if self.y == self.top:
                        self.scroll(-1)
                    else:
                        self.y = max(0, self.y - 1)
            elif ch == '\x1b':
                self.state = 'escape'
            elif ch == '\r':
                self.x = 0
            elif ch in '\n\v\f':
                self.newline()
            elif ch == '\b':
                self.x = max(0, self.x - 1)
            elif ch == '\t':
                self.x = min(COLS - 1, (self.x // 8 + 1) * 8)
            elif ord(ch) >= 32 and ch != '\x7f':
                self.put(ch)
        return replies


class Terminal:
    def __init__(self, cli, args, env, work, out, case):
        self.dir = out / case['name']
        self.dir.mkdir(mode=0o700)
        self.case, self.screen = case, Screen()
        self.count, self.input_count, self.status, self.eof = 0, 0, None, False
        self.started = time.monotonic()
        self.deadline = self.started + 100
        self.raw = (self.dir / 'stdout.raw').open('xb', buffering=0)
        self.inputs = (self.dir / 'stdin.raw').open('xb', buffering=0)
        self.events = (self.dir / 'events.jsonl').open('x', encoding='utf-8', buffering=1)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', ROWS, COLS, 0, 0))
                os.chdir(work)
                os.execve(cli, [str(cli), *args], env)
            except BaseException:
                os.write(2, b'PTY child failed before exec; inspect sandbox/runtime prerequisites.\r\n')
                os._exit(127)
        os.set_blocking(self.fd, False)
        case.update(argv=args, status='running', captures=case['name'])
        self.event('start', argv=args)

    def event(self, action, **details):
        self.events.write(json.dumps(dict(action=action, seconds=round(time.monotonic() - self.started, 3),
                                          output_bytes=self.count, input_bytes=self.input_count, **details)) + '\n')

    def send(self, data, action):
        require(self.status is None and not self.eof, 'input attempted after native exit')
        deadline = min(time.monotonic() + 3, self.deadline)
        self.event(action, hex=data.hex())
        view = memoryview(data)
        while view:
            require(time.monotonic() < deadline, 'PTY input deadline exceeded')
            if not select.select([], [self.fd], [], max(0, deadline - time.monotonic()))[1]:
                raise Failure('PTY input deadline exceeded')
            n = os.write(self.fd, view)
            self.inputs.write(view[:n])
            self.input_count += n
            view = view[n:]

    def poll(self, deadline, answer_queries=True):
        remaining = deadline - time.monotonic()
        require(remaining > 0, 'PTY deadline exceeded')
        if not self.eof and select.select([self.fd], [], [], min(0.2, remaining))[0]:
            try:
                data = os.read(self.fd, 65536)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                data = b''
            if data:
                self.raw.write(data)
                self.count += len(data)
                require(self.count <= MAX_BYTES, 'PTY capture exceeded 8 MiB')
                replies = self.screen.feed(data)
                if answer_queries:
                    for reply in replies:
                        self.send(reply, 'terminal-protocol-reply')
            else:
                self.eof = True
        elif self.eof:
            select.select([], [], [], min(0.05, remaining))
        if self.status is None:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.status = os.waitstatus_to_exitcode(status)
                self.event('native-exit', exit_code=self.status)

    def snapshot(self, label):
        filename = label + '.screen.txt'
        (self.dir / filename).write_text(self.screen.text() + '\n', encoding='utf-8')
        self.event('screen', file=filename)
        return self.screen.text()

    def expect(self, label, predicate, timeout=8):
        deadline = min(time.monotonic() + timeout, self.deadline)
        while True:
            text = ' '.join(self.screen.text().split())
            if predicate(text):
                require(self.status is None and not self.eof, label + ': native process exited')
                return self.snapshot(label)
            require(self.status is None and not self.eof, label + ': native process exited before expected content')
            require(time.monotonic() < deadline, label + ': expected rendered content not observed')
            self.poll(deadline)

    def exit(self, timeout=10, answer_queries=True):
        deadline = min(time.monotonic() + timeout, self.deadline)
        while self.status is None or not self.eof:
            require(time.monotonic() < deadline, 'native exit deadline exceeded')
            self.poll(deadline, answer_queries)
        self.case['exit_code'] = self.status
        self.snapshot('exit')
        return self.status

    def close(self):
        if self.status is None or not self.eof:
            self.snapshot('failure')
            self.case['forced_cleanup'] = True
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.pid, sig)
                except ProcessLookupError:
                    pass
                deadline = time.monotonic() + 2
                try:
                    while (self.status is None or not self.eof) and time.monotonic() < deadline:
                        self.poll(deadline, answer_queries=False)
                except (Failure, OSError):
                    pass
                if self.status is not None and self.eof:
                    break
        self.case.update(exit_code=self.status, output_bytes=self.count, input_bytes=self.input_count,
                         seconds=round(time.monotonic() - self.started, 3))
        os.close(self.fd)
        self.raw.close()
        self.inputs.close()
        self.events.close()


def record(path):
    if not path.exists():
        return None
    require(path.is_file() and not path.is_symlink() and path.stat().st_size < 65536,
            'invalid native preference artifact')
    return path.read_bytes()


def preferences(home):
    return {name: record(home / '.dsh-tui' / name) for name in ('theme.json', 'onboarding.json')}


def hashes(records):
    return {name: hashlib.sha256(data).hexdigest() for name, data in records.items() if data is not None}


def profile_configs(dsh):
    return {str(path.relative_to(dsh)): record(path) for pattern in ('cordis*.yml', 'cordis*.yaml')
            for path in dsh.rglob(pattern)}


def finish_wizard(term, home):
    term.expect('01-first-use', lambda s: all(t in s for t in (WELCOME, 'Step 1 of 4', 'Accounts and models')), 40)
    term.send(b'\x1b[C', 'wizard-next-without-account')
    term.expect('02-language-theme', lambda s: 'Step 2 of 4' in s and 'Language and theme' in s)
    term.send(b'\t', 'wizard-theme-pane')
    term.expect('03-theme-picker', lambda s: 'Step 2 of 4' in s and 'dark' in s.lower() and 'light' in s.lower())
    theme_file = home / '.dsh-tui' / 'theme.json'
    before, offset = record(theme_file), term.count
    term.send(b'\x1b[B', 'wizard-select-next-theme')
    term.expect('04-native-theme-edit', lambda s: term.count > offset and record(theme_file) not in (None, before)
                and 'Step 2 of 4' in s)
    selected = json.loads(record(theme_file))['theme']
    require(isinstance(selected, str) and selected != 'auto', 'wizard did not save an explicit theme')
    term.case['ui_selected_theme'] = selected
    term.send(b'\r', 'wizard-apply-theme-next')
    term.expect('05-model-workspace', lambda s: 'Step 3 of 4' in s and 'Model and workspace' in s)
    term.send(b'\x1b[C', 'wizard-skip-model-selection')
    term.expect('06-shortcuts', lambda s: 'Step 4 of 4' in s and 'Command menu' in s and 'Shortcuts and commands' in s)
    term.send(b'\r', 'wizard-finish-shortcut-card')
    term.expect('07-completed-landing', lambda s: LANDING in s and WELCOME not in s)
    state = record(home / '.dsh-tui' / 'onboarding.json')
    require(state is not None and json.loads(state).get('completed') is True,
            'native wizard did not record completion')


def help_edit_quit(term):
    before = term.expect('10-landing', lambda s: LANDING in s and WELCOME not in s, 40)
    term.send(b'/help', 'type-native-help')
    term.expect('11-help-command-input', lambda s: '/help' in s)
    term.send(b'\r', 'run-native-help')
    after = term.expect('12-help-open', lambda s: all(t in s for t in HELP))
    require(before != after, 'help did not change rendered content')
    term.send(b'\x1b', 'close-help-with-escape')
    term.expect('13-help-closed', lambda s: LANDING in s and not all(t in s for t in HELP))
    # A real native input edit, never followed by Enter or another submit key.
    marker = 'F113_PTY_DRAFT_AB'
    term.send(marker.encode(), 'type-unsent-native-draft')
    term.expect('14-draft', lambda s: marker in s)
    term.send(b'\x7f', 'backspace-native-draft')
    term.expect('15-draft-deleted', lambda s: marker[:-1] in s and marker not in s)
    term.send(b'C', 'insert-native-draft')
    term.expect('16-draft-inserted', lambda s: marker[:-1] + 'C' in s and marker not in s)
    term.send(b'\x03', 'clear-nonempty-draft-with-ctrl-c')
    term.expect('17-draft-cleared', lambda s: LANDING in s and 'F113_PTY_DRAFT' not in s)
    term.send(b'/quit', 'type-native-quit')
    term.expect('18-quit-command-input', lambda s: '/quit' in s)
    term.send(b'\r', 'run-native-quit')
    require(term.exit() == 0, 'native /quit did not exit zero')


def run(args, out, report):
    require(sys.platform == 'linux', 'this QA requires Linux')
    interfaces = [name for _, name in socket.if_nameindex()]
    require(interfaces == ['lo'], 'refusing execution: only a private loopback-only network is allowed')
    report['isolation'] = {'interfaces': interfaces, 'net_namespace': os.readlink('/proc/self/ns/net'),
                           'environment': 'allowlisted; fresh HOME/DSH_HOME/XDG under output'}
    require(args.cli.is_absolute() and args.cli.is_file() and os.access(args.cli, os.X_OK),
            '--cli must be an absolute executable installed launcher')
    dirs = {name: out / name for name in ('home', 'dsh', 'config', 'cache', 'data', 'state', 'runtime', 'tmp', 'work')}
    for directory in dirs.values():
        directory.mkdir(mode=0o700)
    env = {key: os.environ[key] for key in ('PATH', 'DSH') if key in os.environ}
    env.update(HOME=str(dirs['home']), DSH_HOME=str(dirs['dsh']), TMPDIR=str(dirs['tmp']),
               XDG_CONFIG_HOME=str(dirs['config']), XDG_CACHE_HOME=str(dirs['cache']),
               XDG_DATA_HOME=str(dirs['data']), XDG_STATE_HOME=str(dirs['state']),
               XDG_RUNTIME_DIR=str(dirs['runtime']), TERM='xterm-256color', COLORTERM='truecolor',
               LANG='C.UTF-8', LC_ALL='C.UTF-8', LANGUAGE='en', DSH_TUI_LANG='en',
               COLUMNS=str(COLS), LINES=str(ROWS), SHELL='/bin/sh')
    report['single_tty'] = []
    for direction in ('stdin', 'stdout'):
        master, slave = pty.openpty()
        try:
            result = subprocess.run([args.cli, 'tui'], cwd=dirs['work'], env=env, timeout=10,
                                    stdin=slave if direction == 'stdin' else subprocess.DEVNULL,
                                    stdout=slave if direction == 'stdout' else subprocess.PIPE,
                                    stderr=subprocess.PIPE, start_new_session=True)
        finally:
            os.close(slave)
            os.close(master)
        require(result.returncode == 1 and b'terminal on both stdin and stdout' in result.stderr,
                direction + ' alone admitted an interactive terminal or failed for another reason')
        report['single_tty'].append({'only': direction, 'exit': result.returncode})
    baseline, profiles = None, None
    for name, argv in (
        ('invalid-output-format', ['tui', '--output-format', 'json']),
        ('invalid-prompt', ['tui', '--prompt', 'F113_MUST_NOT_SUBMIT']),
        ('cold-tui', ['tui']),
        ('reopen-tui', ['tui']),
    ):
        case = {'name': name}
        report['cases'].append(case)
        save_json(out / 'report.json', report)
        term = Terminal(args.cli, argv, env, dirs['work'], out, case)
        try:
            if name.startswith('invalid-'):
                code = term.exit(timeout=8, answer_queries=False)
                raw = (term.dir / 'stdout.raw').read_bytes()
                require(code > 0 and argv[1].encode() in raw, 'legacy flag must be named in a normal nonzero error')
                require(term.input_count == 0 and WELCOME.encode() not in raw and LANDING.encode() not in raw
                        and b'\x1b[?1049h' not in raw, 'legacy flag unexpectedly opened an interactive renderer')
                case['rejected_option'] = argv[1]
            elif name == 'cold-tui':
                require(all(value is None for value in preferences(dirs['home']).values()),
                        'first-use preference files existed before the cold renderer')
                finish_wizard(term, dirs['home'])
                help_edit_quit(term)
                baseline = preferences(dirs['home'])
                profiles = profile_configs(dirs['dsh'])
                require(bool(profiles), 'native managed profile configuration was not created in private DSH_HOME')
                case['preferences_sha256'] = hashes(baseline)
                case['profile_configs_sha256'] = hashes(profiles)
            else:
                term.expect('01-reopen-landing', lambda s: LANDING in s and WELCOME not in s, 40)
                require(preferences(dirs['home']) == baseline, 'reopen overwrote native wizard/theme preferences')
                help_edit_quit(term)
                require(preferences(dirs['home']) == baseline, 'reopened UI did not preserve native preference edits')
                require(profile_configs(dirs['dsh']) == profiles, 'reopen rewrote the native managed profile configuration')
                case['preferences_sha256'] = hashes(baseline)
                case['profile_configs_sha256'] = hashes(profiles)
            case['status'] = 'passed'
        except BaseException:
            case['status'] = 'failed'
            raise
        finally:
            term.close()
            save_json(out / 'report.json', report)
    report['status'] = 'passed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cli', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        require(args.output.is_absolute(), '--output must be an absolute NEW directory')
        args.output.mkdir(mode=0o700)
    except (Failure, OSError):
        print('F113 PTY: FAIL; --output must name a new absolute directory with an existing parent.', file=sys.stderr)
        return 1
    report = {'status': 'running', 'terminal': {'columns': COLS, 'rows': ROWS}, 'cases': [],
              'scope': 'Real installed tui, first-use wizard, native help/input/quit and reopen. No model prompt submitted.',
              'limits': {'bytes_per_pty': MAX_BYTES, 'seconds_per_pty': 100},
              'publisher_contract': '@deepseek-harness-tui/dsh-tui 0.20.2; wizard arrow/Tab/Enter, /help, Esc, Ctrl+C, /quit'}
    try:
        run(args, args.output, report)
    except BaseException as error:
        report.update(status='failed', error_type=type(error).__name__, error=str(error))
        (args.output / 'failure.txt').write_text(traceback.format_exc(), encoding='utf-8')
    finally:
        save_json(args.output / 'report.json', report)
    ok = report['status'] == 'passed'
    print('F113 PTY: ' + ('PASS' if ok else 'FAIL') + '; diagnostics retained in --output/report.json.')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
