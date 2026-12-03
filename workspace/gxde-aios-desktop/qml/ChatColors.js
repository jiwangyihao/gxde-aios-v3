.pragma library

function luminance(c) {
    function linear(x) { return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4) }
    return 0.2126 * linear(c.r) + 0.7152 * linear(c.g) + 0.0722 * linear(c.b)
}

function errorInk(palette) {
    return luminance(palette.text) > luminance(palette.window) ? "#ffabb3" : "#992b39"
}
