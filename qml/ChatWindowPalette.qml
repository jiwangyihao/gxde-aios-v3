import QtQuick
import "ChatColors.js" as Colors

// Set the window palette, not QApplication's palette or the system theme. Controls,
// popups, text selection and the native Markdown renderer inherit these roles.
Palette {
    id: colors
    required property bool night
    required property bool followingSystem
    required property color systemAccent

    window: night ? "#20252c" : "#f8f9fb"
    alternateBase: night ? "#2d343e" : "#e9edf2"
    base: night ? "#191e25" : "#ffffff"
    windowText: night ? "#edf2f7" : "#182333"
    text: windowText
    button: night ? "#343e49" : "#e4e9ef"
    buttonText: windowText
    placeholderText: night ? "#bac5d1" : "#4b596a"
    highlight: followingSystem ? Colors.highlight(systemAccent, base, night) : (night ? "#92c6ff" : "#285f9c")
    highlightedText: Colors.onHighlight(highlight)
    accent: highlight
    link: night ? "#a5cfff" : "#185996"
    linkVisited: night ? "#d9b8fb" : "#70438d"
    toolTipBase: base
    toolTipText: windowText
    light: night ? "#596675" : "#ffffff"
    midlight: night ? "#495563" : "#e3e8ee"
    mid: night ? "#5f6c7d" : "#a6b2c0"
    dark: night ? "#10151b" : "#788594"
    shadow: night ? "#080b0e" : "#566374"
    brightText: "#ffffff"
    disabled.windowText: placeholderText
    disabled.buttonText: placeholderText
    disabled.text: placeholderText
}
