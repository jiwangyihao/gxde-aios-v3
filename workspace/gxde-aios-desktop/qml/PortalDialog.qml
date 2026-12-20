import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

GX.GXAbstractDialog {
    id: dialog
    default property alias bodyData: body.data
    property alias footerData: actions.data
    property bool information: false
    property int preferredWidth: 440
    property int preferredHeight: 260
    property int minReadingHeight: 196
    property Item opener: null
    property bool decided: false
    signal accepted()
    signal rejected()
    enableBlurWindow: false
    windowRadius: 12
    shadowRadius: 16
    shadowOffset: Qt.point(0, 3)
    closeOnEscape: active
    modality: Qt.WindowModal
    // XCB shows this button implicitly; request it without replacing the SDK's platform flags.
    Component.onCompleted: flags |= Qt.WindowMinimizeButtonHint
    frameWidth: Math.max(1, Math.min(preferredWidth, Screen.desktopAvailableWidth - 2 * shadowRadius,
                                    transientParent ? Math.max(300, transientParent.width - 2 * Metrics.spaceM) : preferredWidth))
    frameHeight: Math.max(1, Math.min(preferredHeight, Screen.desktopAvailableHeight - 2 * shadowRadius,
                                     transientParent ? Math.max(minReadingHeight, transientParent.height - 2 * Metrics.spaceM) : preferredHeight))

    function openReader(source: Item) {
        // An accessibility action can open a reader while its parent window is inactive.
        if (!visible) opener = source
        open()
    }
    function accept() {
        if (!visible || decided) return
        decided = true
        accepted()
        close()
    }
    function reject() { if (visible) close() }
    onOpened: {
        decided = false
        if (!opener) opener = transientParent.activeFocusItem
        const screen = transientParent.screen
        if (!screen) return
        x = Math.max(screen.virtualX, Math.min(x, screen.virtualX + screen.width - width))
        y = Math.max(screen.virtualY, Math.min(y, screen.virtualY + screen.height - height))
    }
    onClosed: {
        const owner = transientParent
        let target = opener
        opener = null
        if (!decided) rejected()
        decided = true
        if (!owner?.visible) return
        if (!target?.visible || !target.enabled || target.Window.window !== owner)
            target = owner.contentItem.nextItemInFocusChain(true)
        if (!target?.visible || !target.enabled || target === owner.contentItem) return
        owner.requestActivate()
        if (target instanceof DeskActionTile) {
            owner.returnedFactoryAction = target
            Qt.callLater(owner.restoreReaderFocus)
        } else {
            target.forceActiveFocus(Qt.BacktabFocusReason)
        }
    }
    frameData: [
        Connections {
            target: dialog.transientParent
            function onVisibleChanged() { if (!dialog.transientParent.visible && dialog.visible) dialog.close() }
        },
        Rectangle {
            id: surface
            anchors.fill: parent
            radius: dialog.frameRadius
            color: GX.GxdePalette.dialogBackground
            readonly property color lineColor: Qt.alpha(GX.GxdePalette.text, GX.GxdePalette.dark ? 0.27 : 0.22)
            Keys.onEscapePressed: event => {
                event.accepted = dialog.active && event.modifiers === Qt.NoModifier
                if (event.accepted) dialog.reject()
            }
            Rectangle {
                id: cap
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                height: bar.barHeight
                topLeftRadius: surface.radius; topRightRadius: surface.radius
                color: GX.GxdePalette.dark ? "#303238" : "#edf1f6"
                GX.GXTitleBar {
                    id: bar
                    anchors.fill: parent
                    targetWindow: dialog
                    barHeight: 34
                    backgroundTransparent: true
                    menuVisible: false
                    aboutVisible: false
                    quitVisible: false
                    // The stock caption reserves icon space even for an iconless dialog.
                    fixCenterPos: true
                    customAlignment: 0
                    customItem: Text {
                        text: bar.title
                        textFormat: Text.PlainText
                        font.family: bar.font.family
                        font.pixelSize: Metrics.smallSize
                        color: GX.GxdePalette.text
                        rightPadding: Metrics.spaceS // Balance GXTitleBar's leading inset.
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                }
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Qt.alpha(GX.GxdePalette.text, 0.13) }
            }
            Rectangle {
                id: badge
                visible: dialog.information
                x: Metrics.spaceL; y: body.y
                width: 28; height: 28; radius: 14
                color: GX.GxdePalette.dark ? "#34445d" : "#dfebfa"
                AppGlyph { anchors.centerIn: parent; width: 20; height: 20; glyph: "about"; color: GX.GxdePalette.dark ? "#b6d6ff" : "#346397" }
            }
            Item {
                id: body
                anchors.top: cap.bottom; anchors.bottom: footer.top
                anchors.right: parent.right; anchors.left: dialog.information ? badge.right : parent.left
                anchors.margins: Metrics.spaceL
            }
            Rectangle {
                id: footer
                anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                height: actions.implicitHeight + 2 * Metrics.spaceS
                bottomLeftRadius: surface.radius; bottomRightRadius: surface.radius
                color: GX.GxdePalette.dark ? "#292b30" : "#f3f5f8"
                Rectangle { width: parent.width; height: 1; color: Qt.alpha(GX.GxdePalette.text, 0.12) }
                RowLayout {
                    id: actions
                    anchors.right: parent.right; anchors.rightMargin: Metrics.spaceL
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Metrics.spaceS
                }
            }
            Rectangle {
                anchors.fill: parent
                radius: parent.radius
                color: "transparent"
                border.width: dialog.frameRadius ? 1 : 2
                border.color: surface.lineColor
            }
        }
    ]
}
