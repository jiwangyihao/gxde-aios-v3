import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    required property var host
    implicitWidth: 560
    implicitHeight: contents.implicitHeight
    readonly property var packs: [{id: "", name: qsTr("Off")}].concat(host.mascotPacks)

    ColumnLayout {
        id: contents
        width: root.width
        spacing: 8
        Label { Layout.fillWidth: true; text: qsTr("Extensions"); font.pixelSize: 20; font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
        Label {
            Layout.fillWidth: true
            text: qsTr("Native extensions are off until you enable them for this DSH connection. Their panels are data, not executable QML or JavaScript. Draft, clipboard and message contents are not shared automatically.")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        Button { text: root.host.busy ? qsTr("Discovering…") : qsTr("Refresh native extensions"); enabled: !root.host.busy; onClicked: root.host.refresh() }
        Label { Layout.fillWidth: true; text: qsTr("No native extensions discovered. Connect to DSH and refresh."); wrapMode: Text.Wrap; visible: root.host.plugins.length === 0 }
        Repeater {
            model: root.host.plugins
            delegate: Frame {
                id: pluginRow
                required property var modelData
                Layout.fillWidth: true
                ColumnLayout {
                    width: parent.width
                    Switch {
                        id: activation
                        Layout.fillWidth: true
                        text: pluginRow.modelData.title || pluginRow.modelData.pkg
                        checked: pluginRow.modelData.enabled
                        enabled: pluginRow.modelData.native && pluginRow.modelData.state === "ok"
                        contentItem: Label {
                            text: activation.text
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            verticalAlignment: Text.AlignVCenter
                            leftPadding: activation.mirrored ? 0 : activation.indicator.width + activation.spacing
                            rightPadding: activation.mirrored ? activation.indicator.width + activation.spacing : 0
                        }
                        onToggled: root.host.setPluginEnabled(pluginRow.modelData.pkg, checked)
                    }
                    Label { Layout.fillWidth: true; text: pluginRow.modelData.pkg + " · " + pluginRow.modelData.state; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                    Label {
                        Layout.fillWidth: true
                        visible: text.length > 0
                        text: !activation.enabled
                              ? qsTr("No compatible native UI. Web content and scripts do not run in this window.")
                              : pluginRow.modelData.unsupportedSurfaces
                              ? qsTr("Not rendered by this desktop: %1").arg(pluginRow.modelData.unsupportedSurfaces) : ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                    Label { Layout.fillWidth: true; visible: text.length > 0; text: pluginRow.modelData.issuesText || ""; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                }
            }
        }
        ExtensionSlot { Layout.fillWidth: true; host: root.host; slotName: "settings" }
        Label { Layout.topMargin: 8; Layout.fillWidth: true; text: qsTr("Web extensions"); font.pixelSize: 18; font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
        Label {
            Layout.fillWidth: true
            text: qsTr("Optional: open a Web-only extension in your external browser after confirmation. No embedded browser is used, and this app never forwards its DSH credentials. Enter the extension's actual HTTPS address; no server route is assumed.")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        Switch { text: qsTr("Enable external Web extension entry"); checked: root.host.webExtensionsEnabled; onToggled: root.host.webExtensionsEnabled = checked }
        TextField {
            id: webAddress
            Layout.fillWidth: true
            placeholderText: qsTr("https://…")
            text: root.host.webExtensionUrl.toString()
            selectByMouse: true
            Accessible.name: qsTr("Web extension address")
            onEditingFinished: root.host.webExtensionUrl = text
        }
        Button {
            text: qsTr("Open Web extensions in browser")
            enabled: root.host.webExtensionsEnabled
            onClicked: root.host.openWebExtensionAddress(webAddress.text)
        }
        Label { Layout.topMargin: 8; Layout.fillWidth: true; text: qsTr("Mascot packs"); font.pixelSize: 18; font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
        Label {
            Layout.fillWidth: true
            text: qsTr("No third-party artwork is bundled. Install only packs you have permission to use. Each pack folder needs mascot.json version 2: id, name, and assets.light/assets.dark objects. Every artwork requires path, author, HTTPS source, license, copyright, changes, and at least one licenseUrl or contained .txt licenseFile. Use local static PNGs only, at most 1 MiB, 4096 pixels per side and 16 MiB decoded. Each theme shows that file's own credit; missing artwork is hidden.")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        TextField {
            id: packDirectory
            Layout.fillWidth: true
            text: root.host.mascotDirectory
            selectByMouse: true
            placeholderText: qsTr("Absolute local pack directory")
            Accessible.name: qsTr("Mascot pack directory")
            onEditingFinished: root.host.mascotDirectory = text
        }
        Button { text: qsTr("Discover disk packs"); onClicked: { root.host.mascotDirectory = packDirectory.text; root.host.reloadMascots() } }
        Switch { text: qsTr("Show selected mascot"); checked: root.host.mascotEnabled; onToggled: root.host.mascotEnabled = checked }
        ComboBox {
            id: packChoice
            Layout.fillWidth: true
            model: root.packs
            textRole: "name"
            valueRole: "id"
            contentItem: Label { text: packChoice.displayText; textFormat: Text.PlainText; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter; leftPadding: 8; rightPadding: packChoice.indicator.width + 8 }
            delegate: ItemDelegate {
                required property var modelData
                required property int index
                width: packChoice.width
                text: modelData.name
                highlighted: packChoice.highlightedIndex === index
                contentItem: Label { text: parent.text; textFormat: Text.PlainText; wrapMode: Text.Wrap }
            }
            currentIndex: {
                for (let i = 0; i < root.packs.length; ++i) if (root.packs[i].id === root.host.selectedMascot) return i
                return 0
            }
            onActivated: { root.host.selectMascot(currentValue); if (!currentValue) root.host.mascotEnabled = false }
            Accessible.name: qsTr("Active mascot pack")
        }
        Label { Layout.fillWidth: true; text: root.host.mascotCredit; textFormat: Text.PlainText; wrapMode: Text.Wrap; visible: text.length > 0 }
        Button { text: qsTr("Read active artwork license"); visible: root.host.mascotLicenseText.length > 0; onClicked: licenseDialog.open() }
        Label { Layout.fillWidth: true; text: root.host.mascotError; textFormat: Text.PlainText; wrapMode: Text.Wrap; visible: text.length > 0 }
        Label { Layout.fillWidth: true; text: root.host.lastError; textFormat: Text.PlainText; wrapMode: Text.Wrap; visible: text.length > 0 }
        Button { text: qsTr("Dismiss extension error"); visible: root.host.lastError.length > 0; onClicked: root.host.dismissError() }
    }
    Dialog {
        id: licenseDialog
        parent: Overlay.overlay
        title: qsTr("Active artwork license")
        modal: true
        width: Math.min(560, parent ? parent.width - 24 : 560)
        height: Math.min(480, parent ? parent.height - 24 : 480)
        standardButtons: Dialog.Close
        contentItem: ScrollView {
            TextArea { text: root.host.mascotLicenseText; textFormat: TextEdit.PlainText; readOnly: true; wrapMode: TextEdit.Wrap; selectByMouse: true }
        }
    }
}
