import QtQuick
import Gxde.Native 1.0

QtObject {
    id: root
    property var session: null
    // A detached owner can recover its original payload, but cannot acknowledge or send.
    property var replySession: null
    property string text: ""
    property var attachments: []
    property int revision: 0
    property var pending: null
    property var recoverable: []
    property string error: ""
    // Set only for a structured admission refusal bound to this draft's original prompt.
    property var admissionFailure: null
    function ownsAdmissionFailure(owner, requestId) {
        const failure = admissionFailure
        return !!failure && !!owner && owner === session && owner === failure.owner
                && !!requestId && requestId === failure.requestId
    }
    function awaitsReceipt(requestId) {
        return !!pending && !!requestId && pending.requestId === requestId
                && session === pending.owner && session === replySession
    }
    readonly property bool submitting: pending !== null
    signal queued()
    readonly property bool queueMode: !!session && session.mode === "queue"
    onQueueModeChanged: if (pending) pending.reportQueue = false
    readonly property string currentGrantScope: session ? session.fileGrantScope : ""
    onCurrentGrantScopeChanged: revokeStaleGrants()
    property var requestAnswers: Object.create(null)
    property bool followTail: true
    property real scrollY: 0
    property string readingId: ""
    property int readingIndex: -1
    property real readingOffset: 0

    onSessionChanged: {
        pending = null
        admissionFailure = null
        requestAnswers = Object.create(null)
        if (session) replySession = session
    }

    function setAnswer(eventId, questionId, value) {
        const requests = Object.assign(Object.create(null), requestAnswers)
        const answers = Object.assign(Object.create(null), requests[eventId] || {})
        answers[questionId] = value
        requests[eventId] = answers
        requestAnswers = requests
    }
    readonly property bool hasContent: text.trim().length > 0 || attachments.length > 0

    onTextChanged: ++revision
    onAttachmentsChanged: ++revision

    function append(value, items) {
        if (value && value.length)
            text += (text.length && !text.endsWith("\n") ? "\n" : "") + value
        appendAttachments(items)
    }

    function appendAttachments(items) {
        if (!items || !items.length) return
        const acquired = []
        for (const original of items) {
            const item = Object.assign({}, original)
            delete item.originalGrant // Selecting, dropping or copying a chip never grants upload permission.
            const info = SelectedFilePolicy.describe(item)
            item.deliveryMode = info.mode
            item.name = info.name
            item.fileError = info.error || ""
            if (info.mode !== "unavailable") {
                item.mime = info.mime
                item.size = info.size
                if (info.sha256) item.sha256 = info.sha256
            }
            acquired.push(item)
        }
        attachments = attachments.concat(acquired)
    }

    function setOriginalPermission(index, allow) {
        if (submitting || index < 0 || index >= attachments.length) return
        const item = Object.assign({}, attachments[index])
        if (allow) {
            if (!session || !session.ready || !currentGrantScope) return
            const result = SelectedFilePolicy.authorize(item, session.sessionId, currentGrantScope)
            if (!result.grant) { error = result.error; return }
            item.originalGrant = result.grant
        } else {
            delete item.originalGrant
        }
        const updated = attachments.slice()
        updated[index] = item
        attachments = updated
        error = ""
    }

    function revokeStaleGrants() {
        if (!attachments.some(item => item.originalGrant && item.originalGrant.scope !== currentGrantScope)) return
        attachments = attachments.map(item => {
            if (!item.originalGrant || item.originalGrant.scope === currentGrantScope) return item
            const safe = Object.assign({}, item)
            delete safe.originalGrant
            return safe
        })
        error = qsTr("连接或工作区已改变；原件上传授权已撤销，附件仍在草稿中。")
    }

    function removeAttachment(index) {
        let remaining = attachments.slice()
        remaining.splice(index, 1)
        attachments = remaining
    }
    function recoverImagePrompt(id, reason, originalText, originalItems) {
        // A late model error belongs to this session and the originating request,
        // never to whichever editor happens to be open when it arrives.
        error = reason
        if (!hasContent && !submitting) {
            text = originalText
            appendAttachments(originalItems)
        } else if (!recoverable.some(entry => entry.id === id)) {
            recoverable = recoverable.concat([{id: id, text: originalText, items: originalItems, reason: reason}])
        }
    }
    function restoreSubmission(id) {
        const entry = recoverable.find(row => row.id === id)
        if (!entry) return
        append(entry.text, entry.items)
        recoverable = recoverable.filter(row => row.id !== id)
        error = entry.reason
    }

    function submit() {
        if (!session || !session.ready || submitting || !hasContent)
            return false
        error = ""
        admissionFailure = null
        pending = { owner: session, requestId: "", text: text, attachments: attachments,
                    revision: revision, reportQueue: queueMode }
        if (!session.send(pending.text, pending.attachments)) {
            pending = null
            return false
        }
        return true
    }

    property Connections replies: Connections {
        target: root.replySession
        function onSendStarted(requestId) {
            const p = root.pending
            if (p && requestId && !p.requestId && p.owner === root.session && p.owner === root.replySession)
                p.requestId = requestId
        }
        function onSendAccepted(requestId) {
            if (!root.awaitsReceipt(requestId))
                return
            const reportQueue = root.pending.reportQueue && root.revision === root.pending.revision
            if (root.revision === root.pending.revision) {
                root.text = ""
                root.attachments = []
            }
            root.pending = null
            root.error = ""
            if (reportQueue) root.queued()
        }
        function onSendFailed(requestId, error, details) {
            if (!root.awaitsReceipt(requestId)) return
            const owner = root.session
            if (details.code === "session/attachment-invalid" && details.reason === "MODEL_DOES_NOT_SUPPORT_IMAGES") {
                root.admissionFailure = { owner: owner, sessionId: owner.sessionId, requestId: requestId,
                    code: details.code, reason: details.reason, diagnostic: error,
                    message: qsTr("当前模型不支持图片。图片和文字已保留，请换用支持图片的模型后重试。") }
            }
            // All other failures keep their native session/connection presentation.
            root.pending = null
        }
        function onImagePromptFailed(requestId, reason, originalText, originalItems) {
            root.recoverImagePrompt(requestId, reason, originalText, originalItems)
        }
    }
}
