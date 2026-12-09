import QtQuick
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: dialog
    property int preferredWidth: 440
    property int preferredHeight: 260
    property int minReadingHeight: 196
    property Item readerOpener: null
    function openReader() {
        if (!visible) readerOpener = transientParent.activeFocusItem
        open()
    }
    enableBlurWindow: false
    frameWidth: Math.max(1, Math.min(preferredWidth, Screen.desktopAvailableWidth - 2 * shadowRadius,
                                    transientParent ? Math.max(300, transientParent.width - 2 * Metrics.spaceM) : preferredWidth))
    frameHeight: Math.max(1, Math.min(preferredHeight, Screen.desktopAvailableHeight - 2 * shadowRadius,
                                     transientParent ? Math.max(minReadingHeight, transientParent.height - 2 * Metrics.spaceM) : preferredHeight))
    modality: Qt.WindowModal
    contentPadding: Metrics.spaceXL

    Connections {
        target: dialog.transientParent
        function onVisibleChanged() {
            if (!dialog.transientParent.visible && dialog.visible) dialog.close()
        }
    }
    Connections {
        target: dialog
        function onOpened() {
            const screen = dialog.transientParent?.screen
            if (!screen) return
            dialog.x = Math.max(screen.virtualX, Math.min(dialog.x, screen.virtualX + screen.width - dialog.width))
            dialog.y = Math.max(screen.virtualY, Math.min(dialog.y, screen.virtualY + screen.height - dialog.height))
        }
        function onClosed() {
            const opener = dialog.readerOpener
            dialog.readerOpener = null
            const owner = dialog.transientParent
            if (!(opener instanceof DeskActionTile) || !owner?.visible || !opener.enabled || !opener.visible
                    || opener.Window.window !== owner) return
            owner.returnedFactoryAction = opener
            owner.requestActivate()
            Qt.callLater(owner.restoreReaderFocus)
        }
    }
}
