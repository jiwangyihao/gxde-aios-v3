// SPDX-License-Identifier: GPL-3.0-or-later
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX

GX.GXMainWindow {
    id: root
    title: "GXTK7"
    visible: true
    width: 560
    height: 340
    minimumWidth: 530
    minimumHeight: 300
    backgroundActionVisible: false
    aboutActionVisible: false
    enableBlurWindow: glass.checked
    windowRadius: smallCorners.checked ? 8 : 12

    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(364, parent.width - 48)
        spacing: 22

        RowLayout {
            spacing: 12
            GX.Label { text: qsTr("外观"); Layout.fillWidth: true }
            GX.RadioButton {
                objectName: "theme-follow"
                text: qsTr("跟随系统")
                checked: GX.GxdeTheme.followSystem
                onClicked: GX.GxdeTheme.followSystem = true
            }
            GX.RadioButton {
                objectName: "theme-light"
                text: qsTr("浅色")
                checked: !GX.GxdeTheme.followSystem && !GX.GxdeTheme.isDark
                onClicked: GX.GxdeTheme.isDark = false
            }
            GX.RadioButton {
                objectName: "theme-dark"
                text: qsTr("深色")
                checked: !GX.GxdeTheme.followSystem && GX.GxdeTheme.isDark
                onClicked: GX.GxdeTheme.isDark = true
            }
        }
        RowLayout {
            spacing: 12
            GX.Label { id: glassLabel; text: qsTr("毛玻璃"); Layout.fillWidth: true }
            GX.Label {
                text: !glass.checked ? qsTr("已关闭") : root.blurActive
                      ? qsTr("已请求系统模糊") : qsTr("当前使用不透明背景")
            }
            GX.Switch {
                id: glass
                objectName: "window-blur"
                Accessible.name: glassLabel.text
                Layout.preferredWidth: implicitIndicatorWidth
            }
        }
        RowLayout {
            spacing: 12
            GX.Label { id: cornerLabel; text: qsTr("小圆角"); Layout.fillWidth: true }
            GX.Label { text: qsTr("%1 DIP").arg(root.windowRadius) }
            GX.Switch {
                id: smallCorners
                objectName: "small-corners"
                Accessible.name: cornerLabel.text
                Layout.preferredWidth: implicitIndicatorWidth
            }
        }
        RowLayout {
            GX.Label { text: qsTr("窗口尺寸"); Layout.fillWidth: true }
            GX.Label {
                text: qsTr("%1 × %2 DIP  ·  缩放 %3%")
                        .arg(root.width).arg(root.height).arg(Math.round(Screen.devicePixelRatio * 100))
            }
        }
    }
}
