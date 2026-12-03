pragma Singleton
import QtQuick

// Per-window palette roles: preferences can override the application scheme without changing the desktop.
QtObject {
    readonly property int controlHeight: 32
    readonly property int compactHeight: 28
    readonly property int rowHeight: 40
    readonly property int spaceXS: 4
    readonly property int spaceS: 6
    readonly property int spaceM: 8
    readonly property int spaceL: 12
    readonly property int spaceXL: 16
    readonly property int radiusS: 4
    readonly property int radiusM: 6
    readonly property int radiusL: 8
    readonly property int radiusXL: 12
    readonly property int bodySize: 14
    readonly property int smallSize: 12
    readonly property int captionSize: 11
    readonly property int titleSize: 18
    readonly property int focusWidth: 2
    readonly property int iconSize: 18

    function mix(a: color, b: color, amount: real): color {
        return Qt.rgba(a.r + (b.r - a.r) * amount, a.g + (b.g - a.g) * amount,
                       a.b + (b.b - a.b) * amount, a.a + (b.a - a.a) * amount)
    }
    function luminance(value: color): real {
        function linear(x) { return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4) }
        return 0.2126 * linear(value.r) + 0.7152 * linear(value.g) + 0.0722 * linear(value.b)
    }
    function readableAccent(candidate: color, base: color, night: bool): color {
        const a = luminance(candidate), b = luminance(base)
        return candidate.a === 1 && (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) >= 3
               ? candidate : defaultAccent(night)
    }
    function canvas(night: bool): color { return night ? "#171717" : "#f7f7f8" }
    function paper(night: bool): color { return night ? "#232323" : "#ffffff" }
    function secondary(night: bool): color { return night ? "#2c2c2c" : "#f0f0f1" }
    function foreground(night: bool): color { return night ? "#f4f4f4" : "#202124" }
    function secondaryText(night: bool): color { return night ? "#b8b9bb" : "#595b60" }
    function separator(night: bool): color { return night ? "#525355" : "#cccdcf" }
    function defaultAccent(night: bool): color { return night ? "#65b6f4" : "#086fa6" }
    function linkInk(night: bool): color { return night ? "#86c8f8" : "#096897" }
    function visitedInk(night: bool): color { return night ? "#d1b5ed" : "#744d8c" }
    function isDark(p): bool { return p.window.hslLightness < p.windowText.hslLightness }
    function surface(p): color { return p.window }
    function raised(p): color { return p.base }
    function subtle(p): color { return p.alternateBase }
    function ink(p): color { return p.text }
    function muted(p): color { return p.placeholderText }
    function accent(p): color { return p.highlight }
    function onAccent(p): color { return p.highlightedText }
    function line(p): color { return p.mid }
    function hover(p): color { return mix(raised(p), ink(p), isDark(p) ? 0.12 : 0.055) }
    function pressed(p): color { return mix(raised(p), ink(p), isDark(p) ? 0.18 : 0.11) }
    function selected(p): color { return mix(raised(p), accent(p), isDark(p) ? 0.28 : 0.22) }
    function face(p, hovered: bool, down: bool, enabled: bool): color {
        return !enabled ? subtle(p) : down ? pressed(p) : hovered ? hover(p) : raised(p)
    }
    function outline(p, focused: bool): color { return focused ? accent(p) : line(p) }
}
