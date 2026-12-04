import QtQuick.Controls
import QtQuick.Controls.Gxde 1.0 as GX

GX.Frame {
    signal contextMenuRequested()
    ContextMenu.onRequested: contextMenuRequested()
}
