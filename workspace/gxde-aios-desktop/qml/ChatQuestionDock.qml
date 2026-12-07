import QtQuick

// Only the selected session owns this dock. The transient model captures a delivery,
// not its label: a replacement destroys the old control and its in-flight key press.
Item {
    id: root
    required property var session
    required property var draft
    required property real heightLimit
    readonly property var request: {
        if (!session || !draft || draft.session !== session) return null
        for (const row of session.pendingRequests)
            if (row.kind === "question" && row.sessionId === session.sessionId &&
                    (row.state === "pending" || row.state === "sending")) return row
        return null
    }
    readonly property bool active: request !== null
    readonly property string deliveryKey: active ? JSON.stringify([request.sessionId, request.eventId, request.epoch]) : ""
    visible: active
    implicitHeight: active && instance.count && instance.itemAt(0) ? instance.itemAt(0).implicitHeight : 0
    Repeater {
        id: instance
        model: root.deliveryKey ? [root.deliveryKey] : []
        ChatRequestCard {
            anchors.fill: parent
            request: root.request || ({})
            session: root.session
            draft: root.draft
            // Leave the conversation above the dock readable, including on tall workspaces.
            heightLimit: Math.min(root.heightLimit, root.Window.window ? root.Window.window.height * 0.55 : root.heightLimit)
        }
    }
}
