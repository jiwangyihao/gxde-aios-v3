import QtQuick
import QtQuick.Layouts
import QtCore
import QtQuick.Controls.Gxde 1.0 as GX

// An application using the installed controls. No window/titlebar implementation
// is copied here: the titlebar, CSD buttons, dialogs and editors belong to GXTK7.
GX.GXMainWindow {
    id: main
    objectName: "installed-consumer"
    title: "GX7 installed-plugin consumer"
    width: 780
    height: 540
    minimumWidth: 600
    minimumHeight: 400
    visible: true
    enableBlurWindow: false
    backgroundActionVisible: false
    quitActionVisible: false

    property int bodyClicks: 0
    property int titleClicks: 0
    property int settingsChanges: 0
    readonly property alias settingsDialog: settings
    readonly property alias abstractDialog: modal
    readonly property alias settingsStore: store
    readonly property QtObject theme: GX.GxdeTheme
    readonly property QtObject paletteObject: GX.GxdePalette
    readonly property QtObject effects: GX.WindowEffects
    readonly property bool preference: settings.value("consumer.view.enabled") === true

    function selectTheme(mode) {
        if (mode === "follow")
            GX.GxdeTheme.followSystem = true
        else
            GX.GxdeTheme.isDark = mode === "dark"
    }

    titlebar.customAlignment: Qt.AlignHCenter | Qt.AlignVCenter
    titlebar.customItem: GX.Button {
        objectName: "title-action"
        text: "Titlebar action"
        width: 150
        height: 30
        onClicked: main.titleClicks++
    }

    Settings {
        id: store
        location: consumerSettingsFile
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 24
        spacing: 16

        GX.Label {
            text: "Genuine installed GXMainWindow and GXTitleBar"
            font.pixelSize: 20
            Layout.fillWidth: true
        }
        RowLayout {
            GX.Button {
                objectName: "open-settings"
                text: "Settings"
                onClicked: settings.open()
            }
            GX.Button {
                objectName: "open-modal"
                text: "Modal dialog"
                onClicked: modal.open()
            }
            GX.Button {
                objectName: "body-action"
                text: "Content action"
                onClicked: main.bodyClicks++
            }
        }
        RowLayout {
            GX.Button { objectName: "theme-light"; text: "Light"; onClicked: main.selectTheme("light") }
            GX.Button { objectName: "theme-dark"; text: "Dark"; onClicked: main.selectTheme("dark") }
            GX.Button { objectName: "theme-follow"; text: "Follow system"; onClicked: main.selectTheme("follow") }
        }
        GX.Label {
            objectName: "theme-label"
            text: (GX.GxdeTheme.followSystem ? "Following system: " : "Explicit: ")
                  + (GX.GxdeTheme.isDark ? "dark" : "light")
        }
        GX.CheckBox { text: "A styled check box" }
        GX.Slider { from: 0; to: 10; value: 4; Layout.preferredWidth: 280 }
        GX.TextField { placeholderText: "A styled text field"; Layout.preferredWidth: 280 }
        GX.Label { text: "Preference: " + main.preference + "; content clicks: " + main.bodyClicks }
        Item { Layout.fillHeight: true }
    }

    GX.GXSettingsDialog {
        id: settings
        objectName: "genuine-settings-dialog"
        title: "Consumer settings"
        enableBlurWindow: false
        backend: store
        settings: ({groups: [{
            key: "consumer", name: "Consumer",
            groups: [{key: "view", name: "View", options: [
                {key: "enabled", type: "checkbox", text: "Consumer preference", default: false},
                {key: "level", type: "spinbutton", name: "Level", min: 0, max: 10, default: 3}
            ]}]
        }]})
        onOptionChanged: main.settingsChanges++
    }

    GX.GXAbstractDialog {
        id: modal
        objectName: "genuine-abstract-dialog"
        title: "Consumer modal dialog"
        frameWidth: 410
        frameHeight: 180
        enableBlurWindow: false
        Column {
            anchors.centerIn: parent
            spacing: 16
            GX.Label { text: "Escape closes this genuine modal GXAbstractDialog." }
            GX.Button { objectName: "modal-content-action"; text: "Dialog control" }
        }
    }
}
