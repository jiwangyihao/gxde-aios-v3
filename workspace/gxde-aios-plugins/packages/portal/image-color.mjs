#!/usr/bin/env node
import { dominantColor } from './dist/image-color.js';
import { imageByteLimit } from './dist/factory.js';
import { PortalError } from './dist/types.js';

if (process.argv.length !== 2 || process.stdin.isTTY) {
  console.error('Usage: gxde-image-color < image');
  process.exitCode = 2;
} else {
  try {
    const chunks = [];
    let size = 0;
    for await (const chunk of process.stdin) {
      size += chunk.length;
      if (size > imageByteLimit) throw new PortalError('limit', 'Color analysis accepts images up to 20 MiB.');
      chunks.push(chunk);
    }
    const bytes = chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, size);
    console.log(await dominantColor(bytes));
  } catch (error) {
    console.error(error instanceof PortalError ? error.message : 'Local color analysis failed.');
    process.exitCode = 1;
  }
}
