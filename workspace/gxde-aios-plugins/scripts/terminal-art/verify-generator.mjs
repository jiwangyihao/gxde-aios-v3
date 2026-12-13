// SPDX-License-Identifier: MIT
// The fixed 0.20.2 package layout, independent of the drawing score.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const imageCounts = {
  building: 24, carrying: 8, compacting: 10, conducting: 12, drag: 10, error: 10,
  happy: 11, idle: 21, 'idle-look': 13, 'idle-spout': 11, music: 8, notification: 8,
  'poke-left': 11, 'poke-right': 11, sleeping: 6, 'smile-hearts': 16, swim: 8,
  thinking: 17, 'thumbs-up': 13, tickle: 14, typing: 14, waking: 11,
}
export const portraits = {
  'whale-girl': [[464, 464], [472, 496]],
  'claude-girl': [[1024, 1024], [1024, 1024]],
  'codex-girl': [[628, 628], [628, 628]],
}
export const digest = bytes => createHash('sha256').update(bytes).digest('hex')
export const frameFile = i => `${String(i).padStart(2, '0')}.png`
const manifest = 'terminal-art.json'
const generator = fileURLToPath(new URL('./generate.mjs', import.meta.url))

function expectedFiles() {
  const paths = [
    'assets/terminal-art/LICENSE', 'assets/plugin-icon.svg', 'assets/whale-girl/whale-girl-dark.png',
    'assets/deepy/README.md', 'assets/deepy/frames.json', 'assets/whaleGirl/README.md',
    'assets/whaleGirl/frames.json', 'assets/whaleGirl/img/timings.json',
    'lib/types/components/claudeGirlSprite.js', 'lib/types/components/whaleGirlSprite.js',
  ]
  for (const slot of Object.keys(portraits)) paths.push(`assets/${slot}/${slot}.png`, `assets/${slot}/${slot}-happy.png`)
  for (const [key, count] of Object.entries(imageCounts)) {
    for (let i = 0; i < count; i++) paths.push(`assets/whaleGirl/img/${key}/${frameFile(i)}`)
  }
  return paths.sort()
}

function build(cwd, output, success) {
  const child = spawnSync(process.execPath, [generator, output], { cwd, encoding: 'utf8', timeout: 15000 })
  assert.ifError(child.error)
  assert.equal(child.signal, null)
  if (success) assert.equal(child.status, 0, child.stderr)
  else {
    assert.notEqual(child.status, 0)
    assert.match(child.stderr, /absolute, empty, non-symlink/)
  }
}

// Check the exact installed bytes against a clean rebuild, not merely against
// a potentially stale or self-consistent package manifest.
export function verifyKit(installed) {
  const work = mkdtempSync(join(realpathSync(tmpdir()), 'terminal-art-'))
  try {
    const clean = join(work, 'clean')
    mkdirSync(clean)
    if (!installed) {
      const outside = join(work, 'outside')
      mkdirSync(outside)
      symlinkSync(outside, join(work, 'alias'), 'dir')
      build(work, 'clean', false)
      build(work, join(work, 'alias'), false)
      assert.deepEqual(readdirSync(outside), [])
      writeFileSync(join(outside, 'keep'), 'prior contents')
      build(work, outside, false)
      assert.deepEqual(readdirSync(outside), ['keep'])
      assert.equal(readFileSync(join(outside, 'keep'), 'utf8'), 'prior contents')
      installed = join(work, 'second')
      mkdirSync(installed)
      build(work, installed, true)
    }
    build(work, clean, true)
    const bytes = readFileSync(join(clean, manifest))
    const { schemaVersion, files } = JSON.parse(bytes)
    assert.equal(schemaVersion, 1)
    assert.deepEqual(files.map(f => f.path), expectedFiles())
    const outputs = readdirSync(clean, { recursive: true }).filter(path => !lstatSync(join(clean, path)).isDirectory())
    assert.deepEqual(outputs.sort(), [...expectedFiles(), manifest].sort())
    assert.deepEqual(readFileSync(join(installed, manifest)), bytes)
    for (const file of files) {
      const path = join(installed, file.path)
      assert.ok(lstatSync(path).isFile(), file.path)
      assert.equal(digest(readFileSync(path)), file.sha256, file.path)
      assert.equal(digest(readFileSync(join(clean, file.path))), file.sha256, file.path)
      assert.equal(file.author, 'GXDE AIOS contributors')
      assert.equal(file.license, 'MIT')
      assert.match(file.source, /^workspace\/gxde-aios-plugins\/scripts\/terminal-art\/(artwork|generate)\.mjs$/)
    }
    const license = readFileSync(join(installed, 'assets/terminal-art/LICENSE'), 'utf8')
    assert.match(license, /Copyright \(c\) 2026 GXDE AIOS contributors/)
    assert.ok(license.includes('sublicense') && license.includes('OTHER DEALINGS IN THE\nSOFTWARE.'))
    return { files: files.length, manifestSha256: digest(bytes) }
  } finally {
    rmSync(work, { recursive: true, force: true })
  }
}

if (import.meta.main) console.log(JSON.stringify(verifyKit()))
