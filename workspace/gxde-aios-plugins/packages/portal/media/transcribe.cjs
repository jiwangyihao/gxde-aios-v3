'use strict';

// One confirmed file per process. Resolve the same native binding as the pinned
// Host worker, whose text-only API does not expose the first segment boundary.
const fs = require('node:fs');
const { createRequire } = require('node:module');
const { OfflineRecognizer, Vad } = createRequire(process.argv[2])('sherpa-onnx-node');
const { model, tokens, vad } = JSON.parse(process.argv[3]);
const rate = 16000;
const windowSize = 512;
const minSpeechDuration = 0.25;
const minSilenceDuration = 0.5;
const maxSpeechDuration = 30;
const cpu = { numThreads: 2, provider: 'cpu', debug: 0 };
const config = {
  featConfig: { sampleRate: rate, featureDim: 80 },
  modelConfig: { ...cpu, tokens, senseVoice: { model, language: 'auto', useInverseTextNormalization: 1 } },
};
const recognizer = new OfflineRecognizer(config);
const detector = new Vad({
  ...cpu, sampleRate: rate,
  sileroVad: { model: vad, threshold: 0.5, minSpeechDuration, minSilenceDuration, maxSpeechDuration, windowSize },
}, maxSpeechDuration + minSilenceDuration + 1);

// Keep the provider's 300 ms pre-roll unless it lands in a short digital
// pause after an isolated onset. Never create a segment or cross a long gap.
function firstSample(samples, start) {
  const cut = Math.max(0, start - 0.3 * rate);
  if (!cut || samples[cut] !== 0) return cut;
  let end = cut, next = cut;
  const gapLimit = minSilenceDuration * rate;
  while (end && cut - end < gapLimit && samples[end - 1] === 0) --end;
  while (next < samples.length && next - end < gapLimit && samples[next] === 0) ++next;
  if (next - end < windowSize || next - end >= gapLimit) return cut;

  // At most one extra second, starting on a complete burst, not halfway
  // through earlier audio. A click before speech is not a lost word.
  let onset = Math.max(0, cut - rate);
  if (onset && samples[onset - 1] !== 0) return cut;
  while (onset < end && samples[onset] === 0) ++onset;
  // Reject steady tones/noise: require a 6 dB energy change across full
  // VAD windows. A partial last window would make a steady tone look quiet.
  let active = 0, silence = 0, quiet = Infinity, loud = 0;
  for (let i = onset; i < end;) {
    const stop = Math.min(i + windowSize, end);
    let energy = 0;
    const full = stop - i === windowSize;
    for (; i < stop; ++i) {
      const sample = samples[i];
      if (sample !== 0) {
        ++active;
        silence = 0;
      } else if (++silence >= gapLimit) {
        return cut;
      }
      energy += sample * sample;
    }
    if (full && energy > 0) {
      quiet = Math.min(quiet, energy);
      loud = Math.max(loud, energy);
    }
  }
  if (active >= minSpeechDuration * rate && loud >= 4 * quiet) return onset;
  return cut;
}

function transcribe(samples) {
  // Match the provider's per-recording language setup. Constructor defaults
  // alone do not produce the same auto-language decoding in Sherpa 1.13.8.
  recognizer.setConfig(config);
  detector.reset();
  const texts = [];
  function drain() {
    while (!detector.isEmpty()) {
      const segment = detector.front();
      const start = texts.length ? segment.start : firstSample(samples, segment.start);
      const stream = recognizer.createStream();
      stream.acceptWaveform({ sampleRate: rate, samples: samples.subarray(start, segment.start + segment.samples.length) });
      recognizer.decode(stream);
      texts.push(recognizer.getResult(stream).text.trim());
      detector.pop();
    }
  }
  for (let offset = 0; offset < samples.length; offset += windowSize) {
    detector.acceptWaveform(samples.subarray(offset, offset + windowSize));
    drain();
  }
  detector.flush();
  drain();
  return texts.filter(Boolean).join(' ');
}

fs.writeSync(1, '1');
const pcm = fs.readFileSync(0);
if (pcm.length) {
  const input = new Int16Array(pcm.buffer, pcm.byteOffset, pcm.length / 2);
  const samples = new Float32Array(input.length);
  for (let i = 0; i < input.length; ++i) samples[i] = input[i] / 32768;
  process.stdout.write(transcribe(samples));
}
