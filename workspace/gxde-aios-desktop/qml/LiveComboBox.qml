import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX

GX.ComboBox {
    id: control
    required property var sourceModel
    required property var owner
    required property var identityRoles
    property var displayRoles: [textRole]
    property var selection: null
    signal chosen(var row, int sourceIndex)

    // The backend's shared NOTIFY signals also announce unrelated changes.
    // Do not reset a pressed delegate or keyboard highlight for equal rows.
    model: state.rows
    currentIndex: -1

    QtObject {
        id: state
        property bool ready: false
        property var rows: []
        property var selection: null
        property int generation: 0
        property int intentGeneration: -1
        property var intentOwner: null
        property var gestureRow: null
        property bool armed: false
        property int heldKey: 0
        property int heldGeneration: -1
    }

    function sameIdentity(left, right) {
        if (left === right) return true
        if (!left || !right) return false
        for (const role of identityRoles)
            if (left[role] !== right[role]) return false
        return true
    }
    function indexOfIdentity(row, rows) {
        if (!row) return -1
        for (let i = 0; i < rows.length; ++i)
            if (sameIdentity(row, rows[i])) return i
        return -1
    }
    function sameRows(left, right) {
        if (left.length !== right.length) return false
        for (let i = 0; i < left.length; ++i) {
            if (!sameIdentity(left[i], right[i])) return false
            for (const role of displayRoles)
                if (left[i][role] !== right[i][role]) return false
        }
        return true
    }
    function syncSelection() {
        currentIndex = indexOfIdentity(selection, state.rows)
    }
    function invalidate() {
        ++state.generation
        state.armed = false
        state.gestureRow = null
        if (popup.visible) {
            // A reset cannot silently transfer the old highlight/press to a
            // different identity. Return focus and require a fresh choice.
            popup.close()
            if (visible && enabled) forceActiveFocus(Qt.OtherFocusReason)
        }
    }
    function refreshRows() {
        if (!state.ready || sameRows(state.rows, sourceModel)) return
        invalidate()
        // QVariantList wrappers remain attached to their Qt property. Keep
        // plain rows so a later NOTIFY cannot rewrite the previous identities.
        const rows = []
        for (let i = 0; i < sourceModel.length; ++i) {
            const source = sourceModel[i]
            const row = {}
            for (const role of identityRoles) row[role] = source[role]
            for (const role of displayRoles) row[role] = source[role]
            rows.push(row)
        }
        state.rows = rows
        // Qt may choose index zero when its delegate model is replaced.
        syncSelection()
    }
    function beginChoice(index) {
        state.intentGeneration = state.generation
        state.intentOwner = owner
        state.gestureRow = index >= 0 && index < state.rows.length ? state.rows[index] : null
        state.armed = true
    }

    onSourceModelChanged: refreshRows()
    onOwnerChanged: if (state.ready) invalidate()
    onEnabledChanged: if (state.ready && !enabled) invalidate()
    onVisibleChanged: if (state.ready && !visible) invalidate()
    onSelectionChanged: {
        if (!state.ready) return
        if (popup.visible && !sameIdentity(state.selection, selection)) invalidate()
        state.selection = selection
        syncSelection()
    }
    Component.onCompleted: {
        state.ready = true
        refreshRows()
        state.selection = selection
        syncSelection()
    }
    Connections {
        target: control.popup
        function onAboutToShow() { control.beginChoice(-1) }
    }
    Keys.priority: Keys.BeforeItem
    Keys.onPressed: event => {
        event.accepted = false
        if (event.isAutoRepeat && state.heldKey === event.key
                && state.heldGeneration !== state.generation) {
            event.accepted = true
            return
        }
        state.heldKey = event.key
        state.heldGeneration = state.generation
        const confirms = event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space
        beginChoice(confirms && popup.visible ? highlightedIndex : -1)
    }
    Keys.onReleased: event => {
        // Enter/Space are committed on release by the real ComboBox. A refresh
        // between press and release must not turn into a new-owner selection.
        event.accepted = state.heldKey === event.key && state.heldGeneration !== state.generation
        if (!event.isAutoRepeat) state.heldKey = 0
    }
    onActivated: index => {
        const row = state.rows[index]
        const sourceIndex = indexOfIdentity(row, sourceModel)
        const accepted = state.armed && enabled && state.intentOwner === owner
                && state.intentGeneration === state.generation && sourceIndex >= 0
                && (!state.gestureRow || sameIdentity(state.gestureRow, row))
        state.armed = false
        if (accepted) chosen(sourceModel[sourceIndex], sourceIndex)
        syncSelection()
    }
}
