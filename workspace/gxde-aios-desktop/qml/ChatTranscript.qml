import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

Item {
    id: root
    required property var session
    required property var draft
    required property var extensions
    signal editRequested(string messageId, string text)
    signal versionsRequested(string messageId)
    signal retryRequested(string messageId)
    signal forkRequested(int seq)
    signal linkRequested(string url)
    signal notifiedApprovalExpired()
    property alias view: transcript
    property bool restoring: true
    property var historyAnchor: null
    property bool initialized: false
    property int positionRevision: 0
    property var notifiedApproval: null
    Keys.onPressed: event => {
        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space)
            event.accepted = true
    }
    // Post layout work to this view, not the engine-wide Qt.callLater queue.
    // A model reset/host switch can destroy this entire view before the next frame.
    Timer {
        id: layoutPass
        interval: 0
        property var task: null
        function schedule(next) { task = next; if (!running) start() }
        onTriggered: {
            const next = task
            task = null
            if (next.revision !== root.positionRevision || next.session !== root.session || next.draft !== root.draft) return
            if (next.kind === "restore") root.finishPositionRestore(next.revision, next.session, next.draft, next.follow, next.y)
            else if (next.kind === "history") root.finishHistoryRestore(next)
            else if (next.kind === "approval") root.finishNotifiedApproval(next)
            else root.followLatest(next.revision, next.session, next.draft)
        }
    }
    function scheduleTail() {
        layoutPass.schedule({kind:"tail", revision:positionRevision, session:session, draft:draft})
    }

    function clearNotifiedApproval() {
        if (!notifiedApproval) return
        notifiedApproval = null
        ++positionRevision
    }
    function openNotifiedApproval(eventId, epoch) {
        if (!session.hasPendingApproval(eventId, epoch)) return false
        transcript.cancelFlick()
        ++positionRevision
        historyAnchor = null
        restoring = false
        draft.followTail = false
        notifiedApproval = {session: session, eventId: eventId, epoch: epoch}
        // Never leave a previously focused decision button active while layout settles.
        root.forceActiveFocus(Qt.OtherFocusReason)
        layoutPass.schedule({kind: "approval", revision: positionRevision, session: session,
                             draft: draft, eventId: eventId, epoch: epoch})
        return true
    }
    function finishNotifiedApproval(target) {
        if (!session.hasPendingApproval(target.eventId, target.epoch)) {
            clearNotifiedApproval()
            notifiedApprovalExpired()
            return
        }
        transcript.forceLayout()
        const card = transcript.footerItem
                   ? transcript.footerItem.cardForNotification(target.eventId, target.epoch) : null
        if (!card) {
            clearNotifiedApproval()
            notifiedApprovalExpired()
            return
        }
        const y = card.mapToItem(transcript.contentItem, 0, 0).y
        const first = transcript.originY
        const last = Math.max(first, first + transcript.contentHeight - transcript.height)
        transcript.contentY = Math.max(first, Math.min(y, last))
        draft.scrollY = transcript.contentY
        card.focusNotifiedApproval()
    }

    function pauseFollow() {
        ++positionRevision
        historyAnchor = null
        restoring = false
        draft.followTail = false
        draft.scrollY = transcript.contentY
    }
    function jumpToLatest() {
        ++positionRevision
        historyAnchor = null
        restoring = false
        transcript.cancelFlick()
        draft.followTail = true
        followLatest(positionRevision, session, draft)
        scheduleTail()
    }
    function restorePosition() {
        const revision = ++positionRevision
        historyAnchor = null
        restoring = true
        layoutPass.schedule({kind:"restore", revision:revision, session:session, draft:draft, follow:draft.followTail, y:draft.scrollY})
    }

    function finishPositionRestore(revision, sourceSession, sourceDraft, followTail, scrollY) {
        if (revision !== positionRevision || sourceSession !== session || sourceDraft !== draft)
            return
        transcript.forceLayout()
        if (followTail)
            transcript.positionViewAtEnd()
        else
            transcript.contentY = scrollY
        restoring = false
        sourceDraft.scrollY = transcript.contentY
        if (followTail)
            scheduleTail()
    }

    function followLatest(revision, sourceSession, sourceDraft) {
        if (revision !== positionRevision || sourceSession !== session || sourceDraft !== draft
                || restoring || !sourceDraft.followTail || transcript.dragging || transcript.flicking)
            return
        transcript.positionViewAtEnd()
        sourceDraft.scrollY = transcript.contentY
    }
    function loadOlder() {
        pauseFollow()
        const index = Math.max(0, transcript.indexAt(1, transcript.contentY + 1))
        const row = transcript.count > 0 ? session.messages.get(index) : null
        const item = transcript.itemAtIndex(index)
        historyAnchor = row ? { id: row.messageId, offset: item ? transcript.contentY - item.y : 0,
                                revision: positionRevision, session: session, draft: draft } : null
        session.loadOlder()
    }
    function restoreHistoryAnchor() {
        if (!historyAnchor)
            return
        const anchor = historyAnchor
        historyAnchor = null
        layoutPass.schedule(Object.assign({kind:"history"}, anchor))
    }

    function finishHistoryRestore(anchor) {
        if (anchor.revision !== positionRevision || anchor.session !== session || anchor.draft !== draft
                || draft.followTail)
            return
        restoring = true
        transcript.forceLayout()
        for (let i = 0; i < transcript.count; ++i) {
            if (session.messages.get(i).messageId === anchor.id) {
                transcript.positionViewAtIndex(i, ListView.Beginning)
                transcript.contentY += anchor.offset
                break
            }
        }
        restoring = false
        draft.scrollY = transcript.contentY
    }
    onSessionChanged: {
        clearNotifiedApproval()
        if (initialized)
            restorePosition()
    }
    onDraftChanged: {
        clearNotifiedApproval()
        if (initialized)
            restorePosition()
    }
    Component.onCompleted: {
        initialized = true
        restorePosition()
    }
    Connections {
        target: root.session
        function onChanged() {
            if (!root.session.loadingHistory && root.historyAnchor)
                root.restoreHistoryAnchor()
            if (root.notifiedApproval
                    && !root.session.hasPendingApproval(root.notifiedApproval.eventId, root.notifiedApproval.epoch)) {
                root.clearNotifiedApproval()
                root.notifiedApprovalExpired()
            }
        }
    }

    ListView {
        id: transcript
        objectName: "chatTranscript"
        anchors.fill: parent
        clip: true
        spacing: 10
        model: root.session.messages
        boundsBehavior: Flickable.StopAtBounds
        cacheBuffer: 300
        onMovementStarted: root.pauseFollow()
        onMovementEnded: {
            root.draft.followTail = atYEnd
            root.draft.scrollY = contentY
        }
        onContentYChanged: {
            if (!root.restoring)
                root.draft.scrollY = contentY
        }
        onContentHeightChanged: {
            if (!root.restoring && root.draft.followTail && !dragging && !flicking)
                root.scheduleTail()
        }
        ScrollBar.vertical: GX.ScrollBar {
            onPressedChanged: {
                if (pressed)
                    root.pauseFollow()
                else if (transcript.atYEnd)
                    root.draft.followTail = true
            }
        }
        WheelHandler {
            onWheel: event => {
                root.pauseFollow()
                event.accepted = false
            }
        }
        header: Item {
            width: transcript.width
            height: root.session.hasMoreHistory || root.session.loadingHistory ? 52 : 12
            GX.Button {
                anchors.centerIn: parent
                visible: root.session.hasMoreHistory || root.session.loadingHistory
                enabled: root.session.ready && !root.session.loadingHistory
                text: root.session.loadingHistory ? qsTr("正在加载历史…") : qsTr("加载更早的消息")
                onClicked: root.loadOlder()
            }
        }
        delegate: ChatMessage {
            required property var model
            width: transcript.width - 18
            message: model
            sessionId: root.session.sessionId
            extensions: root.extensions
            actionsEnabled: root.session.ready && !root.session.sending
            onEditRequested: (messageId, text) => root.editRequested(messageId, text)
            onVersionsRequested: messageId => root.versionsRequested(messageId)
            onRetryRequested: messageId => root.retryRequested(messageId)
            onForkRequested: seq => root.forkRequested(seq)
            onLinkRequested: url => root.linkRequested(url)
        }
        footer: ColumnLayout {
            width: transcript.width - 18
            spacing: 10
            function cardForNotification(eventId, epoch) {
                for (let i = 0; i < requestCards.count; ++i) {
                    const card = requestCards.itemAt(i)
                    if (card && card.notificationTarget && card.request.eventId === eventId && card.request.epoch === epoch)
                        return card
                }
                return null
            }
            Repeater {
                id: requestCards
                model: root.session.pendingRequests
                delegate: ChatRequestCard {
                    required property var modelData
                    Layout.fillWidth: true
                    request: modelData
                    session: root.session
                    draft: root.draft
                    notificationTarget: !!root.notifiedApproval && root.notifiedApproval.session === root.session
                                        && modelData.sessionId === root.session.sessionId
                                        && modelData.eventId === root.notifiedApproval.eventId
                                        && modelData.epoch === root.notifiedApproval.epoch
                                        && modelData.kind === "approval" && modelData.state === "pending"
                }
            }
            Item { Layout.preferredHeight: 12 }
        }
        GX.Label {
            anchors.centerIn: parent
            width: Math.min(parent.width - 32, 460)
            visible: transcript.count === 0 && root.session.pendingRequests.length === 0
            text: root.session.ready ? qsTr("这个会话还没有消息\n描述你的问题，或添加文件开始协作。")
                                     : qsTr("正在等待会话同步…\n草稿可以继续编辑。")
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            opacity: 0.65
        }
    }
    GX.Button {
        objectName: "jumpToLatest"
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: GX.Theme.spaceL
        visible: !root.draft.followTail && !transcript.atYEnd
        text: qsTr("回到最新消息 ↓")
        onClicked: root.jumpToLatest()
    }
}
