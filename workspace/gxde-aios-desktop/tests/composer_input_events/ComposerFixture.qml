import QtQuick
import Gxde.Desktop 1.0 as Chat
import QtQuick.Controls.Gxde 1.0 as GX

// Component fixture, NOT a Host. The session boundary follows sessionFactory and
// noExtensions in tests/qml/tst_chat.qml. ChatComposer and ChatDraft below are the
// candidate's compiled, unmodified shipping types, including native attachments.
Window {
    id: window
    width: 760
    height: 520
    visible: true
    title: "Composer input-event component test"
    property var activeSession: sessionA
    property bool darkTheme: false
    readonly property bool actualDarkTheme: GX.GxdeTheme.isDark
    color: darkTheme ? "#181818" : "#d8d8d8"
    onDarkThemeChanged: GX.GxdeTheme.isDark = darkTheme
    Component.onCompleted: GX.GxdeTheme.isDark = darkTheme

    component SessionFixture: QtObject {
        required property string sessionId
        property string fileGrantScope: "component-fixture:" + sessionId
        property bool ready: true
        property bool running: false
        property bool sending: false
        property bool cancellationPending: false
        property string mode: "queue"
        // Reported controls expose the real toolbar spacing without any Host.
        property var permissions: ({currentValue: "read-only", options: []})
        property var model: ({provider: "fixture", model: "local"})
        property string reasoningEffort: "medium"
        property string error: ""
        property string status: running ? "running" : "idle"
        property var sent: []
        property int cancelCount: 0
        signal changed()
        signal sendStarted(string requestId)
        signal sendAccepted(string requestId)
        signal sendFailed(string requestId, string error, var details)
        signal imagePromptFailed(string requestId, string reason, string originalText, var originalItems)
        // ChatSession.h uses one changed signal for these public properties.
        onReadyChanged: changed()
        onRunningChanged: changed()
        onSendingChanged: changed()
        onCancellationPendingChanged: changed()
        onModeChanged: changed()
        function send(text, attachments) {
            if (!ready || sending)
                return false
            sending = true
            sendStarted("fixture-accepted-" + (sent.length + 1))
            sent = sent.concat([{text: text, attachments: attachments}])
            return true
        }
        function accept() {
            sending = false
            sendAccepted("fixture-accepted-" + sent.length)
        }
        function cancel() {
            ++cancelCount
            cancellationPending = true
        }
    }
    SessionFixture { id: sessionA; objectName: "sessionA"; sessionId: "component-a" }
    SessionFixture { id: sessionB; objectName: "sessionB"; sessionId: "component-b" }
    Chat.ChatDraft { id: draftA; objectName: "draftA"; session: sessionA }
    Chat.ChatDraft { id: draftB; objectName: "draftB"; session: sessionB }
    QtObject {
        id: noExtensions
        property int revision: 0
        function entriesForSlot(slot, sessionId, messageId) { return [] }
        function watchSlot(slot, sessionId, messageId) { return "component-fixture-watch" }
        function unwatchSlot(token) {}
    }
    Chat.ChatComposer {
        id: composer
        x: 24; y: 24
        width: window.width - 48
        height: implicitHeight
        draft: window.activeSession === sessionB ? draftB : draftA
        session: window.activeSession
        extensions: noExtensions
        connected: true
    }
    // Same public integration contract as W4: no replacement or copied switch.
    Loader {
        id: settingsLoader
        objectName: "settingsLoader"
        x: 24; y: composer.y + composer.height + 24
        sourceComponent: composer.settingsControl
    }
}
