import QtQuick

// All roles are local to the receiving window and inherited by its controls and popups.
Palette {
    id: colors
    required property QtObject target
    required property bool night
    property bool followingSystem: false
    property color systemAccent: Theme.defaultAccent(night)
    // Qt copies a palette when it is assigned. Reapply after the role bindings settle;
    // windows and controls inheriting target.palette then receive one coherent palette.
    function applyToTarget() { if (target) target.palette = colors }
    Component.onCompleted: applyToTarget()
    onTargetChanged: Qt.callLater(applyToTarget)
    onNightChanged: Qt.callLater(applyToTarget)
    onFollowingSystemChanged: Qt.callLater(applyToTarget)
    onSystemAccentChanged: Qt.callLater(applyToTarget)
    window: Theme.canvas(night)
    alternateBase: Theme.secondary(night)
    base: Theme.paper(night)
    windowText: Theme.foreground(night)
    text: windowText
    button: alternateBase
    buttonText: windowText
    placeholderText: Theme.secondaryText(night)
    highlight: followingSystem ? Theme.readableAccent(systemAccent, base, night) : Theme.defaultAccent(night)
    highlightedText: Theme.luminance(highlight) > 0.179 ? "#000000" : "#ffffff"
    accent: highlight
    link: Theme.linkInk(night)
    linkVisited: Theme.visitedInk(night)
    toolTipBase: base
    toolTipText: windowText
    light: Theme.mix(base, windowText, 0.05)
    midlight: Theme.mix(base, windowText, 0.12)
    mid: Theme.separator(night)
    dark: Theme.mix(base, windowText, 0.40)
    shadow: Qt.rgba(0, 0, 0, night ? 0.42 : 0.18)
    brightText: "#ffffff"
    disabled.windowText: placeholderText
    disabled.buttonText: placeholderText
    disabled.text: placeholderText
}
