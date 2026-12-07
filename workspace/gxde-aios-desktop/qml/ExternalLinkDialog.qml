import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

GX.GXDialog {
    id: dialog
    objectName: "externalLinkConfirmation"
    required property rect availableArea
    property string targetUrl: ""
    property Item returnFocusItem: null
    property bool handedOff: false
    property bool awaitingInitialFocus: false
    // Other links (such as mailto in Markdown) remain readable and copyable.
    // The platform still validates the complete QUrl before any external handoff.
    readonly property bool webLink: /^https?:\/\//i.test(targetUrl)
    signal openRequested(string address)

    title: webLink ? qsTranslate("Main", "在系统浏览器中打开？") : qsTranslate("ChatWorkspace", "外部链接")
    modality: Qt.WindowModal
    closeOnEscape: active
    standardButtons: GX.DialogButtonBox.Cancel | (webLink ? GX.DialogButtonBox.Open : GX.DialogButtonBox.NoButton)

    function boundedExtent(preferred, available, ownerExtent) {
        return Math.max(1, Math.min(preferred, available > 0 ? available - 2 * shadowRadius : preferred,
                                    ownerExtent > 0 ? Math.max(280, ownerExtent - 2 * shadowRadius - 24) : preferred))
    }
    frameWidth: boundedExtent(520, availableArea.width, transientParent?.width ?? 0)
    // GXDialog places its content column immediately below its measured title.
    readonly property real headerExtent: content.parent ? content.parent.y : 0
    readonly property real reservedHeight: headerExtent + buttonBox.implicitHeight + Metrics.spaceXL
    frameHeight: Math.min(boundedExtent(440, availableArea.height, transientParent?.height ?? 0),
                          Math.ceil(reservedHeight + content.implicitHeight))

    function review(address, owner) {
        if (visible) return
        returnFocusItem = owner.activeFocusItem
        transientParent = owner
        targetUrl = address
        handedOff = false
        awaitingInitialFocus = true
        open()
    }
    function fitPosition() {
        if (!visible || availableArea.width <= 0 || availableArea.height <= 0) return
        x = Math.max(availableArea.x, Math.min(x, availableArea.x + availableArea.width - width))
        y = Math.max(availableArea.y, Math.min(y, availableArea.y + availableArea.height - height))
    }
    onAvailableAreaChanged: if (visible) Qt.callLater(fitPosition)
    onWidthChanged: if (visible) Qt.callLater(fitPosition)
    onHeightChanged: if (visible) Qt.callLater(fitPosition)
    function focusCancelOnShow() {
        if (!awaitingInitialFocus || !active || !visible) return
        awaitingInitialFocus = false
        // Platform button order is applied during polish; focusing before it can select Open instead.
        buttonBox.ensurePolished()
        buttonBox.contentItem.forceLayout()
        standardButton(GX.DialogButtonBox.Cancel).forceActiveFocus(Qt.PopupFocusReason)
    }
    onActiveChanged: if (active && awaitingInitialFocus) Qt.callLater(focusCancelOnShow)
    onOpened: {
        fitPosition()
        addressField.cursorPosition = 0
        viewport.contentY = viewport.originY
        Qt.callLater(focusCancelOnShow)
    }
    onAccepted: {
        if (!visible || handedOff || !webLink) return
        handedOff = true
        returnFocusItem = null // Do not take focus back from the user's external application.
        openRequested(targetUrl)
    }
    onClosed: {
        const opener = returnFocusItem
        const owner = transientParent
        returnFocusItem = null
        awaitingInitialFocus = false
        targetUrl = ""
        Qt.callLater(() => {
            if (dialog.visible || !owner || !owner.visible || !opener || !opener.visible || !opener.enabled
                    || opener.Window.window !== owner) return
            owner.requestActivate()
            opener.forceActiveFocus(Qt.BacktabFocusReason)
        })
    }

    ColumnLayout {
        id: content
        width: parent.width
        height: Math.max(0, dialog.frameHeight - dialog.reservedHeight)
        spacing: Metrics.spaceS
        Flickable {
            id: viewport
            objectName: "linkDestinationViewport"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            Layout.preferredHeight: Math.ceil(addressField.implicitHeight)
            flickableDirection: Flickable.VerticalFlick
            boundsBehavior: Flickable.StopAtBounds
            clip: true
            GX.ScrollBar.vertical: GX.ScrollBar {
                id: bar
                policy: size < 1 ? GX.ScrollBar.AlwaysOn : GX.ScrollBar.AlwaysOff
            }
            GX.TextArea.flickable: GX.TextArea {
                id: addressField
                objectName: "linkDestinationText"
                text: dialog.targetUrl
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.WrapAnywhere
                readOnly: true
                activeFocusOnTab: true
                selectByMouse: true
                selectByKeyboard: true
                leftPadding: padding + (bar.mirrored ? bar.implicitWidth : 0)
                rightPadding: padding + (bar.mirrored ? 0 : bar.implicitWidth)
                Accessible.name: qsTranslate("ChatWorkspace", "外部链接地址")
                Accessible.readOnly: true
            }
        }
        GX.Button {
            id: copyButton
            Layout.alignment: Qt.AlignRight
            text: qsTranslate("ChatWorkspace", "复制链接")
            onClicked: { addressField.selectAll(); addressField.copy() }
        }
    }
}
