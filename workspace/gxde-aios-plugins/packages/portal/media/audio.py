"""Offline, bounded processing of one confirmed audio/video attachment."""
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import selectors
import subprocess
import tempfile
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


def capabilities(kind, probe):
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
                with recognizer():
                    pass
            except (OSError, ValueError, subprocess.SubprocessError):
                return offered
        offered['transcribe'] = (30 << 20, transcribe)
    return offered


@contextmanager
def recognizer():
    config = {'dataRoot': str(MODELS), 'maxAudioBytes': RATE * SECONDS * 2 + 44}
    for key, (name, expected) in ASSETS.items():
        path = MODELS / name
        with path.open('rb') as model:
            digest = sha256()
            while chunk := model.read(1 << 20):
                digest.update(chunk)
            if digest.hexdigest() != expected:
                raise ValueError('model')
        config[key] = str(path)
    token = secrets.token_hex(32)
    with subprocess.Popen([NODE, WORKER, json.dumps(config)], env={'DSH_SPEECH_TOKEN': token},
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as child:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                if not selector.select(20):
                    raise TimeoutError('recognizer')
                port = json.loads(child.stdout.readline(256)).get('port')
                if not isinstance(port, int) or not 0 < port <= 65535:
                    raise ValueError('port')
            yield port, token
        finally:
            child.terminate()
            try:
                child.wait(timeout=2)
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
