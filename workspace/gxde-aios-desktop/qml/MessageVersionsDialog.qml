import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

GX.Dialog {
    id: root
    required property var engine
    property string anchorSession: ""
    property string anchorMessage: ""
    property var epoch: 0
    property string pendingSession: ""
    property string pendingMessage: ""
    property string shownSession: ""
    property string shownMessage: ""
    property string shownText: ""
    property string problem: ""
    readonly property bool sameAuthority: engine.connected && epoch === engine.connectionEpoch
    readonly property bool current: !!shownMessage && sameAuthority && shownSession === engine.selectedSessionId
                                    && shownMessage === engine.currentVersionMessageId
    readonly property var family: {
        if (!visible || !sameAuthority || !anchorMessage) return []
        // The graph can change after a late durable message or inventory update.
        const revision = engine.versionHistoryRevision
        return engine.versionsForMessage(anchorSession, anchorMessage)
    }

    title: qsTr("消息版本历史")
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: parent ? Math.min(640, parent.width - 24) : 0
    modal: true
    closePolicy: Popup.CloseOnEscape

    function openFor(sessionId, messageId) {
        anchorSession = sessionId
        anchorMessage = messageId
        epoch = engine.connectionEpoch
        problem = ""
        open()
        if (family.some(n => n.sessionId === sessionId && n.messageId === messageId && n.available))
            choose(sessionId, messageId)
    }
    function choose(sessionId, messageId) {
        if (!sameAuthority) return
        shownSession = shownMessage = shownText = problem = ""
        pendingSession = sessionId
        pendingMessage = messageId
        engine.openMessageVersion(sessionId, messageId, epoch)
    }
    onSameAuthorityChanged: if (visible && !sameAuthority) close()
    onClosed: {
        if (pendingMessage) engine.cancelMessageVersionOpen()
        pendingSession = pendingMessage = shownSession = shownMessage = shownText = problem = ""
        anchorSession = anchorMessage = ""
    }
    Connections {
        target: root.engine
        ignoreUnknownSignals: true
        function onVersionOpened(sessionId, messageId, seq, text) {
            if (!root.visible || !root.sameAuthority || sessionId !== root.pendingSession || messageId !== root.pendingMessage) return
            root.pendingSession = root.pendingMessage = ""
            root.shownSession = sessionId
            root.shownMessage = messageId
            root.shownText = text
        }
        function onVersionNavigationFailed(reason) {
            if (!root.visible || !root.pendingMessage) return
            root.pendingSession = root.pendingMessage = ""
            root.problem = reason
        }
    }
    contentItem: ColumnLayout {
        spacing: GX.Theme.spaceM
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("仅列本桌面资料在当前主机观察到的编辑分支；正文从对应的主机会话读取。")
            wrapMode: Text.Wrap
        }
        GX.Label {
            visible: root.family.length === 0
            text: qsTr("这条消息没有已确认的本机编辑记录。")
        }
        ListView {
            id: list
            Layout.fillWidth: true
            Layout.preferredHeight: root.parent ? Math.min(contentHeight, root.parent.height * 0.32) : 0
            clip: true
            model: root.family
            spacing: GX.Theme.spaceXS
            ScrollBar.vertical: GX.ScrollBar {}
            delegate: GX.ItemDelegate {
                id: row
                required property var modelData
                width: list.width - 12
                leftPadding: 8 + 12 * Math.min(modelData.depth, 8)
                enabled: root.sameAuthority && modelData.available
                highlighted: root.current && root.shownSession === modelData.sessionId && root.shownMessage === modelData.messageId
                Accessible.name: qsTr("查看版本：") + modelData.messageId
                Accessible.description: JSON.stringify({sessionId: modelData.sessionId, messageId: modelData.messageId,
                    seq: modelData.seq, parentSessionId: modelData.parentSessionId, parentMessageId: modelData.parentMessageId,
                    cutSeq: modelData.cutSeq, depth: modelData.depth})
                contentItem: ColumnLayout {
                    spacing: 2
                    GX.Label {
                        Layout.fillWidth: true
                        text: (row.modelData.depth ? qsTr("编辑版本") : qsTr("原版本")) + " · " + row.modelData.messageId
                              + (row.modelData.available ? "" : qsTr("（会话不可用）"))
                        textFormat: Text.PlainText
                        elide: Text.ElideMiddle
                    }
                    GX.Label {
                        Layout.fillWidth: true
                        text: row.modelData.depth ? qsTr("父消息：%1 · 分叉截点 #%2").arg(row.modelData.parentMessageId).arg(row.modelData.cutSeq)
                                                  : qsTr("会话：%1 · 消息 #%2").arg(row.modelData.sessionId).arg(row.modelData.seq)
                        textFormat: Text.PlainText
                        elide: Text.ElideMiddle
                        opacity: 0.75
                    }
                }
                onClicked: root.choose(modelData.sessionId, modelData.messageId)
            }
        }
        GX.Label {
            visible: !!root.pendingMessage || !!root.problem
            Layout.fillWidth: true
            text: root.problem || qsTr("正在核对主机中的消息…")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        GX.Label {
            Layout.fillWidth: true
            visible: root.current
            text: qsTr("当前版本：") + root.shownMessage
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
        }
        GX.ScrollView {
            Layout.fillWidth: true
            Layout.preferredHeight: root.parent ? Math.min(body.implicitHeight, root.parent.height * 0.22) : 0
            visible: root.current
            clip: true
            GX.TextArea {
                id: body
                readOnly: true
                selectByMouse: true
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.Wrap
                text: qsTr("版本正文：") + root.shownText
                Accessible.name: text
            }
        }
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("不支持单独删除消息版本；不会删除会话或级联删除其他版本。")
            wrapMode: Text.Wrap
        }
    }
    footer: GX.DialogButtonBox {
        GX.Button { text: qsTr("删除此版本"); enabled: false }
        GX.Button { text: qsTr("返回会话"); onClicked: root.close() }
    }
}
