// SPDX-License-Identifier: MIT
// Linux acceptance for a read-only, packaged dsh-tui. The child uses the
// installed Ink root and stdin parser. Only its private PTY peer speaks SGR
// mouse, DA1, cell-size and Kitty replies; no component handlers are called.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { isAbsolute, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { stripVTControlCharacters } from 'node:util'
import { inflateSync } from 'node:zlib'
import { digest, frameFile, imageCounts, portraits, verifyKit } from './verify-generator.mjs'

const [, , root, mode] = process.argv
assert.ok(root && isAbsolute(root), 'Usage: node verify-renderer.mjs ABSOLUTE_INSTALLED_DSH_TUI')
const read = path => readFileSync(join(root, path))
const pkg = JSON.parse(read('package.json'))
assert.equal(pkg.name, '@deepseek-harness-tui/dsh-tui')
assert.equal(pkg.version, '0.20.2')
const load = name => import(pathToFileURL(join(root, 'lib/types', `${name}.js`)))
const companion = name => load(`components/sidePanel/companion/${name}`)
const marker = '\x1b]777;gxde-art;'
const signal = event => process.stdout.write(marker + JSON.stringify(event) + '\x07')
const grid = rows => rows.map(row => stripVTControlCharacters(row)).join('\n')

async function inspectAssets() {
  const sharp = await (await load('dsh-adapter/sharp')).loadSharp()
  assert.ok(sharp, 'The installed PNG decoder is unavailable')
  const deepy = await companion('deepy')
  const skins = await companion('skins')
  const images = skins.loadWhaleGirlImageKit()
  assert.deepEqual(images.canvas, { width: 301, height: 288 })
  assert.deepEqual(Object.keys(images.byKey).sort(), Object.keys(imageCounts).sort())
  const tracks = {}
  const hashes = {}
  async function decode(file, width, height) {
    const { data, info } = await sharp(read(`assets/${file}`), { failOn: 'error' }).ensureAlpha().raw().toBuffer({ resolveWithObject: true })
    assert.deepEqual([info.width, info.height, info.channels], [width, height, 4], file)
    assert.equal(data.length, width * height * 4)
    let opaque = 0
    for (let i = 3; i < data.length; i += 4) opaque += data[i] === 255 ? 1 : 0
    assert.ok(opaque > 0 && opaque < width * height && data[3] === 0, file)
    return data
  }
  for (const kit of [deepy.loadDeepyKit(), deepy.loadWhaleGirlKit()]) {
    const raster = kit.id === 'whaleGirl'
    const keys = Object.keys(imageCounts).filter(key => raster || !['smile-hearts', 'thumbs-up'].includes(key))
    assert.deepEqual(Object.keys(kit.byKey).sort(), keys.sort())
    const mapped = raster ? skins.WHALE_GIRL_SEMANTIC_ANIMATION : deepy.DEEPY_SEMANTIC_ANIMATION
    for (const key of [...Object.values(mapped), ...deepy.DEEPY_IDLE_ROTATION]) assert.ok(kit.byKey[key], key)
    let total = 0
    for (const [key, animation] of Object.entries(kit.byKey)) {
      assert.equal(animation.frames.length, imageCounts[key], key)
      const ansi = deepy.renderedDeepyAnimation(kit, key)
      const timing = images.byKey[key]
      if (raster) {
        assert.equal(timing.frames.length, animation.frames.length)
        assert.equal(timing.totalMs, animation.totalMs)
        hashes[key] = []
      }
      const distinct = new Set()
      let start = 0
      for (const [i, { rows, dur }] of animation.frames.entries()) {
        assert.ok(Number.isSafeInteger(dur) && dur > 0)
        assert.equal(rows.length, 30)
        assert.ok(rows.every(row => row.length === 42 && row.startsWith('.....') && row.endsWith('......')), key)
        assert.equal(ansi[i].length, 15)
        assert.match(grid(ansi[i]), /[▀▄]/u)
        distinct.add(rows.join(''))
        for (const ms of [start, start + dur - 1, start + animation.totalMs]) {
          assert.equal(deepy.frameAt(animation, ms), i)
          if (raster) assert.equal(skins.whaleGirlImageFrameIndexAt(timing, ms), i)
        }
        start += dur
        if (!raster) continue
        assert.deepEqual(timing.frames[i], { dur, file: frameFile(i) })
        const bytes = await decode(`whaleGirl/img/${key}/${frameFile(i)}`, 301, 288)
        hashes[key].push(digest(bytes))
        // The visible 31-column fallback must represent this exact image, not
        // just an animation with the same number of frames and durations.
        for (let y = 0; y < 30; y++) for (let x = 0; x < 31; x++) {
          const p = (Math.floor((y + 0.5) * 288 / 30) * 301 + Math.floor((x + 0.5) * 301 / 31)) * 4
          const rgb = kit.palette[rows[y][x + 5]]
          if (rgb ? bytes[p + 3] !== 255 || rgb.some((c, j) => c !== bytes[p + j]) : bytes[p + 3] !== 0) {
            assert.fail(`Image/letter mismatch: ${key}/${i} at ${x},${y}`)
          }
        }
      }
      assert.ok(distinct.size > 1, `Static gesture: ${key}`)
      assert.equal(start, animation.totalMs)
      total += animation.frames.length
    }
    tracks[kit.id] = { keys: keys.length, frames: total }
  }
  const portrait = await load('components/maidPortrait')
  const slots = {}
  for (const [brand, slot] of Object.entries({ deepseek: 'whale-girl', claude: 'claude-girl', codex: 'codex-girl' })) {
    const assets = portrait.portraitAssetsOf(brand)
    assert.equal(assets.dir, slot)
    const pair = await portrait.loadMaidPortraits(assets)
    assert.ok(pair, slot)
    const [normal, happy] = portraits[slot]
    await decode(`${slot}/${assets.normal}`, ...normal)
    await decode(`${slot}/${assets.happy}`, ...happy)
    assert.equal(pair.normal.width, pair.happy.width)
    assert.equal(pair.normal.height, pair.happy.height)
    slots[brand] = [digest(pair.normal.data), digest(pair.happy.data)]
    assert.notEqual(...slots[brand])
  }
  assert.equal(new Set(Object.values(slots).flat()).size, 6)
  await decode('whale-girl/whale-girl-dark.png', 464, 464)
  const icon = await sharp(read('assets/plugin-icon.svg')).ensureAlpha().raw().toBuffer({ resolveWithObject: true })
  assert.deepEqual([icon.info.width, icon.info.height], [128, 128])
  assert.equal(icon.data[3], 0)
  assert.equal(icon.data[(64 * 128 + 64) * 4 + 3], 255)
  return { tracks, slots, hashes }
}

// Consume actual APC transfers, including continuation chunks, independently
// of the renderer's frame tree. A query (a=q) is not an image transmission.
function readGraphics(output) {
  const byId = new Map(), placed = new Set()
  let current
  for (const [, header, payload] of output.matchAll(/\x1b_G([^;]*);([^\x1b]*)\x1b\\/g)) {
    const fields = Object.fromEntries(header.split(',').map(kv => kv.split('=')))
    if (fields.a === 'q' || fields.a === 'd') continue
    if (fields.a === 'p') {
      assert.ok(byId.has(fields.i), 'Placement without transmission')
      placed.add(byId.get(fields.i))
    } else if (fields.a === 't') {
      assert.equal(fields.f, '32')
      current = { ...fields, data: '' }
    }
    if (!current) continue
    current.data += payload
    if (fields.m === '1') continue
    const raw = Buffer.from(current.data, 'base64')
    const rgba = current.o === 'z' ? inflateSync(raw) : raw
    assert.equal(rgba.length, Number(current.s) * Number(current.v) * 4)
    byId.set(current.i, digest(rgba))
    current = undefined
  }
  assert.ok(!current, 'Incomplete terminal image')
  return placed
}

async function terminal(protocol) {
  const home = mkdtempSync(join(tmpdir(), 'gxde-terminal-'))
  try {
    const command = 'stty rows 40 cols 150; exec "$NODE" "$PROBE" "$PACKAGE" "$MODE"'
    const child = spawn('script', ['-qefc', command, '/dev/null'], {
      cwd: home, timeout: 20000,
      env: { PATH: '/usr/bin:/bin', SHELL: '/bin/sh', TERM: 'xterm-256color', COLORTERM: 'truecolor',
        HOME: home, DSH_HOME: join(home, 'dsh'), LANG: 'C.UTF-8', DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true',
        NODE: process.execPath, PROBE: import.meta.filename, PACKAGE: root, MODE: protocol },
    })
    let output = '', stderr = '', buffer = '', report
    child.stderr.setEncoding('utf8').on('data', text => { stderr += text })
    child.stdout.setEncoding('utf8').on('data', text => {
      output += text
      buffer += text
      // Keep a split query across writes. The DA1 response is Ink's barrier.
      const events = /\x1b_Gi=31,[^;]*a=q[^;]*;[^\x1b]*\x1b\\|\x1b\[(?:16t|14t|c)|\x1b\]777;gxde-art;([^\x07]*)\x07/g
      let consumed = 0
      for (const match of buffer.matchAll(events)) {
        const [sequence, message] = match
        consumed = match.index + sequence.length
        if (message) {
          const event = JSON.parse(message)
          if (event.mouse) child.stdin.write(event.mouse)
          else report = event
        } else if (sequence === '\x1b[c') child.stdin.write('\x1b[?62;1;6c')
        else if (sequence === '\x1b[16t') child.stdin.write('\x1b[6;16;8t')
        else if (sequence === '\x1b[14t') child.stdin.write('\x1b[4;640;1200t')
        else if (protocol === 'kitty') child.stdin.write('\x1b_Gi=31;OK\x1b\\')
      }
      buffer = buffer.slice(consumed).slice(-16384)
    })
    const status = await new Promise((resolve, reject) => {
      child.on('error', reject)
      child.on('close', (code, signal) => resolve({ code, signal }))
    })
    if (status.code !== 0 || !report?.observations) {
      throw new Error(`${protocol} PTY ${JSON.stringify(status)}: ${stderr} ${stripVTControlCharacters(output).slice(-1400)}`)
    }
    assert.ok(output.includes('\x1b[?1049h') && output.includes('\x1b[?1049l'))
    assert.ok(output.includes('\x1b[?1006h') && /[▀▄]/u.test(output))
    const placed = readGraphics(output)
    if (protocol === 'kitty') {
      assert.ok(placed.size >= 6)
      for (const { wire } of report.observations) if (wire) assert.ok(placed.has(wire), `Image not painted: ${wire}`)
    } else assert.equal(placed.size, 0)
    return { ...report, ...status, placedImages: placed.size, outputBytes: Buffer.byteLength(output), outputSha256: digest(output) }
  } finally {
    rmSync(home, { recursive: true, force: true })
  }
}

// Read the screen after Ink's renderer has swapped buffers. A successful
// mouse write, a mounted component, or a decoded file alone is not a paint.
async function exercise() {
  assert.ok(process.stdin.isTTY && process.stdout.isTTY)
  const graphics = mode === 'kitty'
  const assets = graphics ? await inspectAssets() : undefined
  const React = createRequire(join(root, 'package.json'))('react')
  const h = React.createElement
  const ui = await load('ui')
  const useStdin = (await load('ink/hooks/use-stdin')).default
  const instances = (await load('ink/instances')).default
  const { charInCellAt } = await load('ink/screen')
  const { fitTerminalImageSource } = await load('ink/terminal-image')
  const { LogoV2 } = await load('components/LogoV2')
  const { CompanionPanel } = await companion('CompanionPanel')
  const { SidePanelRuntimeContext } = await load('components/sidePanel/SidePanelRuntimeContext')
  const { applyCompanionSkin } = await load('tuiDisplayPrefs')
  const { renderSpriteRows } = await load('components/Whale')
  const { loadDeepyKit, loadWhaleGirlKit } = await companion('deepy')
  const { WHALE_GIRL_ROWS } = await load('components/WhaleGirl')
  const { CLAUDE_GIRL_ROWS } = await load('components/ClaudeGirl')
  assert.notEqual(grid(WHALE_GIRL_ROWS), grid(CLAUDE_GIRL_ROWS))
  const observations = []
  let check
  const app = await ui.createRoot({ patchConsole: false, onFrame: () => check?.() })
  const ink = instances.get(process.stdout)
  function Terminal({ children }) {
    const { setRawMode } = useStdin()
    React.useLayoutEffect(() => {
      setRawMode(true)
      return () => setRawMode(false)
    }, [setRawMode])
    return h(ui.AlternateScreen, null, children)
  }
  function show(node) { app.render(h(Terminal, null, node)) }
  function painted(label, match) {
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        check = undefined
        reject(new Error(`No matching paint for ${label} (protocol: ${ink.terminalImages.getProtocol() ?? 'text'})`))
      }, 3500)
      check = () => {
        const frame = ink.frontFrame
        const result = match(frame)
        if (!result) return
        clearTimeout(timeout)
        check = undefined
        observations.push({ label, ...result })
        resolve(result)
      }
      check()
    })
  }
  // Match the complete block grid on the front screen, independent of padding
  // or the logo's locale-dependent line count. ANSI escapes are not cells.
  function textPaint(frame, candidates) {
    if (frame.images?.length) return
    const { screen } = frame
    const lines = Array.from({ length: screen.height }, (_, y) => {
      let line = ''
      for (let x = 0; x < screen.width; x++) line += charInCellAt(screen, x, y) || ' '
      return line
    })
    for (const [index, rows] of candidates.entries()) {
      const pivot = rows.findIndex(row => /[▀▄]/u.test(row))
      assert.ok(pivot >= 0)
      for (let y = 0; y <= lines.length - rows.length; y++) {
        const x = lines[y + pivot].indexOf(rows[pivot])
        if (x < 0 || !rows.every((row, i) => lines[y + i].startsWith(row, x))) continue
        const visible = lines.slice(y, y + rows.length).map(line => line.slice(x, x + rows[0].length)).join('\n')
        return { x, y, index, cells: digest(visible) }
      }
    }
  }
  function imagePaint(frame, candidates) {
    if (frame.images?.length !== 1 || ink.terminalImages.getProtocol() !== 'kitty') return
    const { source, columns, rows, x, y, presentation } = frame.images[0]
    const rgba = digest(source.data)
    const index = candidates.indexOf(rgba)
    if (index < 0) return
    const fitted = fitTerminalImageSource(source, columns, rows, ink.terminalImages.getCellSize(), presentation)
    return { x, y, columns, rows, index, rgba, wire: digest(fitted.data) }
  }
  const mouse = (x, y, button, tail) => `\x1b[<${button};${x + 1};${y + 1}${tail}`
  function click(x, y) { signal({ mouse: mouse(x, y, 0, 'M') + mouse(x, y, 0, 'm') }) }
  function logo(brand, skin) {
    show(h(LogoV2, { key: `${brand}-${skin}`, brand, companionSkin: skin, whaleGirl: true,
      skipIntro: true, starred: true, starChance: 0, tip: 'GXDE AIOS', arrangement: 'column' }))
  }
  try {
    for (const brand of ['deepseek', 'claude', 'codex']) {
      // No companion override: this is LogoV2's actual portrait branch.
      logo(brand, 'whale')
      if (!graphics) {
        // The 0.20.2 renderer intentionally shares the deepseek and codex
        // fallback; it has two 30 × 30 letter modules, not three.
        const rows = grid(brand === 'claude' ? CLAUDE_GIRL_ROWS : WHALE_GIRL_ROWS).split('\n')
        await painted(`${brand}:fallback`, frame => textPaint(frame, [rows]))
      } else {
        const [normal, happy] = assets.slots[brand]
        const box = await painted(`${brand}:normal`, frame => imagePaint(frame, [normal]))
        click(box.x + Math.floor(box.columns / 2), box.y + Math.floor(box.rows / 2))
        const after = await painted(`${brand}:happy`, frame => imagePaint(frame, [happy]))
        assert.deepEqual([after.columns, after.rows], [box.columns, box.rows])
      }
    }
    for (const kit of [loadDeepyKit(), loadWhaleGirlKit()]) {
      const raster = graphics && kit.id === 'whaleGirl'
      const width = kit.id === 'deepy' ? 42 : 31
      const observe = (key, label = key, position) => {
        const grids = raster ? undefined : kit.byKey[key].frames.map(({ rows }) => {
          const visible = width === 42 ? rows : rows.map(row => row.slice(5, 36))
          return grid(renderSpriteRows(visible, kit.palette)).split('\n')
        })
        return painted(`${kit.id}:${label}`, frame => {
          const result = raster ? imagePaint(frame, assets.hashes[key]) : textPaint(frame, grids)
          if (result && (!position || position(result))) return result
        })
      }
      logo('deepseek', kit.id)
      const splash = await observe('idle', 'splash')
      click(splash.x + Math.floor(width / 2) - 4, splash.y + 7)
      await observe('poke-left', 'splash-poke')
      applyCompanionSkin(kit.id)
      const channel = { sessionId: 'art', version: 1, working: false, subagents: [], backgroundJobs: [] }
      show(h(SidePanelRuntimeContext.Provider, { value: { channel } },
        h(ui.Box, { width: 68, height: 32, flexDirection: 'column' },
          h(CompanionPanel, { width: 68, height: 32, visible: true, focused: true, key: kit.id }))))
      const home = await observe('idle', 'panel', p => p.y === 17)
      const x = home.x + Math.floor(width / 2), y = home.y + 7
      for (const [offset, key] of [[-5, 'poke-left'], [5, 'poke-right'], [0, 'tickle']]) {
        click(x + offset, y)
        await observe(key)
      }
      signal({ mouse: mouse(x, y, 0, 'M') + mouse(x + 4, y - 5, 32, 'M') })
      await observe('drag', 'drag', p => p.x === home.x + 4 && p.y === home.y - 5)
      signal({ mouse: mouse(x + 4, y - 5, 0, 'm') })
      await observe('idle', 'return', p => p.x === home.x && p.y === home.y)
    }
  } finally {
    // Ink installs its completion callback lazily. Subscribe before unmount.
    const exited = app.waitUntilExit()
    app.unmount()
    await exited
  }
  signal({ protocol: mode, tracks: assets?.tracks, observations })
}

if (mode === undefined) {
  const inventory = verifyKit(root)
  const text = await terminal('text')
  const kitty = await terminal('kitty')
  console.log(JSON.stringify({ version: pkg.version, node: process.version, inventory, text, kitty }))
} else {
  assert.ok(mode === 'text' || mode === 'kitty')
  await exercise()
}
