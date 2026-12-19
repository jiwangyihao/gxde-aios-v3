"""Offline, bounded processing of one confirmed audio/video attachment."""
from contextlib import contextmanager
from hashlib import file_digest
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import selectors
import subprocess
import tempfile
import time
import wave

HERE = Path(__file__).resolve().parent
MODULES = HERE.parent / 'host/node_modules'
NODE = MODULES / 'node/bin/node'
WORKER = MODULES / '@deepseek-ai/dsh-experimental-speech-to-text-sensevoice/lib/worker.js'
MODELS = HERE / 'sensevoice'
ASSETS = {key: (asset['name'], asset['sha256']) for key, asset in
          json.loads((HERE / 'model-lock.json').read_text(encoding='utf-8'))['assets'].items()}
FFMPEG = '/usr/bin/ffmpeg'
AUDIO_LIMIT = 8 * 1024 * 1024
RATE = 16000
SECONDS = 120
STARTUP_SECONDS = 20
STOP_SECONDS = 2
# The desktop gives the whole probe 30 s. Include Demucs and hashing in
# that budget; reserve time for both worker shutdown and helper exit.
READY_SECONDS = 30 - STOP_SECONDS - 2


def capabilities(kind, probe):
    if probe:
        deadline = time.monotonic() + READY_SECONDS
    offered = {}
    if kind == 'audio':
        try:
            from vocals import available, extract_vocals
        except ImportError:
            pass
        else:
            if available(probe):
                offered['extract_vocals'] = (AUDIO_LIMIT, extract_vocals)
    if (os.access(FFMPEG, os.X_OK) and os.access(NODE, os.X_OK) and WORKER.is_file()
            and all((MODELS / name).is_file() for name, _ in ASSETS.values())):
        if probe:
            # Do not infer availability from installed files alone: the native
            # binding, acoustic model and VAD must actually load together.
            try:
                with recognizer(deadline=deadline):
                    pass
            except (OSError, ValueError, subprocess.SubprocessError):
                return offered
        offered['transcribe'] = (30 << 20, transcribe)
    return offered


def _wait_for_worker(child, deadline):
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        started = time.monotonic()
        if started >= deadline:
            raise TimeoutError('recognizer')
        if selector.select(min(STARTUP_SECONDS, deadline - started)):
            return
        if time.monotonic() >= deadline:
            raise TimeoutError('recognizer')
        # Linux schedstat counts runnable time waiting for a CPU, not sleep or
        # blocked I/O. Credit only the worker main thread, once, never a sum
        # over its inference threads. Missing stats fail closed at the caller.
        _, queued_ns, _ = Path(f'/proc/{child.pid}/schedstat').read_text(encoding='ascii').split()
        remaining = min(deadline, started + STARTUP_SECONDS + int(queued_ns) / 1e9) - time.monotonic()
        if remaining <= 0 or not selector.select(remaining):
            raise TimeoutError('recognizer')


@contextmanager
def recognizer(*, deadline=None):
    if deadline is None:
        deadline = time.monotonic() + READY_SECONDS
    config = {'dataRoot': str(MODELS), 'maxAudioBytes': RATE * SECONDS * 2 + 44}
    for key, (name, expected) in ASSETS.items():
        path = MODELS / name
        with path.open('rb') as model:
            if file_digest(model, 'sha256').hexdigest() != expected:
                raise ValueError('model')
        config[key] = str(path)
    token = secrets.token_hex(32)
    if time.monotonic() >= deadline:
        raise TimeoutError('recognizer')
    with subprocess.Popen([NODE, WORKER, json.dumps(config)], env={'DSH_SPEECH_TOKEN': token},
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as child:
        try:
            _wait_for_worker(child, deadline)
            # The worker emits one atomic JSON line. Never block waiting for
            # a second write from a stalled or incompatible worker.
            ready = json.loads(child.stdout.read1(256))
            port = ready.get('port') if isinstance(ready, dict) else None
            if type(port) is not int or not 0 < port <= 65535:
                raise ValueError('port')
            yield port, token
        finally:
            child.terminate()
            try:
                child.wait(timeout=STOP_SECONDS)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def _decode(data):
    # The private seekable descriptor also supports MP4 with a trailing moov
    # atom. Do not let a playlist, reference or subtitle open other inputs.
    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as left:
        source.write(data)
        source.seek(0)
        # Keep the standard mix and a stereo-only first channel in one decode.
        # The second output is muted for mono and multichannel layouts.
        output = ['-map', '0:a:0', '-vn', '-sn', '-dn', '-t', str(SECONDS + 1),
                  '-ac', '1', '-ar', str(RATE), '-f', 's16le']
        pcm = subprocess.run([
            FFMPEG, '-nostdin', '-v', 'error', '-xerror', '-threads', '2', '-filter_threads', '1',
            '-protocol_whitelist', 'fd', '-format_whitelist', 'wav,mp3,flac,ogg,aac,mov,matroska,webm,avi,asf,flv,mpegts',
            '-fd', '0', '-i', 'fd:', *output, 'pipe:1',
            *output, '-af', "volume='eq(nb_channels,2)':precision=fixed,pan=mono|c0=c0", f'pipe:{left.fileno()}',
        ], stdin=source, stdout=subprocess.PIPE, pass_fds=(left.fileno(),), check=True, timeout=25).stdout
        if len(pcm) > RATE * SECONDS * 2:
            raise ValueError('limit')
        if not pcm:
            raise ValueError('no-speech')
        # Opposite polarities can cancel every sample. Never replace a partial mix.
        if pcm.count(0) == len(pcm) and left.tell() == len(pcm):
            left.seek(0)
            return left.read()
        return pcm


def transcribe(data):
    pcm = _decode(data)
    audio = BytesIO()
    with wave.open(audio, 'wb') as wav:
        wav.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        wav.writeframes(pcm)
    with recognizer() as (port, token):
        connection = HTTPConnection('127.0.0.1', port, timeout=90)
        try:
            connection.request('POST', '/transcribe', audio.getvalue(), {'Authorization': 'Bearer ' + token})
            reply = connection.getresponse()
            if reply.status != 200:
                raise ValueError('recognition')
            text = json.loads(reply.read(1 << 20))['text'].strip()
        finally:
            connection.close()
    if not text:
        raise ValueError('no-speech')
    return text.encode('utf-8')
