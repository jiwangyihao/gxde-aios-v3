import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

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
    property bool initialized: false
    property bool positioning: false
    property bool navigating: false
    property real gestureStartY: 0
    property bool wheelTowardEnd: false
    property bool pendingApprovalFocus: false
    readonly property bool ownsDraft: !!session && !!draft && draft.replySession === session
    property var notifiedApproval: null
    // Reading keys belong to message Markdown and tool details, not plugin UI or approvals.
    readonly property var reader: {
        const window = root.Window.window
        const field = window ? window.activeFocusItem : null
        if (!(field instanceof TextEdit) || !field.readOnly) return null
        let markdown = false
        for (let item = field.parent; item; item = item.parent) {
            if (item instanceof ChatMarkdown) markdown = true
            if (item instanceof ChatMessage)
                return item.ListView.view === transcript && (markdown || item.ownsToolReader(field)) ? field : null
        }
        return null
    }
    onReaderChanged: {
        if (reader && (reader.focusReason === Qt.TabFocusReason || reader.focusReason === Qt.BacktabFocusReason))
            revealCaret()
    }
    Connections {
        target: root.reader
        function onCursorPositionChanged() { root.revealCaret() }
    }
    function moveFromSelection(forward) {
        const field = reader
        const next = field.nextItemInFocusChain(forward)
        if (!next || next === field) return
        const caret = field.cursorPosition
        const anchor = caret === field.selectionStart ? field.selectionEnd : field.selectionStart
        next.forceActiveFocus(forward ? Qt.TabFocusReason : Qt.BacktabFocusReason)
        if (!field.activeFocus && field.selectionStart === field.selectionEnd)
            field.select(anchor, caret)
    }
    Shortcut {
        sequence: "Tab"
        enabled: !!root.reader && root.reader.selectionStart !== root.reader.selectionEnd
        onActivated: root.moveFromSelection(true)
    }
    Shortcut {
        sequence: "Shift+Tab"
        enabled: !!root.reader && root.reader.selectionStart !== root.reader.selectionEnd
        onActivated: root.moveFromSelection(false)
    }
    // Page the transcript before a focused rich-text field handles this key itself.
    // Other keys (including selection extensions) stay with the actual text editor.
    Connections {
        target: root.reader ? root.reader.Keys : null
        function onPressed(event) {
            const forward = event.matches(StandardKey.MoveToNextPage)
            if (!forward && !event.matches(StandardKey.MoveToPreviousPage)) return
            root.readAt(transcript.contentY + (forward ? transcript.height : -transcript.height))
            event.accepted = true
        }
    }
    Keys.onPressed: event => {
        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space)
            event.accepted = true
    }
    // Post layout work to this view, not the engine-wide Qt.callLater queue.
    // A model reset/host switch can destroy this entire view before the next frame.
    Timer {
        id: layoutPass
        property Item toolToggle: null
        interval: 0
        onTriggered: {
            const toggle = toolToggle
            toolToggle = null
            if (!root.ownsDraft) return
            if (root.navigating) {
                root.endGesture()
            } else if (root.pendingApprovalFocus) {
                root.pendingApprovalFocus = false
                root.finishNotifiedApproval(root.notifiedApproval)
            } else {
                root.alignPosition()
                // Expanding a long history row may move its still-focused button above the viewport.
                if (toggle && toggle.activeFocus)
                    root.revealRange(toggle, Qt.rect(0, 0, toggle.width, toggle.height))
            }
        }
    }
    function schedulePosition() {
        if (initialized && !layoutPass.running) layoutPass.start()
    }

    function clearNotifiedApproval() {
        if (!notifiedApproval) return
        notifiedApproval = null
        pendingApprovalFocus = false
    }
    function openNotifiedApproval(eventId, epoch) {
        if (!ownsDraft || !session.hasPendingApproval(eventId, epoch)) return false
        navigating = false
        transcript.cancelFlick()
        pendingApprovalFocus = true
        draft.followTail = false
        notifiedApproval = {session: session, eventId: eventId, epoch: epoch}
        // Never leave a previously focused decision button active while layout settles.
        root.forceActiveFocus(Qt.OtherFocusReason)
        schedulePosition()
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
        rememberPosition()
        card.focusNotifiedApproval()
    }

    // Capture on user input, not on model/layout adjustments: a rebuilt ListView can
    // transiently report the bottom or a different delegate at the old coordinates.
    function rememberPosition() {
        if (!ownsDraft || !transcript.count) return
        const y = transcript.contentY
        let item = transcript.itemAt(1, y + 1) || transcript.itemAt(1, y + transcript.spacing + 1)
        if (!item) { // Inline history header above the first row, or a footer without a row.
            const first = transcript.itemAtIndex(0)
            if (first && first.y >= y && first.y < y + transcript.height) item = first
        }
        draft.scrollY = y
        draft.readingId = item ? item.message.messageId : ""
        draft.readingIndex = item ? item.index : -1
        draft.readingOffset = item ? y - item.y : 0
    }
    function readAt(y) {
        if (!ownsDraft || navigating || positioning || pendingApprovalFocus) return
        const first = transcript.originY
        const last = first + Math.max(0, transcript.contentHeight - transcript.height)
        const target = Math.max(first, Math.min(y, last))
        if (target === transcript.contentY) return
        beginGesture()
        transcript.contentY = target
        endGesture()
    }
    function revealCaret() {
        if (reader) revealRange(reader, reader.cursorRectangle)
    }
    function revealRange(item, area) {
        const top = item.mapToItem(transcript.contentItem, area.x, area.y).y
        if (top < transcript.contentY) readAt(top)
        else if (top + area.height > transcript.contentY + transcript.height)
            readAt(top + area.height - transcript.height)
    }
    function beginGesture() {
        if (navigating || !ownsDraft || !transcript.count || transcript.contentHeight <= transcript.height) return
        navigating = true
        gestureStartY = transcript.contentY
        wheelTowardEnd = false
        pendingApprovalFocus = false
        draft.followTail = false
        rememberPosition()
    }
    function endGesture() {
        if (!navigating || transcript.moving || scrollBar.pressed || wheel.active) return
        navigating = false
        if (!ownsDraft) return
        if (transcript.atYEnd && (wheelTowardEnd || transcript.contentY > gestureStartY)) {
            jumpToLatest()
        } else {
            rememberPosition()
        }
    }
    function jumpToLatest() {
        if (!ownsDraft) return
        navigating = false
        pendingApprovalFocus = false
        transcript.cancelFlick()
        draft.readingId = ""
        draft.readingIndex = -1
        draft.followTail = true
        schedulePosition()
    }
    function restorePosition() {
        navigating = false
        transcript.cancelFlick()
        schedulePosition()
    }
    function alignPosition() {
        if (positioning || navigating || !ownsDraft || transcript.height <= 0 || !transcript.count) return
        positioning = true
        try {
            transcript.forceLayout()
            if (transcript.contentHeight <= transcript.height) {
                // A collapsed row can leave a reading anchor beyond the now unscrollable content.
                transcript.contentY = transcript.originY
                return
            }
            if (draft.followTail) {
                if (!transcript.atYEnd) transcript.positionViewAtEnd()
                return
            }
            const fallbackY = draft.scrollY
            const id = draft.readingId
            if (id) {
                let index = draft.readingIndex
                let item = transcript.itemAtIndex(index)
                if (!item || item.message.messageId !== id) {
                    const messages = session.messages
                    // The hint normally survives appends; only a rebuild/prepend needs a search.
                    if (index < 0 || index >= transcript.count || messages.get(index).messageId !== id) {
                        for (index = 0; index < transcript.count && messages.get(index).messageId !== id; ++index) {}
                    }
                    if (index < transcript.count) {
                        draft.readingIndex = index
                        transcript.positionViewAtIndex(index, ListView.Beginning)
                        item = transcript.itemAtIndex(index)
                    } else {
                        item = null
                    }
                }
                if (item) {
                    // A virtualized ListView estimates contentHeight. Its end estimate can
                    // precede a real delegate after another message changes height.
                    transcript.contentY = item.y + Math.min(draft.readingOffset, Math.max(0, item.height - 1))
                    return
                }
            }
            const first = transcript.originY
            const last = Math.max(first, first + transcript.contentHeight - transcript.height)
            transcript.contentY = Math.max(first, Math.min(fallbackY, last))
        } finally {
            positioning = false
        }
    }
    function loadOlder() {
        if (!ownsDraft) return
        navigating = false
        transcript.cancelFlick()
        draft.followTail = false
        rememberPosition()
        session.loadOlder()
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
            if (!root.session.loadingHistory) root.schedulePosition()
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
        model: root.session ? root.session.messages : null
        boundsBehavior: Flickable.StopAtBounds
        cacheBuffer: 300
        onMovementStarted: root.beginGesture()
        onMovementEnded: root.endGesture()
        onContentYChanged: {
            if (root.navigating) root.rememberPosition()
            else if (!root.positioning) root.schedulePosition()
        }
        onContentHeightChanged: root.schedulePosition()
        onHeightChanged: root.schedulePosition()
        onCountChanged: root.schedulePosition()
        ScrollBar.vertical: GX.ScrollBar {
            id: scrollBar
            onPressedChanged: if (pressed) root.beginGesture(); else root.endGesture()
        }
        WheelHandler {
            id: wheel
            target: null
            blocking: false // Observe the gesture; the Flickable handles the wheel.
            onActiveChanged: if (!active) root.endGesture()
            onWheel: event => {
                root.beginGesture()
                if (root.navigating) root.wheelTowardEnd = (event.pixelDelta.y || event.angleDelta.y) < 0
                root.schedulePosition()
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
            required property int index
            onYChanged: {
                if (root.ownsDraft && !root.draft.followTail && index === root.draft.readingIndex)
                    root.schedulePosition()
            }
            width: transcript.width
            message: model
            sessionId: root.session.sessionId
            extensions: root.extensions
            actionsEnabled: root.session.ready && !root.session.sending
            onToolToggleRevealRequested: (button, layoutWillChange) => {
                if (layoutWillChange && root.ownsDraft) {
                    // A user opening history wants to read here, not follow the new bottom of this row.
                    root.draft.followTail = false
                    root.rememberPosition()
                }
                layoutPass.toolToggle = button
                root.schedulePosition()
            }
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
                // Questions are presented once by ChatQuestionDock; approvals stay addressable here.
                model: root.session.pendingRequests.filter(request => request.kind !== "question")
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
    ActionIconButton {
        objectName: "jumpToLatest"
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: Metrics.spaceL
        visible: root.ownsDraft && !root.draft.followTail && !transcript.atYEnd
        glyph: "chevronDown"
        padding: Metrics.spaceM
        background: Rectangle {
            radius: width / 2
            color: GX.GxdePalette.window
            border.color: GX.GxdePalette.frameBorder
        }
        text: qsTr("回到最新消息 ↓")
        onClicked: root.jumpToLatest()
    }
}
