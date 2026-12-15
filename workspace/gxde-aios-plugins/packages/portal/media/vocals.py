"""Extract a centered vocal from stereo PCM; this is not a mono source separator."""
from io import BytesIO
import wave

import numpy as np


def extract_vocals(data):
    try:
        with wave.open(BytesIO(data), 'rb') as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            if (wav.getnchannels() != 2 or wav.getsampwidth() != 2 or wav.getcomptype() != 'NONE'
                    or not 16000 <= rate <= 48000 or frames < rate // 4):
                raise ValueError('stereo')
            pcm = wav.readframes(frames)
    except (EOFError, wave.Error) as error:
        raise ValueError('stereo') from error
    if len(pcm) != frames * 4:
        raise ValueError('stereo')
    samples = np.frombuffer(pcm, dtype='<i2').reshape(-1, 2)
    if np.array_equal(samples[:, 0], samples[:, 1]):
        raise ValueError('stereo')

    # A centered voice shares amplitude and phase in the two channels.
    # Apply a soft mid/side mask per time-frequency bin; a simple downmix
    # would also retain instruments panned to either side.
    size = 2048 if rate >= 32000 else 1024
    hop = size // 4
    window = np.hanning(size).astype(np.float32)
    freq = np.fft.rfftfreq(size, 1 / rate)
    band = np.clip((freq - 65) / 55, 0, 1) * np.clip((8200 - freq) / 1800, 0, 1)
    padded = np.pad(samples, ((size, size), (0, 0)))
    output = np.zeros(len(padded), dtype=np.float32)
    weights = window ** 2
    norm = np.zeros_like(output)
    for start in range(0, len(padded) - size + 1, hop):
        region = slice(start, start + size)
        left, right = np.fft.rfft(padded[region] * window[:, None], axis=0).T
        mid, side = (left + right) * .5, (left - right) * .5
        mask = np.maximum(0, 1 - np.abs(side) / (np.abs(mid) + 1e-6)) ** 2
        output[region] += np.fft.irfft(mid * mask * band) * window
        norm[region] += weights
    out = output[size:size + frames] / norm[size:size + frames]
    if np.max(np.abs(out)) < 32:
        raise ValueError('stereo')
    result = BytesIO()
    with wave.open(result, 'wb') as wav:
        wav.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        wav.writeframes(np.rint(out).clip(-32768, 32767).astype('<i2').tobytes())
    return result.getvalue()
