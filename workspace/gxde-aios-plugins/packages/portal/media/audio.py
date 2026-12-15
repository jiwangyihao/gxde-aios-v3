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
ASSETS = {
    'model': ('model.int8.onnx', 'c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51'),
    'tokens': ('tokens.txt', 'f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc'),
    'vad': ('silero_vad.onnx', 'a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28'),
}
FFMPEG = '/usr/bin/ffmpeg'
AUDIO_LIMIT = 8 * 1024 * 1024
RATE = 16000
SECONDS = 120


def capabilities(kind, probe):
    offered = {}
    if kind == 'audio':
        try:
            from vocals import extract_vocals
        except ImportError:
            pass
        else:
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


def transcribe(data):
    # The private seekable descriptor also supports MP4 with a trailing moov
    # atom. Do not let a playlist, reference or subtitle open other inputs.
    with tempfile.TemporaryFile() as source:
        source.write(data)
        source.seek(0)
        pcm = subprocess.run([
            FFMPEG, '-nostdin', '-v', 'error', '-xerror', '-threads', '2',
            '-protocol_whitelist', 'fd', '-format_whitelist', 'wav,mp3,flac,ogg,aac,mov,matroska,webm,avi,asf,flv,mpegts',
            '-fd', '0', '-i', 'fd:', '-map', '0:a:0', '-vn', '-sn', '-dn',
            '-t', str(SECONDS + 1), '-ac', '1', '-ar', str(RATE), '-f', 's16le', 'pipe:1',
        ], stdin=source, stdout=subprocess.PIPE, check=True, timeout=25).stdout
    if len(pcm) > RATE * SECONDS * 2:
        raise ValueError('limit')
    if not pcm:
        raise ValueError('no-speech')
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
