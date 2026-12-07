import QtQuick
import Gxde.Desktop 1.0 as App
import QtQuick.Layouts
import QtTest
import QtQuick.Controls.Gxde 1.0 as GX
import "../../qml/ChatColors.js" as Colors
import "../../qml/ShellMetrics.js" as Metrics

GX.Pane {
    id: page
    width: 540; height: 460
    background: Rectangle { color: Qt.tint(GX.GxdePalette.window, GX.GxdePalette.settingsTile) }
    App.SurfaceCard {
        id: card
        anchors.fill: parent; anchors.margins: Metrics.spaceXL
        ColumnLayout {
            anchors.fill: parent
            GX.Label { text: qsTr("控件预览"); font.pixelSize: Metrics.titleSize }
            GX.TextField { id: entry; Layout.fillWidth: true; placeholderText: qsTr("输入名称") }
            GX.ComboBox { id: choice; model: ["One", "Two", "Three"] }
            GX.CheckBox { id: option; text: "Keep original" }
            GX.Switch { id: toggle; text: "Dark"; onToggled: GX.GxdeTheme.isDark = checked }
            RowLayout {
                GX.Button { id: reset; text: "Reset"; onClicked: entry.clear() }
                GX.Button { id: accept; highlighted: true; text: "Apply"; onClicked: receipt.text = entry.text }
                App.ActionIconButton { id: attach; glyph: "attach"; text: "Attach original" }
            }
            Row {
                Repeater {
                    model: ["file", "text", "link", "drag", "window"]
                    App.AppGlyph { required property string modelData; glyph: modelData; width: 30; height: 30 }
                }
            }
            GX.Label { id: receipt; textFormat: Text.PlainText }
            Item { Layout.fillHeight: true }
        }
    }
    TestCase {
        name: "NativeSharedControls"
        when: windowShown
        property bool systemBefore
        property bool darkBefore
        function initTestCase() {
            systemBefore = GX.GxdeTheme.followSystem
            darkBefore = GX.GxdeTheme.isDark
        }
        function cleanupTestCase() {
            GX.GxdeTheme.isDark = darkBefore
            GX.GxdeTheme.followSystem = systemBefore
        }
        function init() {
            GX.GxdeTheme.isDark = false; toggle.checked = false; option.checked = false; choice.currentIndex = 0
            entry.clear(); receipt.text = ""; mouseMove(page, 1, 1)
            entry.forceActiveFocus(Qt.TabFocusReason)
        }
        function paintedCardFill() {
            const image = grabImage(page)
            const point = card.mapToItem(page, 4, card.height / 2)
            const y = Math.floor(point.y)
            const fill = image.pixel(Math.floor(point.x), y)
            compare(fill, image.pixel(2, y), "An ordinary frame must show its containing surface")
            return fill
        }
        function test_controlsFollowWindowAndKeepNativeKeys() {
            const day = paintedCardFill()
            keyClick(Qt.Key_X); keyClick(Qt.Key_2); compare(entry.text, "x2")
            accept.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space); compare(receipt.text, "x2")
            option.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space); compare(option.checked, true)
            choice.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Down); compare(choice.currentText, "Two")
            toggle.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space); tryCompare(GX.GxdeTheme, "isDark", true)
            tryVerify(() => !Qt.colorEqual(paintedCardFill(), day))
            verify(Colors.luminance(entry.color) > Colors.luminance(Qt.tint(paintedCardFill(), entry.background.color)))
            keyClick(Qt.Key_Space); tryCompare(GX.GxdeTheme, "isDark", false)
            tryVerify(() => Qt.colorEqual(paintedCardFill(), day))
            verify(Colors.luminance(entry.color) < Colors.luminance(Qt.tint(paintedCardFill(), entry.background.color)))
            reset.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space); compare(entry.text, "")
            keyClick(Qt.Key_Backtab)
        }
        function test_namedTooltipOnFocusAndHover() {
            const hint = Array.from(attach.data).find(item => item instanceof GX.ToolTip)
            verify(hint !== undefined, "The focusable icon must show its own accessible tooltip")
            compare(attach.Accessible.name, "Attach original"); compare(hint.text, attach.Accessible.name)
            attach.forceActiveFocus(Qt.TabFocusReason); tryCompare(hint, "opened", true, 1800)
            entry.forceActiveFocus(Qt.TabFocusReason); tryCompare(hint, "visible", false)
            mouseMove(attach, attach.width / 2, attach.height / 2); tryCompare(hint, "opened", true, 1800)
            mouseMove(page, 1, 1); tryCompare(hint, "visible", false)
        }
    }
}
