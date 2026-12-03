import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import QtTest
import GxdeKit 1.0 as GX

// Run without a host: tst_qml -input tests/qml/tst_gxtk.qml
Controls.Pane {
    id: page
    width: 540; height: 460
    property bool night: false
    GX.WindowPalette { target: page; night: page.night }
    background: Rectangle { color: page.palette.window }
    GX.Card {
        id: card
        anchors.fill: parent; anchors.margins: GX.Theme.spaceXL
        ColumnLayout {
            anchors.fill: parent
            GX.Label { text: qsTr("控件预览"); font.pixelSize: GX.Theme.titleSize }
            GX.TextField { id: entry; Layout.fillWidth: true; placeholderText: qsTr("输入名称") }
            GX.ComboBox { id: choice; model: ["One", "Two", "Three"] }
            GX.CheckBox { id: option; text: "Keep original" }
            GX.Switch { id: toggle; text: "Dark"; onToggled: page.night = checked }
            RowLayout {
                GX.Button { id: reset; text: "Reset"; onClicked: entry.clear() }
                GX.PrimaryButton { id: accept; text: "Apply"; onClicked: receipt.text = entry.text }
                GX.IconButton { id: attach; glyph: "attach"; text: "Attach original" }
            }
            Row {
                Repeater {
                    model: ["file", "text", "link", "drag", "window"]
                    GX.Icon { required property string modelData; glyph: modelData; color: page.palette.text; width: 30; height: 30 }
                }
            }
            GX.Label { id: receipt; textFormat: Text.PlainText }
            Item { Layout.fillHeight: true }
        }
    }
    TestCase {
        name: "GxdeSharedKit"
        when: windowShown
        function init() {
            page.night = false; toggle.checked = false; option.checked = false; choice.currentIndex = 0
            entry.clear(); receipt.text = ""; mouseMove(page, 1, 1)
            entry.forceActiveFocus(Qt.TabFocusReason)
        }
        function test_controlsFollowWindowAndKeepNativeKeys() {
            const day = card.background.color.toString()
            keyClick(Qt.Key_X); keyClick(Qt.Key_2); compare(entry.text, "x2")
            accept.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space); compare(receipt.text, "x2")
            option.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space); compare(option.checked, true)
            choice.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Down); compare(choice.currentText, "Two")
            toggle.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space); tryCompare(page, "night", true)
            tryVerify(() => card.background.color.toString() !== day)
            compare(card.background.color, page.palette.base)
            verify(GX.Theme.luminance(entry.color) > GX.Theme.luminance(entry.background.color))
            keyClick(Qt.Key_Space); tryCompare(page, "night", false)
            tryVerify(() => card.background.color.toString() === day)
            verify(GX.Theme.luminance(entry.color) < GX.Theme.luminance(entry.background.color))
            reset.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space); compare(entry.text, "")
            keyClick(Qt.Key_Backtab)
        }
        function test_namedTooltipOnFocusAndHover() {
            const hint = Array.from(attach.data).find(item => item instanceof GX.ToolTip)
            verify(hint !== undefined, "Icon uses a GxdeKit tooltip, not a style-attached singleton")
            compare(attach.Accessible.name, "Attach original"); compare(hint.text, attach.Accessible.name)
            compare(hint.delay, 500)
            attach.forceActiveFocus(Qt.TabFocusReason); tryCompare(hint, "opened", true, 1800)
            compare(hint.background.color, page.palette.base)
            entry.forceActiveFocus(Qt.TabFocusReason); tryCompare(hint, "visible", false)
            mouseMove(attach, attach.width / 2, attach.height / 2); tryCompare(hint, "opened", true, 1800)
            mouseMove(page, 1, 1); tryCompare(hint, "visible", false)
        }
    }
}
