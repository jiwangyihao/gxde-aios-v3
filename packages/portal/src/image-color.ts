import { setImmediate as yieldToHost } from 'node:timers/promises';
import { inlineImageTypes, mediaTypeFor } from './factory.js';
import { PortalError } from './types.js';

/** First raster frame, never a pathname, URL or embedded preview. RGB bin order resolves ties. */
export async function dominantColor(bytes: Buffer): Promise<string> {
  if (!Object.hasOwn(inlineImageTypes, mediaTypeFor('', bytes))) {
    throw new PortalError('invalid', 'Expected PNG, JPEG, WebP or GIF image bytes.');
  }
  const { default: sharp } = await import('sharp');
  let rgba: Buffer;
  try {
    rgba = await sharp(bytes, { pages: 1, failOn: 'warning', limitInputPixels: 16_777_216 })
      .toColourspace('srgb').ensureAlpha().raw({ depth: 'uchar' }).toBuffer();
  } catch {
    throw new PortalError('invalid', 'Cannot decode the original raster within the 16,777,216-pixel limit.');
  }
  // 4,096 bins; four exact integer sums per bin (alpha, r*a, g*a, b*a).
  const bins = new Float64Array(4096 * 4);
  for (let pos = 0; pos < rgba.length;) {
    const end = Math.min(pos + 1024 * 1024, rgba.length);
    for (; pos < end; pos += 4) {
      const a = rgba[pos + 3]!;
      if (a === 0) continue;
      const r = rgba[pos]!, g = rgba[pos + 1]!, b = rgba[pos + 2]!;
      const bin = (((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)) * 4;
      bins[bin] = bins[bin]! + a;
      bins[bin + 1] = bins[bin + 1]! + r * a;
      bins[bin + 2] = bins[bin + 2]! + g * a;
      bins[bin + 3] = bins[bin + 3]! + b * a;
    }
    if (pos < rgba.length) await yieldToHost();
  }
  let winner = 0;
  for (let bin = 4; bin < bins.length; bin += 4) if (bins[bin]! > bins[winner]!) winner = bin;
  const weight = bins[winner]!;
  if (!weight) throw new PortalError('invalid', 'A fully transparent image has no visible dominant color.');
  const channel = (i: number) => Math.round(bins[winner + i]! / weight).toString(16).padStart(2, '0');
  return ('#' + channel(1) + channel(2) + channel(3)).toUpperCase();
}
