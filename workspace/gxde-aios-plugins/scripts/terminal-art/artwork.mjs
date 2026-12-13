// SPDX-License-Identifier: MIT
// Original pixel drawings by GXDE AIOS contributors. Coordinates are in the
// 31 × 30 visible terminal window, before the renderer's transparent gutters.
export const characters = {
  sprout: { name: '芽灯 / Sproutlight', colors: ['#15475a', '#127e79', '#26bc8c', '#90ed99', '#edffb0'] },
  skiff:  { name: '星梭 / Star Skiff', colors: ['#373365', '#514eaf', '#778af8', '#6cdaff', '#cff9ff'] },
  bell:   { name: '暖铃 / Bellbud', colors: ['#702e54', '#b34855', '#ff7851', '#ffb54e', '#ffe998'] },
}

export function paletteFor(character, dark = false) {
  const [d, b, m, h, l] = characters[character].colors
  return {
    k: dark ? '#958ddd' : '#222441', d, b, m, h, l,
    f: dark ? '#261d50' : '#fff4d6', w: '#fffef8', e: dark ? '#fff4c4' : '#252040',
    a: '#ffd453', o: '#f77a40', r: '#ff6887', t: '#ffb69c', c: '#41e3d8',
  }
}

// Key, image-slot frame count, tempo (ms), caption. The last two gestures
// belong only to the image-capable skin. Both tracks take the same beats.
export const score = [
  ['idle', 21, 156, '呼吸'], ['idle-look', 13, 114, '环顾'], ['idle-spout', 11, 94, '喷泉'],
  ['swim', 8, 120, '巡游'], ['sleeping', 6, 340, '打盹'], ['waking', 11, 82, '醒来'],
  ['thinking', 17, 138, '思索'], ['typing', 14, 86, '打字'], ['notification', 8, 126, '提醒'],
  ['error', 10, 110, '出错'], ['happy', 11, 100, '欢呼'], ['music', 8, 144, '跟拍'],
  ['conducting', 12, 97, '指挥'], ['building', 24, 90, '搭建'], ['compacting', 10, 112, '收拢'],
  ['carrying', 8, 122, '搬运'], ['poke-left', 11, 62, '轻触左侧'], ['poke-right', 11, 62, '轻触右侧'],
  ['tickle', 14, 64, '挠痒'], ['drag', 10, 89, '提起'],
  ['smile-hearts', 16, 78, '比心'], ['thumbs-up', 13, 93, '赞许'],
]

export function beat(character, tempo, frame, count) {
  // Sproutlight leans into the downbeat; the skiff lingers on the turnaround.
  const accents = character === 'sprout' ? [5, 4, 3, 4] : [4, 3, 4, 5]
  return Math.round(tempo * accents[frame % 4] / 4) + (frame === count - 1 ? Math.floor(tempo / 2) : 0)
}

function paper() {
  const pixels = Array.from({ length: 30 }, () => Array(31).fill('.'))
  function bar(x, y, width, color) {
    if (x < 0 || x + width > 31 || y < 0 || y >= 30 || width < 1) {
      throw new RangeError(`Stroke outside the drawing: ${x},${y} +${width}`)
    }
    pixels[y].fill(color, x, x + width)
  }
  function dot(x, y, color) { bar(x, y, 1, color) }
  function box(x, y, width, height, color, bevel = 0) {
    for (let i = 0; i < height; i++) {
      const cut = Math.max(0, bevel - Math.min(i, height - 1 - i))
      bar(x + cut, y + i, width - cut * 2, color)
    }
  }
  function line(x, y, endX, endY, color) {
    const steps = Math.max(1, Math.abs(endX - x), Math.abs(endY - y))
    for (let i = 0; i <= steps; i++) {
      dot(x + Math.round((endX - x) * i / steps), y + Math.round((endY - y) * i / steps), color)
    }
  }
  function spark(x, y, color, radius = 1) {
    bar(x - radius, y, 2 * radius + 1, color)
    line(x, y - radius, x, y + radius, color)
    dot(x, y, 'w')
  }
  function heart(x, y) {
    bar(x - 2, y - 2, 2, 'r'); bar(x + 1, y - 2, 2, 'r')
    box(x - 3, y - 1, 7, 2, 'r'); dot(x - 2, y - 1, 'w')
    bar(x - 2, y + 1, 5, 'r'); bar(x - 1, y + 2, 3, 'r'); dot(x, y + 3, 'r')
  }
  return { bar, dot, box, line, spark, heart, rows: () => pixels.map(row => row.join('')) }
}

// Each silhouette is drawn around (x, y), the bridge of the eyes.
function sproutlight({ box, bar, dot, line }, x, y, lean) {
  // Twin leaves, a lacquered rim, and a pleated lantern that glows from below.
  line(x, y - 6, x + lean, y - 10, 'k')
  for (const side of [-1, 1]) {
    const u = x + lean + side * 3
    const v = y - 12 + (side === 1 ? 1 : 0)
    box(u - 3, v, 7, 4, 'k', 1); box(u - 2, v + 1, 5, 2, side === 1 ? 'm' : 'h')
    dot(u + side, v + 1, 'l'); dot(u - side * 2, v + 3, 'b')
  }
  box(x - 5, y - 8, 11, 4, 'k', 1); bar(x - 3, y - 7, 7, 'a')
  box(x - 9, y - 6, 19, 15, 'k', 4); box(x - 8, y - 5, 17, 13, 'b', 3)
  box(x - 7, y - 5, 15, 12, 'm', 3); bar(x - 4, y - 5, 9, 'h')
  for (const side of [-1, 1]) line(x + side * 4, y + 4, x + side * 3, y + 7, 'h')
  box(x - 5, y + 7, 11, 3, 'k', 1); bar(x - 3, y + 8, 7, 'a')
  bar(x - 1, y + 9, 3, 'o'); dot(x, y + 10, 'a')
}

function starSkiff({ box, bar, dot, line, spark }, x, y, tilt) {
  // Swept solar sails, diamond beacon, and an indigo prow with a brass keel.
  for (const side of [-1, 1]) {
    const tip = y - 6 + side * tilt
    for (let i = 0; i < 6; i++) {
      const col = x + side * (12 - i)
      line(col, tip + i, col, tip + 3 + i * 2, 'k')
      if (i > 0) line(col, tip + i + 1, col, tip + 2 + i * 2, i < 3 ? 'h' : 'b')
    }
    dot(x + side * 11, tip + 2, 'w')
  }
  box(x - 9, y - 7, 19, 15, 'k', 4); box(x - 8, y - 6, 17, 13, 'b', 3)
  box(x - 7, y - 6, 15, 12, 'm', 3); bar(x - 4, y - 6, 9, 'h')
  box(x - 3, y - 11, 7, 7, 'k', 3); box(x - 2, y - 10, 5, 5, 'o', 2)
  spark(x, y - 8, 'a', 2)
  for (let i = 0; i <= 4; i++) {
    bar(x - 8 + 2 * i, y + 5 + i, 17 - i * 4, 'k')
    if (i < 4) bar(x - 6 + 2 * i, y + 5 + i, 13 - i * 4, i === 0 ? 'h' : 'b')
  }
  bar(x - 2, y + 6, 5, 'a'); bar(x - 1, y + 7, 3, 'o'); dot(x, y + 8, 'o')
}

function bellbud({ box, bar, dot }, x, y) {
  // Enamel bell with a tied ribbon, flared lip and swinging clapper.
  box(x - 2, y + 6, 5, 5, 'k', 1); box(x - 1, y + 7, 3, 3, 'a', 1)
  box(x - 9, y - 8, 19, 15, 'k', 5); box(x - 8, y - 7, 17, 14, 'b', 4)
  box(x - 7, y - 7, 15, 12, 'h', 4); bar(x - 3, y - 6, 7, 'l')
  box(x - 11, y + 4, 23, 5, 'k', 2); box(x - 10, y + 5, 21, 3, 'm', 1)
  bar(x - 8, y + 5, 17, 'a'); bar(x - 7, y + 6, 4, 'l')
  for (const side of [-1, 1]) {
    const u = x + side * 4
    box(u - 3, y - 11, 7, 6, 'k', 1); box(u - 2, y - 10, 5, 4, 'r', 1)
    dot(u + side, y - 9, 'w'); dot(u - side, y - 8, 'd')
  }
  box(x - 2, y - 10, 5, 5, 'k', 1); box(x - 1, y - 9, 3, 3, 'c', 1)
}

function face({ box, bar, dot }, x, y, expression, look) {
  box(x - 7, y - 4, 15, 9, 'd', 3); box(x - 6, y - 3, 13, 7, 'f', 2)
  for (const side of [-1, 1]) {
    const eye = x + 3 * side + look
    bar(x + side * 5 - (side === 1 ? 1 : 0), y + 1, 2, 't')
    if (expression === 'sleep') bar(eye - 1, y, 3, 'e')
    else if (expression === 'smile') {
      dot(eye - 1, y, 'e'); dot(eye, y - 1, 'e'); dot(eye + 1, y, 'e')
    } else if (expression === 'dizzy') {
      dot(eye, y - 1, 'e'); dot(eye - side, y, 'e'); dot(eye, y + 1, 'e')
    } else {
      box(eye - (side === -1 ? 1 : 0), y - 2, 2, 3, 'e'); dot(eye, y - 2, 'w')
    }
  }
  if (expression === 'smile') {
    bar(x - 1, y + 1, 3, 'e'); dot(x, y + 2, 'r')
  } else if (expression === 'surprise' || expression === 'dizzy') box(x, y + 1, 1, 2, 'e')
  else if (expression === 'sleep') dot(x, y + 2, 'b')
  else { dot(x - 1, y + 1, 'e'); dot(x, y + 2, 'e'); dot(x + 1, y + 1, 'e') }
}

// Landmarks on a loop are integers, so no clock, randomness or platform
// trigonometry affects the output. Draw in layers so hands can hold props.
export function draw(character, key, index, count) {
  const page = paper()
  const { bar, line, box, spark, dot, heart } = page
  const step = Math.floor(index * 16 / count)
  const wave = offset => [0, 1, 1, 2, 2, 2, 1, 1, 0, -1, -1, -2, -2, -2, -1, -1][(step + offset) % 16]
  const sway = Math.sign(wave(0)), bob = Math.sign(wave(4))
  const side = key === 'poke-left' ? -1 : key === 'poke-right' ? 1 : 0
  let x = 15, y = 16 + sway, look = 0, lift = 0, expression = 'open'
  switch (key) {
    case 'idle': if (index === count - 3) expression = 'sleep'; break
    case 'idle-look': look = sway; x += sway; break
    case 'idle-spout': y = 18; expression = 'smile'; break
    case 'swim': x += wave(0); y = 16 + bob; look = bob; break
    case 'sleeping': y = 18 + (index < 3 ? 1 : 0); expression = 'sleep'; break
    case 'waking': y = 17 + wave(10); lift = 3; expression = step < 5 ? 'sleep' : 'surprise'; break
    case 'thinking': look = -1; lift = 1; break
    case 'notification': expression = 'surprise'; lift = 3; break
    case 'error': x += index % 2 ? -1 : 1; expression = 'dizzy'; break
    case 'happy': case 'thumbs-up': case 'smile-hearts':
      expression = 'smile'; y = 15 + wave(4); lift = 4; break
    case 'music': case 'conducting': x += sway; lift = 3; expression = 'smile'; break
    case 'compacting': y = 16 + wave(4); break
    case 'carrying': y = 18; lift = 5; break
    case 'poke-left': case 'poke-right':
      x -= side * (step < 5 ? 2 : step < 10 ? 1 : 0); look = side
      expression = step < 7 ? 'surprise' : 'smile'; break
    case 'tickle': x += index % 2 ? 1 : -1; expression = 'dizzy'; lift = 4; break
    case 'drag': x += sway; y = 14 + bob; expression = 'surprise'; lift = 5; break
    case 'typing': case 'building': y = 15 + sway; break
    default: throw new Error(`Unknown gesture ${key}`)
  }
  if (character === 'sprout') sproutlight(page, x, y, sway)
  else if (character === 'bell') bellbud(page, x, y)
  else starSkiff(page, x, y, sway)
  face(page, x, y, expression, look)
  for (const sign of [-1, 1]) {
    const handX = x + sign * 9, handY = y + 4 - lift + sign * bob
    box(handX - 2, handY - 2, 5, 5, 'k', 1)
    box(handX - 1, handY - 1, 3, 3, 'h', 1); dot(handX, handY - 1, 'w')
  }
  switch (key) {
    case 'idle': case 'idle-look': case 'waking': case 'happy': case 'tickle': {
      const turn = Math.floor(index * 24 / count)
      const u = turn < 12 ? 3 : 27, v = 5 + 2 * (turn < 12 ? turn : 23 - turn)
      spark(u, v, key === 'tickle' ? 'r' : 'a', 1 + (index % 3 === 0 ? 1 : 0))
      spark(30 - u, 29 - v, 'c'); break
    }
    case 'idle-spout':
      for (const sign of [-1, 1]) {
        const u = (index + (sign === 1 ? 4 : 0)) % 11
        spark(15 + sign * (u + 1), 2 + Math.floor((u - 4) ** 2 / 5), 'c')
      }
      break
    case 'swim':
      for (let i = 0; i < 3; i++) bar(1 + (index + i * 9) % 25, 26 + i, 5, i === 1 ? 'h' : 'b')
      break
    case 'sleeping': {
      const u = 23 + index, v = 8 - index
      bar(u - 1, v - 1, 3, 'h'); dot(u, v, 'h'); bar(u - 1, v + 1, 3, 'h')
      dot(u - 3, v + 2, 'c'); break
    }
    case 'thinking':
      for (let i = 0; i < 3; i++) {
        const phase = (index + i * 5) % count
        box(2 + i * 4, 4 - Math.floor(phase / 5), 3, 3, phase < 6 ? 'a' : 'h', 1)
      }
      break
    case 'typing':
      box(5, 22, 21, 7, 'k', 1); box(6, 23, 19, 5, 'b')
      for (let i = 0; i < 14; i++) bar(7 + (i % 7) * 3, i < 7 ? 24 : 26, 1, i === index ? 'a' : 'l')
      box(6 + (index % 7) * 3, index < 7 ? 23 : 25, 3, 3, 'a', 1); break
    case 'notification': case 'error': {
      const u = key === 'error' ? 4 : 26, v = 5 + wave(0)
      box(u - 3, v - 3, 7, 8, 'k', 2); box(u - 2, v - 2, 5, 6, key === 'error' ? 'r' : 'a', 1)
      if (key === 'error') {
        line(u - 1, v - 1, u + 1, v + 1, 'k'); line(u - 1, v + 1, u + 1, v - 1, 'k')
      } else { line(u, v - 1, u, v + 1, 'k'); dot(u, v + 3, 'k') }
      spark(30 - u, index + 3, 'a'); break
    }
    case 'music': case 'conducting': {
      const v = 3 + index
      box(2, v + 2, 3, 2, 'r'); line(4, v - 1, 4, v + 2, 'r'); bar(4, v - 1, 3, 'r')
      if (key === 'conducting') line(x + 9, y, 27 + wave(0), 5 + wave(4), 'a')
      else spark(26, 11 - index, 'a', 2)
      break
    }
    case 'building':
      for (let i = 0; i <= index; i++) {
        const row = Math.floor(i / 8)
        box(3 + (i % 8) * 3 + row % 2, 27 - row * 2, 3, 2, 'k')
        bar(3 + (i % 8) * 3 + row % 2, 27 - row * 2, 2, i === index ? 'a' : 'h')
      }
      break
    case 'compacting':
      for (const sign of [-1, 1]) {
        const u = 15 + sign * (12 - index)
        bar(u - 2, 26, 5, 'a'); line(u, 24, u - sign * 2, 26, 'a'); line(u, 28, u - sign * 2, 26, 'a')
      }
      break
    case 'carrying': {
      const u = 15 + sway
      box(u - 6, 1, 13, 8, 'k', 1); box(u - 5, 2, 11, 6, 'o'); bar(u - 5, 2, 11, 'a')
      box(u - 1, 2, 3, 6, 'l'); dot(u - 4 + index, 6, 'w'); break
    }
    case 'poke-left': case 'poke-right':
      spark(15 + 12 * side, 18 - index, 'r', 2); dot(15 + side * 10, 20 - index, 'a'); break
    case 'drag':
      line(15, 0, x, y - 9, 'a'); bar(x - 2, y - 9, 5, 'a')
      bar(6 + index, 27, 9, 'b'); bar(9 + index, 28, 3, 'd'); break
    case 'smile-hearts':
      heart(4, 19 - index); heart(26, 19 - (index + 8) % 16); break
    case 'thumbs-up': {
      const v = 10 + wave(4)
      box(22, v, 8, 7, 'k', 1); box(24, v - 4, 4, 6, 'k', 1)
      box(23, v + 1, 6, 5, 'a', 1); box(25, v - 3, 2, 5, 'a'); bar(26, v + 3, 3, 'o')
      spark(4, 16 - index, 'c', 2); break
    }
  }
  return page.rows()
}
