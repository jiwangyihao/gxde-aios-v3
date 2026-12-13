// SPDX-License-Identifier: MIT
// Run with Node 24: node generate.mjs /absolute/path/to/an/empty/directory
import { createHash } from 'node:crypto'
import { lstatSync, mkdirSync, readdirSync, realpathSync, writeFileSync } from 'node:fs'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import { crc32, deflateSync } from 'node:zlib'
import { beat, characters, draw, paletteFor, score } from './artwork.mjs'

const author = 'GXDE AIOS contributors'
const sourceDir = 'workspace/gxde-aios-plugins/scripts/terminal-art'
const license = `MIT License

Copyright (c) 2026 ${author}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
`

// A new folded star in a two-tone navigation ring. No fonts or external links.
const icon = `<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <title>GXDE AIOS · Star Skiff</title>
  <circle cx="64" cy="64" r="57" fill="#222441"/>
  <path fill="#6cdaff" d="M19 49 46 62 64 88 82 62 109 49 98 81 64 108 30 81Z"/>
  <path fill="#778af8" d="M30 81 64 94 98 81 64 108Z"/>
  <path fill="#ffd453" d="M64 17 72 40 94 49 72 57 64 79 56 57 34 49 56 40Z"/>
  <path fill="#fffef8" d="M64 33 68 45 80 49 68 52 64 64 60 52 48 49 60 45Z"/>
</svg>
`

function chunk(type, bytes) {
  const out = Buffer.alloc(12 + bytes.length)
  out.writeUInt32BE(bytes.length)
  out.write(type, 4, 4, 'ascii')
  bytes.copy(out, 8)
  out.writeUInt32BE(crc32(out.subarray(4, -4)), out.length - 4)
  return out
}

function rgb(hex) {
  return [1, 3, 5].map(i => Number.parseInt(hex.slice(i, i + 2), 16))
}

// Indexed PNG: index zero alone is transparent. Copy whole scanlines when
// enlarging a pixel; there is no font, external codec or input image.
function png(rows, palette, width, height) {
  const header = Buffer.alloc(13)
  header.writeUInt32BE(width); header.writeUInt32BE(height, 4)
  header[8] = 8; header[9] = 3
  const indices = { '.': 0 }
  const colors = [0, 0, 0]
  for (const [code, hex] of Object.entries(palette)) {
    indices[code] = colors.length / 3
    colors.push(...rgb(hex))
  }
  const stride = width + 1
  const data = Buffer.alloc(stride * height)
  for (let y = 0; y < rows.length; y++) {
    const top = Math.floor(y * height / rows.length) * stride
    const bottom = Math.floor((y + 1) * height / rows.length) * stride
    const row = rows[y]
    for (let x = 0; x < row.length; x++) {
      const index = indices[row[x]]
      if (index === undefined) throw new Error(`Unknown color ${row[x]}`)
      data.fill(index, top + 1 + Math.floor(x * width / row.length), top + 1 + Math.floor((x + 1) * width / row.length))
    }
    data.fill(data.subarray(top, top + stride), top + stride, bottom)
  }
  return Buffer.concat([
    Buffer.from('89504e470d0a1a0a', 'hex'), chunk('IHDR', header), chunk('PLTE', Buffer.from(colors)),
    chunk('tRNS', Buffer.from([0])), chunk('IDAT', deflateSync(data)), chunk('IEND', Buffer.alloc(0)),
  ])
}

function sprite(prefix, rows, palette) {
  // The spare right column of the 31-wide window is always transparent.
  const cells = rows.map(row => Array.from(row.slice(0, 30), code => code === '.' ? null : rgb(palette[code])))
  return `// SPDX-License-Identifier: MIT\n// Copyright (c) 2026 ${author}\n` +
    `export const ${prefix}_COLS = 30\nexport const ${prefix}_SPRITE_ROWS = 30\n` +
    `export const ${prefix}_SPRITE = [\n${cells.map(row => `  ${JSON.stringify(row)},`).join('\n')}\n]\n`
}

function generate(root) {
  if (!isAbsolute(root) || !lstatSync(root).isDirectory() || realpathSync(root) !== resolve(root) || readdirSync(root).length) {
    throw new Error('Expected an absolute, empty, non-symlink output directory')
  }
  const files = []
  const created = new Set(['.'])
  function createDirectory(dir) {
    if (created.has(dir)) return
    createDirectory(dirname(dir))
    mkdirSync(join(root, dir))
    created.add(dir)
  }
  function emit(path, data, origin = 'artwork.mjs') {
    createDirectory(dirname(path))
    writeFileSync(join(root, path), data, { flag: 'wx' })
    files.push({ path, sha256: createHash('sha256').update(data).digest('hex'), license: 'MIT', source: `${sourceDir}/${origin}`, author })
  }
  emit('assets/terminal-art/LICENSE', license, 'generate.mjs')
  emit('assets/plugin-icon.svg', icon, 'generate.mjs')
  for (const [skin, character] of [['deepy', 'sprout'], ['whaleGirl', 'skiff']]) {
    const dir = `assets/${skin}`
    const palette = paletteFor(character)
    const timings = {}
    const animations = []
    for (const [key, count, tempo, title] of score) {
      if (skin === 'deepy' && (key === 'smile-hearts' || key === 'thumbs-up')) continue
      const frames = []
      for (let i = 0; i < count; i++) {
        const dur = beat(character, tempo, i, count)
        const rows = draw(character, key, i, count)
        frames.push({ dur, rows: rows.map(row => `.....${row}......`) })
        if (skin === 'whaleGirl') {
          const file = `${String(i).padStart(2, '0')}.png`
          emit(`${dir}/img/${key}/${file}`, png(rows, palette, 301, 288))
          ;(timings[key] ??= []).push({ dur, file })
        }
      }
      animations.push({ key, title, frames })
    }
    emit(`${dir}/frames.json`, JSON.stringify({ size: [42, 30], palette, animations }) + '\n')
    if (skin === 'whaleGirl') emit(`${dir}/img/timings.json`, JSON.stringify(timings) + '\n')
    emit(`${dir}/README.md`, `# ${characters[character].name}\n\n` +
      `Original geometric animation and timing by ${author}. ` +
      `Generated from ${sourceDir}/artwork.mjs with generate.mjs. ` +
      `The package path is a renderer interface, not the name of the artwork.\n\n` +
      `Copyright (c) 2026 ${author}. [MIT](../terminal-art/LICENSE).\n`, 'generate.mjs')
  }
  for (const [slot, character, size, prefix] of [
    ['whale', 'skiff', 464, 'WHALE_GIRL'], ['claude', 'bell', 1024, 'CLAUDE_GIRL'], ['codex', 'sprout', 628],
  ]) {
    const path = `assets/${slot}-girl/${slot}-girl`
    const palette = paletteFor(character)
    const normal = draw(character, 'idle', 0, 21)
    const happy = draw(character, 'happy', 5, 11)
    emit(`${path}.png`, png(normal, palette, size, size))
    emit(`${path}-happy.png`, slot === 'whale' ? png(happy, palette, 472, 496) : png(happy, palette, size, size))
    if (slot === 'whale') emit(`${path}-dark.png`, png(normal, paletteFor(character, true), size, size))
    if (prefix) emit(`lib/types/components/${slot}GirlSprite.js`, sprite(prefix, normal, palette))
  }
  files.sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : 0)
  writeFileSync(join(root, 'terminal-art.json'), JSON.stringify({ schemaVersion: 1, files }, null, 2) + '\n', { flag: 'wx' })
}

if (process.argv.length !== 3) throw new Error('Usage: node generate.mjs ABSOLUTE_EMPTY_DIRECTORY')
generate(process.argv[2])
