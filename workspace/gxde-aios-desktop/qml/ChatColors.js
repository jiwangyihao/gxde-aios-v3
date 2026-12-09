.pragma library

function luminance(c) {
    function linear(x) { return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4) }
    return 0.2126 * linear(c.r) + 0.7152 * linear(c.g) + 0.0722 * linear(c.b)
}

function errorInk(palette) {
    return luminance(palette.text) > luminance(palette.window) ? "#ffabb3" : "#992b39"
}

// The reading surface is opaque even when the compositor supplies window material.
// Only an explicitly selected picture shines through the canvas.
function canvas(dark, picture) {
    return dark ? (picture ? "#c71c1c1e" : "#151515") : (picture ? "#d1ffffff" : "#ffffff")
}

function sidebar(dark, picture, material) {
    if (picture) return dark ? "#73202022" : "#73f7f7f8"
    if (material) return dark ? "#f5171717" : "#f5f7f7f8"
    return dark ? "#171717" : "#f7f7f8"
}

function detailFill(dark) { return dark ? "#212121" : "#f7f7f8" }
function detailEdge(dark) { return dark ? "#393939" : "#e3e3e3" }

function secondaryInk(dark) { return dark ? "#d1d4d8" : "#4b5158" }
