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
    padding: 14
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
    function submitAnswers() {
        if (!replyEnabled || !allAnswered)
            return false
        let response = []
        for (const question of questions) {
            const value = answers[question.id]
            let answer = { id: question.id, selected: value.selected || [] }
            if ((value.custom || "").length)
                answer.custom = value.custom
            response.push(answer)
        }
        const accepted = session.answerQuestion(request.eventId, response)
        error = accepted ? "" : qsTr("回答没有提交。请检查连接，再回到这张卡片。")
        return accepted
    }

    background: Rectangle {
        radius: Metrics.radiusL
        color: GX.GxdePalette.window
        border.color: root.replyEnabled ? GX.GxdePalette.highlight : GX.GxdePalette.frameBorder
        border.width: root.notificationTarget ? 3 : 1
    }
    Timer {
        interval: 250
        repeat: true
        running: root.request.timed && !root.request.continued && root.replyEnabled
        onTriggered: root.clock = Date.now()
    }
    ColumnLayout {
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
        GX.Label {
            Layout.fillWidth: true
            objectName: "answerHint"
            visible: root.request.kind === "question" && root.request.state === "pending"
            text: root.request.sessionId !== root.session.sessionId ? qsTr("请回到这个问题所在的会话回答。")
                : !root.session.ready ? qsTr("会话尚未就绪。请在同步完成后提交回答。")
                : !root.replyEnabled ? qsTr("答题时间已到，不能再提交这次回答。")
                : !root.allAnswered ? qsTr("还有问题未回答。请为每个问题选择选项或填写回答。")
                : root.request.continued ? qsTr("回答尚未发送。提交后会开始新回合。")
                : qsTr("回答已填好。点“提交回答”发送。")
            wrapMode: Text.Wrap
            opacity: 0.75
        }
        Repeater {
            model: root.request.kind === "question" ? root.questions : []
            delegate: ChatQuestion {
                required property var modelData
                Layout.fillWidth: true
                question: modelData
                value: root.answers[question.id] || ({ selected: [], custom: "" })
                replyEnabled: root.replyEnabled
                onChanged: answer => root.draft.setAnswer(root.request.eventId, question.id, answer)
            }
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
        RowLayout {
            visible: root.request.kind === "question"
            GX.Button {
                highlighted: true
                objectName: "submitAnswers"
                text: root.request.continued ? qsTr("作为新回合发送回答") : qsTr("提交回答")
                enabled: root.replyEnabled && root.allAnswered
                onClicked: root.submitAnswers()
            }
            GX.Button {
                text: root.request.continued ? qsTr("忽略此问题") : qsTr("不回答")
                enabled: root.replyEnabled
                onClicked: {
                    if (!root.session.rejectQuestion(root.request.eventId))
                        root.error = qsTr("无法取消：请求可能已失效。")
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
}
