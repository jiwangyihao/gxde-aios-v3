"""Bounded offline Hybrid Demucs music-source separation (no network model API)."""
from functools import lru_cache
from hashlib import file_digest, sha256
from importlib.metadata import distributions
from io import BytesIO
import json
from pathlib import Path
import sys
import sysconfig
import wave

HERE = Path(__file__).resolve().parent
LOCK_FILE = HERE / 'demucs-lock.json'
LOCK = json.loads(LOCK_FILE.read_text(encoding='utf-8'))
RUNTIME = HERE / 'demucs'
RATE = LOCK['sampleRate']


def _runtime():
    record = json.loads((RUNTIME / 'runtime.json').read_text(encoding='utf-8'))
    abi = sys.implementation.cache_tag
    if (record['python'] != abi or record['platform'] != sysconfig.get_platform()
            or record['lockSha256'] != sha256(LOCK_FILE.read_bytes()).hexdigest()):
        raise ValueError('model')
    expected = {w['name']: w['version'] for w in LOCK['wheels'][abi]}
    actual = {d.metadata['Name'].lower().replace('_', '-'): d.version
              for d in distributions(path=[str(RUNTIME / 'python')])}
    if actual != expected:
        raise ValueError('model')
    return RUNTIME / LOCK['model']['name']


@lru_cache(maxsize=1)
def _engine():
    path = _runtime()
    with path.open('rb') as stream:
        if (path.stat().st_size != LOCK['model']['bytes']
                or file_digest(stream, 'sha256').hexdigest() != LOCK['model']['sha256']):
            raise ValueError('model')
    sys.path.insert(0, str(RUNTIME / 'python'))
    import torch
    from torchaudio.functional import resample
    from torchaudio.models import hdemucs_high
    torch.set_num_threads(LOCK['threads'])
    # Only a hash-verified local tensor state dict; never get_model()/torch.hub.
    state = torch.load(path, map_location='cpu', weights_only=True, mmap=True)
    # Ordinary eager construction avoids the symbolic/SymPy initialization that
    # a meta-device context triggers in PyTorch on a cold offline installation.
    model = hdemucs_high(sources=LOCK['sources'])
    model.load_state_dict(state, assign=True)
    return torch, resample, model.eval()


def available(probe=False):
    try:
        path = _runtime()
        if not path.is_file():
            return False
        if probe:
            _engine()
    except (ImportError, OSError, ValueError, KeyError, RuntimeError):
        return False
    return True


def _separate(mixture, torch, model):
    size = RATE * LOCK['segmentSeconds']
    frames = mixture.shape[-1]
    voice = LOCK['sources'].index('vocals')
    if frames <= size:
        return model(mixture[None])[0, voice]
    # Fixed-memory 8-second inference, overlap-add without retaining other stems.
    stride = int(size * (1 - LOCK['overlap']))
    half = (size + 1) // 2
    ramp = torch.arange(1, half + 1, dtype=mixture.dtype) / half
    weight = torch.cat((ramp, ramp.flip(0)))[:size]
    output = torch.zeros_like(mixture)
    norm = torch.zeros(frames, dtype=mixture.dtype)
    for start in range(0, frames, stride):
        end = min(start + size, frames)
        chunk = mixture[:, start:end]
        # The last window still has enough context, including very short tails.
        if chunk.shape[-1] < RATE // 4:
            chunk = torch.nn.functional.pad(chunk, (0, RATE // 4 - chunk.shape[-1]))
        prediction = model(chunk[None])[0, voice, :, :end - start]
        window = weight[:end - start]
        output[:, start:end].add_(prediction * window)
        norm[start:end].add_(window)
        if end == frames:
            break
    return output.div_(norm)


def extract_vocals(data):
    try:
        with wave.open(BytesIO(data), 'rb') as wav:
            channels, rate, frames = wav.getnchannels(), wav.getframerate(), wav.getnframes()
            if (channels not in (1, 2) or wav.getsampwidth() != 2 or wav.getcomptype() != 'NONE'
                    or not 16000 <= rate <= 48000 or frames < rate // 4):
                raise ValueError('audio-format')
            if frames > rate * LOCK['maxSeconds']:
                raise ValueError('limit')
            pcm = wav.readframes(frames)
    except (EOFError, wave.Error) as error:
        raise ValueError('audio-format') from error
    if len(pcm) != frames * channels * 2:
        raise ValueError('audio-format')
    torch, resample, model = _engine()
    import numpy as np
    # Decode to writable float32 once; preserve stereo positions, including off-centre vocals.
    samples = np.frombuffer(pcm, dtype='<i2').reshape(-1, channels).T.astype(np.float32)
    mixture = torch.from_numpy(samples).div_(32768)
    if channels == 1:
        mixture = mixture.expand(2, -1)
    with torch.inference_mode():
        mixture = resample(mixture, rate, RATE)
        stem = _separate(mixture, torch, model)
        if channels == 1:
            stem = stem.mean(dim=0, keepdim=True)
        stem = resample(stem, RATE, rate)[:, :frames]
        if not torch.isfinite(stem).all():
            raise ValueError('model')
        # One common gain avoids clipping without changing stereo placement.
        stem.div_(stem.abs().max().clamp_min(1)).mul_(32767).round_()
        encoded = stem.T.contiguous().numpy().astype('<i2').tobytes()
    result = BytesIO()
    with wave.open(result, 'wb') as wav:
        wav.setparams((channels, 2, rate, 0, 'NONE', 'not compressed'))
        wav.writeframes(encoded)
    return result.getvalue()
