import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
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
    frameWidth: Math.max(280, Math.min(640, transientParent ? transientParent.width - 2 * shadowRadius - 24 : 640))
    frameHeight: Math.max(320, Math.min(620, transientParent ? transientParent.height - 2 * shadowRadius - 24 : 620))
    modality: Qt.WindowModal
    standardButtons: DialogButtonBox.Close
    onOpened: {
        const button = standardButton(DialogButtonBox.Close)
        button.text = qsTr("返回会话")
        button.forceActiveFocus(Qt.PopupFocusReason)
    }

    function openFor(sessionId, messageId) {
        if (!engine.connected) return
        if (pendingMessage) engine.cancelMessageVersionOpen()
        pendingSession = pendingMessage = shownSession = shownMessage = shownText = ""
        anchorSession = sessionId
        anchorMessage = messageId
        epoch = engine.connectionEpoch
        problem = ""
        open()
        if (family.some(n => n.sessionId === sessionId && n.messageId === messageId && n.available))
            choose(sessionId, messageId)
    }
    function choose(sessionId, messageId) {
        if (!sameAuthority || !family.some(n => n.sessionId === sessionId && n.messageId === messageId && n.available)) return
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
            body.cursorPosition = 0
            body.deselect()
            bodyScroll.contentItem.contentY = bodyScroll.contentItem.originY
        }
        function onVersionNavigationFailed(reason) {
            if (!root.visible || !root.pendingMessage) return
            root.pendingSession = root.pendingMessage = ""
            root.problem = reason
        }
    }
    ColumnLayout {
        anchors.fill: parent
        spacing: Metrics.spaceM
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("显示本机保存的消息编辑记录；选择版本可从当前主机读取正文并返回对应会话。")
            wrapMode: Text.Wrap
        }
        GX.Label {
            visible: root.family.length === 0
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: qsTr("这条消息没有本机编辑记录。")
        }
        ListView {
            id: list
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, root.frameHeight * 0.32)
            Layout.fillHeight: !root.current
            activeFocusOnTab: true
            clip: true
            model: root.family
            spacing: Metrics.spaceXS
            ScrollBar.vertical: GX.ScrollBar {}
            delegate: GX.ItemDelegate {
                id: row
                required property var modelData
                width: list.width - 12
                leftPadding: 8 + 12 * Math.min(modelData.depth, 8)
                enabled: root.sameAuthority && modelData.available
                highlighted: root.current && root.shownSession === modelData.sessionId && root.shownMessage === modelData.messageId
                Accessible.name: qsTr("查看版本：%1").arg(modelData.messageId)
                Accessible.description: modelData.depth
                    ? qsTr("父消息：%1 · 分叉截点 #%2").arg(modelData.parentMessageId).arg(modelData.cutSeq)
                    : qsTr("会话：%1 · 消息 #%2").arg(modelData.sessionId).arg(modelData.seq)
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
            text: qsTr("当前版本：%1").arg(root.shownMessage)
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
        }
        GX.Label {
            id: bodyLabel
            visible: root.current
            text: qsTr("版本正文：")
        }
        ScrollView {
            id: bodyScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredHeight: Math.min(body.implicitHeight, root.frameHeight * 0.3)
            contentWidth: availableWidth
            leftPadding: mirrored ? bodyBar.implicitWidth : 0
            rightPadding: mirrored ? 0 : bodyBar.implicitWidth
            visible: root.current
            clip: true
            ScrollBar.vertical: GX.ScrollBar {
                id: bodyBar
                parent: bodyScroll
                x: bodyScroll.mirrored ? 0 : bodyScroll.width - width
                y: bodyScroll.topPadding
                height: bodyScroll.availableHeight
                visible: size < 1
            }
            GX.TextArea {
                id: body
                width: bodyScroll.availableWidth
                activeFocusOnTab: true
                readOnly: true
                selectByMouse: true
                selectByKeyboard: true
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.Wrap
                text: root.shownText
                Accessible.name: bodyLabel.text
                Accessible.readOnly: true
                Accessible.editable: false
                Keys.onPressed: event => {
                    if (event.modifiers !== Qt.NoModifier || (event.key !== Qt.Key_PageUp && event.key !== Qt.Key_PageDown))
                        return
                    const page = event.key === Qt.Key_PageDown ? bodyBar.size : -bodyBar.size
                    bodyBar.position = Math.max(0, Math.min(1 - bodyBar.size, bodyBar.position + page))
                    event.accepted = true
                }
            }
        }
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("此处可查看和复制版本正文，不提供删除操作。")
            wrapMode: Text.Wrap
        }
    }
}
