import QtQuick
import QtQuick.Window
import QtTest
import "../../qml" as App

Item {
    id: page
    width: 720
    height: 640

    ListModel { id: sessions }
    QtObject {
        id: engine
        property var sessions: sessionsModel
        property var selectedSession: null
        property bool connected: true
        signal changed()
        signal sessionRemoved(string sessionId)
        onConnectedChanged: changed()
        function sessionForId(id) {
            for (let i = 0; i < sessions.count; ++i) {
                const entry = sessions.get(i)
                if (entry.sessionId === id) return entry.session
            }
            return null
        }
    }
    property var sessionsModel: sessions
    readonly property var sessionEngine: engine
    Component {
        id: sessionFactory
        QtObject { required property string sessionId }
    }
    App.DraftDestinationDialog {
        id: chooser
        engine: page.sessionEngine
        transientParent: page.Window.window
        availableArea: Qt.rect(0, 0, page.width, page.height)
    }
    SignalSpy { id: transfers; target: chooser; signalName: "transferRequested" }
    SignalSpy { id: accepts; target: chooser; signalName: "accepted" }

    TestCase {
        id: testCase
        name: "LiveDraftDestination"
        when: windowShown
        property var targets: []
        property var list: null
        property var join: null
        readonly property string firstId: "15a02ab1-8b22-4c40-a0e1-cf02237ab001"
        readonly property string secondId: "15a02ab1-8b22-4c40-a0e1-cf02237ab002"
        readonly property string thirdId: "15a02ab1-8b22-4c40-a0e1-cf02237ab003"

        function descendant(root, predicate) {
            if (predicate(root)) return root
            const children = root.children || []
            for (let i = 0; i < children.length; ++i) {
                const found = descendant(children[i], predicate)
                if (found) return found
            }
            return null
        }
        function append(session) {
            sessions.append({sessionId: session.sessionId, title: "Same title", cwd: "/workspace",
                             session: session})
        }
        function row(id) {
            for (let i = 0; i < list.count; ++i) {
                const item = list.itemAtIndex(i)
                if (item && item.sessionId === id) return item
            }
            return null
        }
        function indexOf(id) {
            for (let i = 0; i < sessions.count; ++i) {
                if (sessions.get(i).sessionId === id) return i
            }
            return -1
        }
        function remove(id) {
            sessions.remove(indexOf(id))
            if (engine.selectedSession && engine.selectedSession.sessionId === id)
                engine.selectedSession = null
            engine.sessionRemoved(id)
        }
        function openChooser() {
            chooser.choose("Unsent original draft", [{name: "original.png", data: "original-bytes"}])
            tryCompare(chooser, "visible", true)
            chooser.requestActivate()
            tryCompare(chooser, "active", true)
            list = descendant(chooser.contentItem, item => item instanceof ListView)
            verify(list !== null)
            join = findChild(chooser, "confirmDraftDestination")
            verify(join !== null)
            tryVerify(() => row(thirdId) !== null)
            verify(waitForRendering(list, 1000))
        }
        function focusRow(id) {
            list.currentIndex = indexOf(id)
            list.forceActiveFocus(Qt.TabFocusReason)
            tryVerify(() => row(id).activeFocus)
        }
        function selected(id) {
            for (let i = 0; i < list.count; ++i) {
                const item = list.itemAtIndex(i)
                verify(item !== null)
                compare(item.Accessible.selected, item.sessionId === id)
                compare(item.highlighted, item.sessionId === id)
                compare(item.Accessible.selectable, engine.connected)
                compare(item.enabled, engine.connected)
            }
        }
        function commit(id, key) {
            focusRow(id)
            const activationKey = key === undefined ? Qt.Key_Space : key
            keyPress(activationKey)
            wait(40)
            keyRelease(activationKey)
            tryVerify(() => chooser.destination === engine.sessionForId(id), 1000,
                      "Commit must retain UUID " + id + "; focused=" +
                      (list.currentItem && list.currentItem.sessionId) + "; destination=" +
                      (chooser.destination && chooser.destination.sessionId))
            selected(id)
            compare(transfers.count, 0)
        }
        function submit(id) {
            join.forceActiveFocus(Qt.TabFocusReason)
            keyPress(Qt.Key_Space)
            wait(40)
            keyRelease(Qt.Key_Space)
            compare(transfers.count, 1)
            compare(transfers.signalArguments[0][0].sessionId, id)
            compare(transfers.signalArguments[0][1], "Unsent original draft")
            compare(transfers.signalArguments[0][2][0].data, "original-bytes")
            compare(accepts.count, 1)
            tryCompare(chooser, "visible", false)
            wait(40)
            compare(transfers.count, 1)
        }
        function init() {
            sessions.clear()
            targets = [firstId, secondId, thirdId].map(id =>
                createTemporaryObject(sessionFactory, page, {sessionId: id}))
            for (const target of targets) append(target)
            engine.connected = true
            engine.selectedSession = targets[0]
            transfers.clear()
            accepts.clear()
            openChooser()
        }
        function cleanup() {
            if (chooser.visible) chooser.reject()
            tryCompare(chooser, "visible", false)
            sessions.clear()
            engine.selectedSession = null
            list = null
            join = null
        }
        function test_reorderKeepsFocusedAndCommittedUuid() {
            commit(secondId)
            sessions.move(1, 0, 1)
            wait(40)
            compare(list.currentItem.sessionId, secondId)
            verify(row(secondId).activeFocus)
            selected(secondId)
            compare(transfers.count, 0)
            keyClick(Qt.Key_Down)
            compare(list.currentItem.sessionId, firstId)
            selected(secondId)
            keyClick(Qt.Key_Return)
            selected(firstId)
            compare(transfers.count, 0)
            keyClick(Qt.Key_Tab)
            verify(join.activeFocus)
            submit(firstId)
        }
        function test_removeCommittedTargetClearsJoin() {
            commit(secondId)
            remove(secondId)
            wait(40)
            console.info("removed committed: destination", chooser.destination && chooser.destination.sessionId,
                         "focus", list.currentItem && list.currentItem.sessionId, "join", join.enabled)
            compare(chooser.destination, null)
            compare(join.enabled, false)
            selected("")
            compare(transfers.count, 0)
            commit(thirdId, Qt.Key_Enter)
            submit(thirdId)
        }
        function test_removeCommittedTargetBetweenJoinPressAndRelease() {
            commit(secondId)
            join.forceActiveFocus(Qt.TabFocusReason)
            keyPress(Qt.Key_Space)
            wait(40)
            remove(secondId)
            wait(40)
            keyRelease(Qt.Key_Space)
            wait(40)
            compare(transfers.count, 0)
            compare(chooser.visible, true)
            compare(join.enabled, false)
            selected("")
            commit(thirdId)
            submit(thirdId)
        }
        function test_removeOtherTargetKeepsFocusedChoice() {
            commit(secondId)
            remove(firstId)
            wait(40)
            compare(list.currentItem.sessionId, secondId)
            verify(row(secondId).activeFocus)
            selected(secondId)
            compare(transfers.count, 0)
            submit(secondId)
        }
        function test_removeFocusedTargetBetweenPressAndRelease() {
            focusRow(secondId)
            keyPress(Qt.Key_Space)
            wait(40)
            remove(secondId)
            wait(40)
            keyRelease(Qt.Key_Space)
            wait(40)
            selected(firstId)
            compare(chooser.destination, targets[0])
            compare(transfers.count, 0)
            submit(firstId)
        }
        function test_reorderBetweenPressAndRelease() {
            focusRow(secondId)
            keyPress(Qt.Key_Space)
            wait(40)
            sessions.move(1, 0, 1)
            wait(40)
            keyRelease(Qt.Key_Space)
            selected(secondId)
            compare(list.currentItem.sessionId, secondId)
            compare(transfers.count, 0)
            submit(secondId)
        }
        function test_disconnectBetweenJoinPressAndReleaseDoesNotReplay() {
            commit(secondId)
            join.forceActiveFocus(Qt.TabFocusReason)
            keyPress(Qt.Key_Space)
            wait(40)
            engine.connected = false
            wait(40)
            selected("")
            compare(join.enabled, false)
            compare(transfers.count, 0)
            engine.connected = true
            wait(40)
            keyRelease(Qt.Key_Space)
            wait(40)
            compare(transfers.count, 0)
            compare(chooser.visible, true)
            selected("")
            compare(join.enabled, false)
            commit(secondId)
            submit(secondId)
        }
        function test_disconnectBetweenRowPressAndReleaseDoesNotSelect() {
            focusRow(secondId)
            keyPress(Qt.Key_Space)
            wait(40)
            engine.connected = false
            wait(40)
            selected("")
            verify(!row(secondId).activeFocus)
            engine.connected = true
            wait(40)
            keyRelease(Qt.Key_Space)
            wait(40)
            selected("")
            compare(join.enabled, false)
            compare(transfers.count, 0)
            commit(secondId)
            submit(secondId)
        }
        function test_openDisconnectedRequiresFreshSelectionAfterReconnect() {
            chooser.reject()
            tryCompare(chooser, "visible", false)
            engine.connected = false
            openChooser()
            const offlineDestination = chooser.destination
            const offlineSelected = row(firstId).Accessible.selected
            compare(join.enabled, false)
            for (let i = 0; i < list.count; ++i) {
                verify(!list.itemAtIndex(i).enabled)
                verify(!list.itemAtIndex(i).Accessible.selectable)
            }
            engine.connected = true
            wait(40)
            console.info("opened offline then reconnected: destination",
                         chooser.destination && chooser.destination.sessionId, "join", join.enabled)
            compare(offlineDestination, null)
            compare(offlineSelected, false)
            compare(chooser.destination, null)
            compare(join.enabled, false)
            selected("")
            compare(transfers.count, 0)
            commit(secondId)
            submit(secondId)
        }
        function test_resetDoesNotReuseRemovedSessionObject() {
            commit(secondId)
            sessions.clear()
            engine.selectedSession = null
            wait(40)
            verify(!list.activeFocus)
            const replacement = createTemporaryObject(sessionFactory, page, {sessionId: secondId})
            append(replacement)
            wait(40)
            compare(chooser.destination, null)
            compare(join.enabled, false)
            selected("")
            compare(transfers.count, 0)
            commit(secondId)
            submit(secondId)
            compare(transfers.signalArguments[0][0], replacement)
        }
    }
}
