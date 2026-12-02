import { inflateSync } from 'node:zlib';
import { limits, PackError, requirePack } from './manifest.js';

// Complete static-PNG validation for the frozen mascot/behavior.json limits.
// PNG safety techniques also referenced in dsh-go app/lib/pets/pet_png.dart:
// CRC, exact bounded zlib, Adam7, palette bounds and no APNG or trailing bytes.
const signature = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
const crcTable = new Uint32Array(256);
for (let i = 0; i < crcTable.length; i++) {
  let value = i;
  for (let bit = 0; bit < 8; bit++) value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
  crcTable[i] = value;
}

function crc32(bytes: Uint8Array): number {
  let crc = 0xffffffff;
  for (const byte of bytes) crc = crcTable[(crc ^ byte) & 255] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

function inflate(data: Buffer, cap: number): Buffer {
  requirePack(cap > 0, 'size', 'PNG decompression budget exceeded');
  try {
    const result = inflateSync(data, { maxOutputLength: cap, info: true }) as unknown as {
      buffer: Buffer;
      engine: { bytesWritten: number };
    };
    requirePack(result.engine.bytesWritten === data.length, 'invalid', 'Trailing PNG zlib data');
    return result.buffer;
  } catch (error) {
    if (error !== null && typeof error === 'object' && 'code' in error) {
      if (error.code === 'ERR_BUFFER_TOO_LARGE') throw new PackError('size', 'PNG decompression budget exceeded');
      if (error.code === 'Z_DATA_ERROR' || error.code === 'Z_BUF_ERROR') throw new PackError('invalid', 'Corrupt PNG zlib member');
    }
    throw error;
  }
}

function metadataSize(kind: string, data: Buffer, remaining: number): number {
  const end = data.indexOf(0);
  requirePack(end >= 1 && end <= 79, 'invalid', 'Invalid PNG metadata keyword');
  let at = end + 1, compressed = false;
  if (kind === 'iCCP' || kind === 'zTXt') {
    requirePack(data[at++] === 0, 'invalid', 'Invalid PNG compression method');
    compressed = true;
  } else if (kind === 'iTXt') {
    requirePack(at + 2 <= data.length && data[at] <= 1 && data[at + 1] === 0, 'invalid', 'Invalid PNG international text');
    compressed = data[at] === 1;
    at += 2;
    const language = data.indexOf(0, at);
    const translated = language < 0 ? -1 : data.indexOf(0, language + 1);
    requirePack(language >= at && translated > language, 'invalid', 'Invalid PNG international text');
    at = translated + 1;
  }
  const bytes = data.subarray(at);
  if (compressed) return inflate(bytes, Math.min(remaining, limits.metadataChunkBytes)).length;
  requirePack(bytes.length <= remaining, 'size', 'PNG metadata budget exceeded');
  return bytes.length;
}

function paeth(a: number, b: number, c: number): number {
  const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
  return pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
}

export function validatePng(bytes: Buffer): { width: number; height: number } {
  requirePack(bytes.length <= limits.imageBytes, 'size', 'PNG byte limit exceeded');
  requirePack(bytes.length >= 45 && bytes.subarray(0, 8).equals(signature) && bytes.readUInt32BE(8) === 13 && bytes.toString('ascii', 12, 16) === 'IHDR', 'invalid', 'Expected a complete PNG');
  const width = bytes.readUInt32BE(16), height = bytes.readUInt32BE(20);
  requirePack(width > 0 && height > 0 && width <= limits.side && height <= limits.side && width * height * 4 <= limits.decodedBytes, 'size', 'PNG pixel limit exceeded');
  const depth = bytes[24], color = bytes[25], interlace = bytes[28];
  const depths: Record<number, readonly number[]> = { 0: [1, 2, 4, 8, 16], 2: [8, 16], 3: [1, 2, 4, 8], 4: [8, 16], 6: [8, 16] };
  const channels: Record<number, number> = { 0: 1, 2: 3, 3: 1, 4: 2, 6: 4 };
  requirePack(depths[color]?.includes(depth) && bytes[26] === 0 && bytes[27] === 0 && interlace <= 1, 'invalid', 'Unsupported PNG encoding');
  const chunks: Buffer[] = [];
  let at = 8, palette = 0, metadata = 0, ended = false, sawData = false, dataEnded = false, transparency = false;
  while (at < bytes.length) {
    requirePack(at + 12 <= bytes.length, 'invalid', 'Truncated PNG chunk');
    const length = bytes.readUInt32BE(at);
    requirePack(length <= bytes.length - at - 12, 'invalid', 'Truncated PNG chunk');
    const kindBytes = bytes.subarray(at + 4, at + 8);
    const kind = kindBytes.toString('latin1');
    requirePack(/^[A-Za-z]{2}[A-Z][A-Za-z]$/.test(kind), 'invalid', 'Invalid PNG chunk type');
    requirePack(crc32(bytes.subarray(at + 4, at + 8 + length)) === bytes.readUInt32BE(at + 8 + length), 'invalid', 'PNG CRC mismatch');
    requirePack(!['acTL', 'fcTL', 'fdAT'].includes(kind), 'invalid', 'Animated PNG is not static artwork');
    requirePack(kind !== 'IHDR' || at === 8, 'invalid', 'Duplicate PNG header');
    requirePack((kindBytes[0] & 32) !== 0 || ['IHDR', 'PLTE', 'IDAT', 'IEND'].includes(kind), 'invalid', 'Unknown PNG critical chunk');
    const data = bytes.subarray(at + 8, at + 8 + length);
    if (['iCCP', 'zTXt', 'iTXt', 'tEXt'].includes(kind)) metadata += metadataSize(kind, data, limits.metadataTotalBytes - metadata);
    if (kind === 'PLTE') {
      requirePack(!sawData && !transparency && palette === 0 && color !== 0 && color !== 4 && length > 0 && length <= 768 && length % 3 === 0, 'invalid', 'Invalid PNG palette');
      palette = length / 3;
      requirePack(color !== 3 || palette <= 2 ** depth, 'invalid', 'PNG palette exceeds bit depth');
    }
    if (kind === 'tRNS') {
      requirePack(!sawData && !transparency && ((color === 0 && length === 2) || (color === 2 && length === 6) || (color === 3 && palette > 0 && length > 0 && length <= palette)), 'invalid', 'Invalid PNG transparency');
      transparency = true;
    }
    if (kind === 'IDAT') {
      requirePack(!dataEnded && (color !== 3 || palette > 0), 'invalid', 'Invalid PNG image-data order');
      sawData = true;
      chunks.push(data);
    } else if (sawData) {
      dataEnded = true;
    }
    at += length + 12;
    if (kind === 'IEND') {
      requirePack(length === 0 && at === bytes.length, 'invalid', 'Trailing PNG data');
      ended = true;
      break;
    }
  }
  requirePack(ended && sawData, 'invalid', 'Incomplete PNG');
  const bits = channels[color] * depth;
  const passes: { width: number; height: number; stride: number }[] = [];
  const grids = interlace === 0 ? [[0, 0, 1, 1]] : [[0, 0, 8, 8], [4, 0, 8, 8], [0, 4, 4, 8], [2, 0, 4, 4], [0, 2, 2, 4], [1, 0, 2, 2], [0, 1, 1, 2]];
  let expected = 0;
  for (const [x, y, dx, dy] of grids) {
    const w = width <= x ? 0 : Math.ceil((width - x) / dx);
    const h = height <= y ? 0 : Math.ceil((height - y) / dy);
    if (!w || !h) continue;
    const stride = Math.ceil(w * bits / 8);
    expected += (stride + 1) * h;
    passes.push({ width: w, height: h, stride });
  }
  const decoded = inflate(chunks.length === 1 ? chunks[0] : Buffer.concat(chunks), expected);
  requirePack(decoded.length === expected, 'invalid', 'PNG scanline size mismatch');
  let rowAt = 0;
  for (const pass of passes) {
    // Non-indexed pixels permit every sample value. Indexed pixels additionally
    // need actual unfiltering to detect references outside the declared palette.
    let previous = color === 3 ? Buffer.alloc(pass.stride) : undefined;
    let current = color === 3 ? Buffer.allocUnsafe(pass.stride) : undefined;
    for (let row = 0; row < pass.height; row++) {
      const filter = decoded[rowAt++];
      requirePack(filter <= 4, 'invalid', 'Invalid PNG scanline filter');
      if (previous && current) {
        for (let i = 0; i < pass.stride; i++) {
          const a = i ? current[i - 1] : 0, b = previous[i], c = i ? previous[i - 1] : 0;
          const predictor = filter === 0 ? 0 : filter === 1 ? a : filter === 2 ? b : filter === 3 ? Math.floor((a + b) / 2) : paeth(a, b, c);
          current[i] = (decoded[rowAt + i] + predictor) & 255;
        }
        const mask = (1 << depth) - 1;
        for (let x = 0; x < pass.width; x++) {
          const bit = x * depth;
          requirePack(((current[bit >>> 3] >>> (8 - depth - (bit & 7))) & mask) < palette, 'invalid', 'PNG pixel exceeds palette');
        }
        [previous, current] = [current, previous];
      }
      rowAt += pass.stride;
    }
  }
  return { width, height };
}
