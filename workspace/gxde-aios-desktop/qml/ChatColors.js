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

function frame(dark) { return dark ? "#171717" : "#f7f7f8" }

function detailFill(dark) { return dark ? "#212121" : "#f7f7f8" }
function detailEdge(dark) { return dark ? "#20ffffff" : "#18000000" }

function secondaryInk(dark) { return dark ? "#d1d4d8" : "#4b5158" }

function primaryInk(dark) { return dark ? "#eeeeee" : "#111111" }
function captionInk(dark) { return dark ? secondaryInk(true) : "#858585" }
function hintInk(dark) { return dark ? "#a2a3a5" : "#b0b0b0" }
