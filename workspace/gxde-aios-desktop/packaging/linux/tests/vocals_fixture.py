"""Self-generated, reproducible multi-track music fixtures; no third-party recordings."""
from io import BytesIO
import subprocess
import wave

import numpy as np

RATE = 16000


def encode(samples, rate=RATE):
    samples = np.asarray(samples)
    if samples.ndim == 1:
        samples = samples[:, None]
    output = BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setparams((samples.shape[1], 2, rate, 0, 'NONE', ''))
        wav.writeframes(np.rint(samples * 32767).clip(-32768, 32767).astype('<i2').tobytes())
    return output.getvalue()


def decode(data):
    with wave.open(BytesIO(data), 'rb') as wav:
        shape = wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()
        samples = np.frombuffer(wav.readframes(shape[3]), '<i2').reshape(-1, shape[0]).astype(float) / 32768
    return samples, shape


def tracks(seconds=8):
    speech = subprocess.run(['/usr/bin/ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
        'flite=text=Welcome to our music studio. We sing together in the morning light. '
        'Keep the melody and let the rhythm play.:voice=slt', '-ar', str(RATE), '-ac', '1',
        '-f', 's16le', 'pipe:1'], check=True, stdout=subprocess.PIPE, timeout=10).stdout
    count = int(seconds * RATE)
    voice = np.zeros(count)
    raw = np.frombuffer(speech, '<i2').astype(float) / 32768
    offset = RATE // 3
    voice[offset:min(count, offset + len(raw))] = raw[:max(0, count - offset)]
    voice *= .34 / max(np.max(np.abs(voice)), 1e-8)
    t = np.arange(count) / RATE
    chords, bass, drums = np.zeros(count), np.zeros(count), np.zeros(count)
    rng = np.random.default_rng(129)
    # A minor / F / C / G: overlapping harmonic plucks, not a channel-cancellation fixture.
    progression = ((220, 261.63, 329.63), (174.61, 220, 261.63), (196, 261.63, 329.63), (196, 246.94, 293.66))
    for beat in range(int(seconds * 2)):
        start = beat * RATE // 2
        u = np.arange(min(count - start, RATE * 2)) / RATE
        for freq in progression[(beat // 4) % 4]:
            note = sum(np.sin(2 * np.pi * freq * h * u) / h ** 1.7 for h in range(1, 7))
            chords[start:start + len(u)] += .032 * note * (1 - np.exp(-u * 80)) * np.exp(-u * 2.8)
        bfreq = progression[(beat // 4) % 4][0] / 4
        bass[start:start + len(u)] += .075 * (np.sin(2 * np.pi * bfreq * u)
            + .3 * np.sin(2 * np.pi * bfreq * 2 * u)) * np.exp(-u * 7)
        v = np.arange(min(count - start, RATE // 3)) / RATE
        noise = rng.standard_normal(len(v))
        if beat % 2 == 0:
            drum = .16 * np.sin(2 * np.pi * (48 * v + 2.7 * (1 - np.exp(-v * 35)))) * np.exp(-v * 18)
        else:
            drum = .055 * (noise - np.roll(noise, 1)) * np.exp(-v * 24)
        drums[start:start + len(v)] += drum
    return {'voice': voice, 'chords': chords, 'bass': bass, 'drums': drums}


def mixture(parts, scene):
    voice = parts['voice']
    backing = parts['chords'] + parts['bass'] + parts['drums']
    if scene == 'mono':
        return (voice + backing)[:, None], voice[:, None], backing[:, None]
    gains = (.95, .18) if scene == 'offcentre' else (.75, .75)
    vocal = voice[:, None] * np.array(gains)
    # All instruments are centred; location alone cannot identify the voice.
    accompaniment = np.repeat(backing[:, None], 2, axis=1)
    return vocal + accompaniment, vocal, accompaniment


def si_sdr(estimate, reference):
    estimate = estimate.mean(axis=1) if estimate.ndim == 2 else estimate
    reference = reference.mean(axis=1) if reference.ndim == 2 else reference
    estimate = estimate - estimate.mean(); reference = reference - reference.mean()
    target = reference * (estimate @ reference) / max(reference @ reference, 1e-20)
    return float(10 * np.log10(max(target @ target, 1e-20) / max((estimate - target) @ (estimate - target), 1e-20)))


def quality(estimate, reference, backing, mixed):
    voice = reference.mean(axis=1); music = backing.mean(axis=1)
    gains = np.linalg.lstsq(np.stack((voice, music), axis=1), estimate.mean(axis=1), rcond=None)[0]
    return {'siSdrDb': si_sdr(estimate, reference), 'inputSiSdrDb': si_sdr(mixed, reference),
            'improvementDb': si_sdr(estimate, reference) - si_sdr(mixed, reference),
            'voiceGain': float(gains[0]), 'musicGain': float(gains[1]),
            'relativeMusicRejectionDb': float(20 * np.log10(max(abs(gains[0]), 1e-12) / max(abs(gains[1]), 1e-12)))}
