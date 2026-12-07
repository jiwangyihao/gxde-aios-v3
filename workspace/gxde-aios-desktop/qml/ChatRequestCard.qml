import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ChatColors.js" as Colors
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

SurfaceCard {
    id: root
    required property var request
    required property var session
    required property var draft
    property bool notificationTarget: false
    readonly property bool isQuestion: request.kind === "question"
    Accessible.role: Accessible.Grouping
    Accessible.name: isQuestion ? qsTr("问题回答卡片") : qsTr("审批请求")
    property real heightLimit: 540
    readonly property var questions: request.questions || []
    readonly property var answers: draft.requestAnswers[request.eventId] || ({})
    property double clock: Date.now()
    readonly property double deadline: Date.now() + (request.remainingMs || 0)
    readonly property int remainingSeconds: Math.max(0, Math.ceil((deadline - clock) / 1000))
    property string error: ""
    readonly property bool replyEnabled: request.state === "pending" && session.ready
                                         && request.sessionId === session.sessionId
                                         && (request.continued || !request.timed || remainingSeconds > 0)
    readonly property bool allAnswered: {
        if (!questions.length)
            return false
        for (const question of questions) {
            const value = answers[question.id]
            if (!value || (!(value.selected || []).length && !(value.custom || "").trim().length))
                return false
        }
        return true
    }
    padding: isQuestion ? 0 : 14
    implicitHeight: isQuestion ? Math.min(heightLimit, scroller.contentHeight + Metrics.rowHeight + 1)
                               : approvalContent.implicitHeight + topPadding + bottomPadding
    onRequestChanged: clock = Date.now()

    function focusNotifiedApproval() {
        notificationHeading.forceActiveFocus(Qt.OtherFocusReason)
    }

    function captureApproval() {
        if (!replyEnabled || !session.approvalIntent)
            return null
        return {session: session, sessionId: request.sessionId, eventId: request.eventId,
                epoch: request.epoch, intent: session.approvalIntent}
    }

    function approve(decision, captured) {
        if (!replyEnabled || !captured || captured.session !== session
                || captured.sessionId !== request.sessionId || captured.eventId !== request.eventId
                || captured.epoch !== request.epoch || captured.intent !== session.approvalIntent)
            return false
        const accepted = captured.session.respondApproval(captured.eventId, decision,
                                                           captured.sessionId, captured.epoch, captured.intent)
        error = accepted ? "" : qsTr("审批决定未提交。请检查连接和请求状态。")
        return accepted
    }

    function ignoreRepeatedApprovalKey(event) {
        if (event.isAutoRepeat && (event.key === Qt.Key_Space || event.key === Qt.Key_Return || event.key === Qt.Key_Enter))
            event.accepted = true
    }
    function questionOwner() {
        return replyEnabled && isQuestion && draft.session === session
            ? {session: session, draft: draft, event: request.eventId, epoch: request.epoch} : null
    }
    function matchesQuestion(owner) {
        return !!owner && replyEnabled && isQuestion && owner.session === session && draft.session === session
            && owner.draft === draft && owner.event === request.eventId && owner.epoch === request.epoch
    }
    function submitAnswers(owner = questionOwner()) {
        if (!allAnswered || !matchesQuestion(owner))
            return false
        const response = questions.map(question => {
            const value = answers[question.id]
            const answer = {id: question.id, selected: value.selected || []}
            if ((value.custom || "").trim()) answer.custom = value.custom
            return answer
        })
        const accepted = owner.session.answerQuestion(owner.event, response)
        error = accepted ? "" : qsTr("回答没有提交。请检查连接，再回到这张卡片。")
        return accepted
    }
    function cancelAnswers(owner) {
        if (!matchesQuestion(owner)) return false
        const accepted = owner.session.rejectQuestion(owner.event)
        error = accepted ? "" : qsTr("无法取消：请求可能已失效。")
        return accepted
    }

    background: Rectangle {
        radius: Metrics.radiusL
        color: root.isQuestion ? root.palette.base : GX.GxdePalette.window
        border.color: !root.isQuestion && root.replyEnabled ? GX.GxdePalette.highlight : GX.GxdePalette.frameBorder
        border.width: root.notificationTarget ? 3 : 1
        // Software rendering also needs a shadow; paint only inexpensive rounded bands.
        Repeater {
            model: root.isQuestion ? 5 : 0
            Rectangle {
                required property int index
                z: -1
                x: -1 - index; y: 2 - index
                width: parent.width + 2 * (index + 1); height: parent.height + 2 * (index + 1)
                radius: Metrics.radiusL + index
                color: Qt.rgba(0, 0, 0, 0.024)
            }
        }
    }
    Timer {
        interval: 250
        repeat: true
        running: root.request.timed && !root.request.continued && root.replyEnabled
        onTriggered: root.clock = Date.now()
    }
    ColumnLayout {
        id: approvalContent
        visible: !root.isQuestion
        anchors.fill: parent
        spacing: Metrics.spaceL
        GX.Label {
            id: notificationHeading
            objectName: "notifiedApprovalHeading"
            Layout.fillWidth: true
            visible: root.notificationTarget
            text: qsTr("通知对应的审批：%1\n请查看下方请求和状态。打开通知不会提交审批决定。").arg(root.request.eventId)
            textFormat: Text.PlainText
            wrapMode: Text.WrapAnywhere
            font.bold: true
            Accessible.name: text
            Accessible.description: qsTr("会话 %1；审批事件 %2").arg(root.request.sessionId).arg(root.request.eventId)
            Keys.onPressed: event => {
                if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space)
                    event.accepted = true
            }
        }
        RowLayout {
            Layout.fillWidth: true
            GX.Label {
                Layout.fillWidth: true
                text: root.request.kind === "approval" ? qsTr("需要你的许可") : qsTr("需要你的回答")
                font.bold: true
            }
            GX.Label {
                text: root.request.state === "sending" ? qsTr("正在提交…")
                      : root.request.approvalOutcome === "rejected" ? qsTr("已拒绝，未执行此操作")
                      : root.request.approvalOutcome === "allowed-once" ? qsTr("已允许这一次")
                      : root.request.approvalOutcome === "cancelled" ? qsTr("审批已取消，未获许可")
                      : root.request.approvalOutcome === "unavailable" ? qsTr("没有可用审批通道，未获许可")
                      : root.request.state === "resolved" ? qsTr("已处理")
                      : root.request.state === "stale" ? qsTr("已失效")
                      : root.request.continued ? qsTr("可在新回合回答")
                      : root.request.timed ? qsTr("剩余 %1 秒").arg(root.remainingSeconds)
                      : qsTr("等待处理")
                opacity: 0.7
            }
        }
        GX.Label {
            Layout.fillWidth: true
            visible: (root.request.toolName || "").length > 0
            text: qsTr("工具：%1").arg(root.request.toolName || "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        GX.Label {
            Layout.fillWidth: true
            visible: (root.request.reason || "").length > 0
            text: root.request.reason || ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            visible: root.request.kind === "approval"
            GX.Button {
                highlighted: true
                objectName: "approvalAllow"
                text: qsTr("允许这一次")
                enabled: root.replyEnabled
                property var pressedApproval: null
                onPressed: pressedApproval = root.captureApproval()
                onCanceled: pressedApproval = null
                Keys.onPressed: event => root.ignoreRepeatedApprovalKey(event)
                Keys.onReleased: event => root.ignoreRepeatedApprovalKey(event)
                onClicked: {
                    // Accessibility may activate without a preceding pointer/key press.
                    const captured = pressedApproval || root.captureApproval()
                    pressedApproval = null
                    root.approve("allow", captured)
                }
            }
            GX.Button {
                objectName: "approvalDeny"
                text: qsTr("拒绝")
                enabled: root.replyEnabled
                property var pressedApproval: null
                onPressed: pressedApproval = root.captureApproval()
                onCanceled: pressedApproval = null
                Keys.onPressed: event => root.ignoreRepeatedApprovalKey(event)
                Keys.onReleased: event => root.ignoreRepeatedApprovalKey(event)
                onClicked: {
                    const captured = pressedApproval || root.captureApproval()
                    pressedApproval = null
                    root.approve("deny", captured)
                }
            }
            GX.Button {
                objectName: "approvalPass"
                text: qsTr("转交审批")
                enabled: root.replyEnabled
                property var pressedApproval: null
                onPressed: pressedApproval = root.captureApproval()
                onCanceled: pressedApproval = null
                Keys.onPressed: event => root.ignoreRepeatedApprovalKey(event)
                Keys.onReleased: event => root.ignoreRepeatedApprovalKey(event)
                onClicked: {
                    const captured = pressedApproval || root.captureApproval()
                    pressedApproval = null
                    root.approve("pass", captured)
                }
            }
        }
        GX.Label {
            Layout.fillWidth: true
            visible: root.request.kind === "approval" && !root.session.ready && root.request.state === "pending"
            text: qsTr("会话尚未就绪。请在同步完成后决定是否允许。")
            wrapMode: Text.Wrap
        }
        GX.Label {
            Layout.fillWidth: true
            visible: root.error.length > 0
            text: root.error
            textFormat: Text.PlainText
            color: Colors.errorInk(GX.GxdePalette)
            wrapMode: Text.Wrap
        }
    }
    component AnswerButton: GX.Button {
        required property bool submit
        property var pressedOwner: null
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        Layout.fillHeight: true
        flat: true
        focusPolicy: Qt.StrongFocus
        enabled: root.replyEnabled && (!submit || root.allAnswered)
        Accessible.description: answerHint.text
        onPressed: pressedOwner = root.questionOwner()
        onCanceled: pressedOwner = null
        Keys.onPressed: event => root.ignoreRepeatedApprovalKey(event)
        Keys.onReleased: event => root.ignoreRepeatedApprovalKey(event)
        onClicked: {
            const owner = pressedOwner || root.questionOwner()
            pressedOwner = null
            if (submit) root.submitAnswers(owner)
            else root.cancelAnswers(owner)
        }
        contentItem: GX.Label {
            text: parent.text
            textFormat: Text.PlainText
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            color: parent.submit ? GX.GxdePalette.highlight : Colors.errorInk(GX.GxdePalette)
            opacity: parent.enabled ? 1 : 0.58
        }
    }
    ColumnLayout {
        id: questionForm
        anchors.fill: parent
        visible: root.isQuestion
        spacing: 0
        Flickable {
            id: scroller
            objectName: "questionViewport"
            Accessible.role: Accessible.Pane
            Accessible.name: qsTr("问题选项内容")
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            contentWidth: width
            contentHeight: body.implicitHeight + 2 * Metrics.spaceXL
            ScrollBar.vertical: GX.ScrollBar { policy: ScrollBar.AsNeeded }
            function reveal(item) {
                if (!visible || !item || !body.containsItem(item) || item.height <= 0) return
                const y = item.mapToItem(contentItem, 0, 0).y
                if (y < contentY) contentY = Math.max(0, y)
                else if (y + item.height > contentY + height)
                    contentY = Math.max(0, Math.min(contentHeight - height, y + Math.min(item.height, height) - height))
            }
            Connections {
                target: root.Window.window
                function onActiveFocusItemChanged() { scroller.reveal(root.Window.window.activeFocusItem) }
            }
            ColumnLayout {
                id: body
                x: Metrics.spaceXL; y: Metrics.spaceXL
                width: Math.max(0, scroller.width - 2 * Metrics.spaceXL)
                spacing: Metrics.spaceXL
                function containsItem(item) {
                    for (let p = item; p; p = p.parent) if (p === body) return true
                    return false
                }
                Repeater {
                    model: root.isQuestion ? root.questions : []
                    delegate: ChatQuestion {
                        required property var modelData
                        Layout.fillWidth: true
                        question: modelData
                        value: root.answers[question.id] || ({selected: [], custom: ""})
                        replyEnabled: root.replyEnabled
                        onChanged: answer => {
                            if (root.replyEnabled && root.draft.session === root.session)
                                root.draft.setAnswer(root.request.eventId, question.id, answer)
                        }
                    }
                }
                GX.Label {
                    id: answerHint
                    objectName: "answerHint"
                    Layout.fillWidth: true
                    visible: root.isQuestion && root.request.state === "pending"
                    text: root.request.sessionId !== root.session.sessionId ? qsTr("请回到这个问题所在的会话回答。")
                        : !root.session.ready ? qsTr("会话尚未就绪。请在同步完成后提交回答。")
                        : !root.replyEnabled ? qsTr("答题时间已到，不能再提交这次回答。")
                        : !root.allAnswered ? qsTr("还有问题未回答。请为每个问题选择选项或填写回答。")
                        : root.request.continued ? qsTr("回答尚未发送。提交后会开始新回合。")
                        : qsTr("回答已填好。点“提交回答”发送。")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    font.pixelSize: Metrics.smallSize
                    opacity: 0.72
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: text.length > 0
                    text: root.error
                    textFormat: Text.PlainText
                    color: Colors.errorInk(GX.GxdePalette)
                    wrapMode: Text.Wrap
                }
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: GX.GxdePalette.frameBorder }
        RowLayout {
            id: footer
            objectName: "questionFooter"
            Layout.fillWidth: true
            Layout.preferredHeight: Metrics.rowHeight
            Layout.minimumHeight: Metrics.rowHeight
            Layout.maximumHeight: Metrics.rowHeight
            spacing: 0
            AnswerButton {
                objectName: "cancelAnswers"
                submit: false
                text: root.request.continued ? qsTr("忽略此问题") : qsTr("取消")
            }
            Rectangle { implicitWidth: 1; Layout.fillHeight: true; color: GX.GxdePalette.frameBorder }
            AnswerButton {
                objectName: "submitAnswers"
                submit: true
                text: root.request.continued ? qsTr("作为新回合发送回答") : qsTr("提交回答")
            }
        }
    }
}
