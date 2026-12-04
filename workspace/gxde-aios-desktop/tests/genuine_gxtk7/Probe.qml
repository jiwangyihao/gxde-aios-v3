import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX

// Consumers of the original exports, not local implementations or aliases.
GX.GXMainWindow {
    id: window
    objectName: "gx7-probe-main"
    title: "GXTK7 genuine probe"
    width: 840
    height: 600
    visible: true
    aboutActionVisible: false
    backgroundActionVisible: false

    property bool probeReady: false
    property bool settingsRoundTrip: false
    property int optionChanges: 0
    property bool settingsOpened: false
    property bool dialogOpened: false
    readonly property string probeEvidence: JSON.stringify({
        caseName: probeCase,
        requestedTheme: probeTheme,
        isDark: GX.GxdeTheme.isDark,
        followSystem: GX.GxdeTheme.followSystem,
        systemDark: GX.GxdeTheme.systemDark,
        textColor: String(GX.GxdePalette.text),
        windowColor: String(GX.GxdePalette.window),
        settingsRoundTrip: settingsRoundTrip,
        optionChanges: optionChanges,
        settingsOpened: settingsOpened,
        dialogOpened: dialogOpened,
        decorated: decorated,
        compositorFrame: compositorFrame,
        blurActive: blurActive
    })

    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(parent.width - 64, 620)
        spacing: 22
        GX.Label {
            text: "Original GXTK7 controls"
            font.pixelSize: 26
            Layout.alignment: Qt.AlignHCenter
        }
        GX.Label {
            text: "GXMainWindow · GxdeTheme · GXSettingsDialog · GXAbstractDialog"
            wrapMode: Text.Wrap
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
        }
        GX.TextField {
            objectName: "gx7-probe-textfield"
            text: "Disposable Linux X11 session"
            Layout.fillWidth: true
        }
        GX.Switch {
            text: "Dark appearance"
            checked: GX.GxdeTheme.isDark
            onToggled: GX.GxdeTheme.isDark = checked
        }
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            GX.Button {
                objectName: "gx7-probe-button"
                text: "Settings"
                onClicked: settingsDialog.open()
            }
            GX.Button {
                text: "Dialog"
                onClicked: abstractDialog.open()
            }
            // Also exercise automatic Qt Quick style selection, not only GX.*.
            Controls.Button {
                objectName: "gx7-probe-style-button"
                text: "Selected Qt style"
            }
        }
    }

    GX.GXSettingsDialog {
        id: settingsDialog
        objectName: "gx7-probe-settings"
        title: "GXTK7 genuine settings"
        transientParent: window
        settings: ({ groups: [{
            key: "general", name: "General", groups: [{
                key: "display", name: "Display", options: [
                    { key: "notify", type: "checkbox", text: "Show notifications", default: false },
                    { key: "name", type: "lineedit", name: "Name", default: "Isolated probe" },
                    { key: "size", type: "combobox", name: "Size", items: ["Small", "Large"], default: 0 },
                    { key: "scale", type: "slider", name: "Scale", min: 1, max: 4, default: 2 }
                ]
            }]
        }] })
        onOptionChanged: window.optionChanges += 1
        onOpened: window.settingsOpened = true
    }

    GX.GXAbstractDialog {
        id: abstractDialog
        objectName: "gx7-probe-dialog"
        title: "GXTK7 genuine dialog"
        transientParent: window
        frameWidth: 440
        frameHeight: 220
        onOpened: window.dialogOpened = true
        ColumnLayout {
            anchors.centerIn: parent
            spacing: 24
            GX.Label { text: "Content in GXAbstractDialog.frameData" }
            GX.Button {
                text: "Close"
                Layout.alignment: Qt.AlignHCenter
                onClicked: abstractDialog.close()
            }
        }
    }

    Component.onCompleted: Qt.callLater(function() {
        if (probeTheme === "system")
            GX.GxdeTheme.followSystem = true
        else
            GX.GxdeTheme.isDark = probeTheme === "dark"
        const key = "general.display.notify"
        const initial = settingsDialog.value(key)
        const originalDefault = settingsDialog.defaultValue(key)
        settingsDialog.setValue(key, true)
        const changed = settingsDialog.value(key)
        settingsDialog.restoreDefaults()
        settingsRoundTrip = initial === false && originalDefault === false
            && changed === true && settingsDialog.value(key) === false && optionChanges === 2
        if (probeCase === "settings") {
            settingsDialog.open()
            settingsDialog.scrollToGroup("general.display", false)
        } else if (probeCase === "dialog") {
            abstractDialog.open()
        }
        probeReady = true
    })
}
