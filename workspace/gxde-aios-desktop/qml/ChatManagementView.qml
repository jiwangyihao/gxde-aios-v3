import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

FocusScope {
    id: root
    required property var controller
    property string page: "memory"
    signal closeRequested()

    readonly property bool memoryPage: page === "memory"
    readonly property var scopeRevision: controller ? controller.scopeRevision : 0
    readonly property var selectedSession: controller ? controller.session : null
    readonly property var selectedTransport: controller ? controller.transport : null
    readonly property bool online: !!selectedTransport && selectedTransport.authenticated
    readonly property bool sessionReady: !!selectedSession && selectedSession.ready
    readonly property bool busy: !!controller && controller.busy
    readonly property string readError: !memoryPage && controller ? controller.error : ""
    readonly property string skillsState: controller ? controller.skillsState : "unknown"
    readonly property bool catalogReady: visible && !memoryPage && online && sessionReady
        && skillsState === "ready"
    readonly property string stateText: {
        if (!controller) return qsTr("管理功能暂不可用。")
        if (!online) return qsTr("当前宿主已离线，无法读取管理数据。")
        if (!selectedSession) return qsTr("请先选择一个会话，以确定当前宿主的管理范围。")
        if (!sessionReady) return qsTr("正在等待当前会话准备就绪。")
        if (memoryPage) return ""
        if (skillsState === "loading") return qsTr("正在从当前宿主读取技能目录…")
        if (skillsState === "unsupported") return qsTr("当前宿主不支持读取技能目录。")
        if (skillsState === "error") return readError
        if (skillsState === "ready")
            return controller.skills.length ? "" : qsTr("此次查询未返回可用技能。")
        return qsTr("尚未读取当前会话的技能目录。")
    }

    QtObject {
        id: state
        property bool initialized: false
        property int generation: 0
        property var openedController: null
    }

    function focusEntry() {
        if (visible) backButton.forceActiveFocus(Qt.TabFocusReason)
    }

    function updateLifecycle() {
        if (!state.initialized) return
        const target = visible && page === "skills" ? controller : null
        if (state.openedController === target) return
        const previous = state.openedController
        state.openedController = null
        if (previous) previous.close()
        if (target) {
            state.openedController = target
            target.open()
        }
    }

    onControllerChanged: {
        if (!state.initialized) return
        ++state.generation
        updateLifecycle()
    }
    onPageChanged: {
        if (!state.initialized) return
        ++state.generation
        updateLifecycle()
        focusEntry()
    }
    onScopeRevisionChanged: {
        if (!state.initialized) return
        ++state.generation
        if (catalogue.activeFocus) focusEntry()
        catalogue.currentIndex = -1
        catalogue.positionViewAtBeginning()
    }
    onVisibleChanged: {
        if (!state.initialized) return
        ++state.generation
        updateLifecycle()
        focusEntry()
    }
    Component.onCompleted: {
        state.initialized = true
        updateLifecycle()
        focusEntry()
    }
    Component.onDestruction: {
        state.initialized = false
        const previous = state.openedController
        state.openedController = null
        if (previous) previous.close()
    }

    Keys.onEscapePressed: event => {
        event.accepted = event.modifiers === Qt.NoModifier
        if (event.accepted) closeRequested()
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Metrics.spaceXL
        spacing: Metrics.spaceL

        RowLayout {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            GX.Button {
                id: backButton
                objectName: "managementBack"
                text: qsTr("返回聊天")
                flat: true
                focusPolicy: Qt.StrongFocus
                Accessible.name: text
                onClicked: root.closeRequested()
            }
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: root.memoryPage ? qsTr("记忆") : qsTr("技能")
                textFormat: Text.PlainText
                font.pixelSize: Metrics.titleSize
                font.weight: Font.DemiBold
                elide: Text.ElideRight
                Accessible.role: Accessible.Heading
            }
            GX.BusyIndicator {
                implicitWidth: 24
                implicitHeight: 24
                running: root.visible && !root.memoryPage && root.busy
                visible: running
                Accessible.name: qsTr("正在读取技能目录")
            }
            GX.Button {
                id: refreshButton
                objectName: "managementRefresh"
                property int pressGeneration: -1
                property var pressController: null
                text: qsTr("重新读取")
                visible: !root.memoryPage
                enabled: !!root.controller && root.online && root.sessionReady && !root.busy
                focusPolicy: Qt.StrongFocus
                Accessible.name: qsTr("重新读取当前会话的技能目录")
                onPressed: {
                    pressGeneration = state.generation
                    pressController = root.controller
                }
                onCanceled: {
                    pressGeneration = -1
                    pressController = null
                }
                onClicked: {
                    // A held key/pointer cannot dispatch into a replacement scope,
                    // even if that scope returns to the same host and session id.
                    const target = pressController
                    const allowed = enabled && root.visible && !root.memoryPage
                        && pressGeneration === state.generation && target === root.controller
                    pressGeneration = -1
                    pressController = null
                    if (allowed) target.refresh()
                }
            }
        }

        ScrollView {
            id: viewport
            objectName: "managementViewport"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal: GX.ScrollBar { policy: ScrollBar.AlwaysOff }
            ScrollBar.vertical: GX.ScrollBar {}

            ListView {
                id: catalogue
                objectName: "managementSkills"
                clip: true
                spacing: Metrics.spaceM
                model: root.catalogReady ? root.controller.skills : null
                currentIndex: -1
                keyNavigationEnabled: true
                activeFocusOnTab: true
                Accessible.role: root.memoryPage ? Accessible.Pane : Accessible.List
                Accessible.name: root.memoryPage ? qsTr("记忆管理面板") : qsTr("当前会话可用的技能（只读）")
                Keys.onPressed: event => {
                    event.accepted = false
                    if (event.modifiers !== Qt.NoModifier || count === 0) return
                    if (event.key === Qt.Key_Home) currentIndex = 0
                    else if (event.key === Qt.Key_End) currentIndex = count - 1
                    else return
                    positionViewAtIndex(currentIndex, ListView.Contain)
                    event.accepted = true
                }

                header: ColumnLayout {
                    width: catalogue.width
                    spacing: Metrics.spaceL

                    GX.Label {
                        objectName: "managementDescription"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        wrapMode: Text.Wrap
                        text: root.memoryPage
                            ? qsTr("当前主机不支持记忆管理。")
                            : qsTr("可以查看当前会话的技能，但不能在这里启用或停用。")
                        textFormat: Text.PlainText
                    }

                    GX.Frame {
                        Layout.fillWidth: true
                        padding: Metrics.spaceL
                        contentItem: ColumnLayout {
                            spacing: Metrics.spaceS
                            GX.Label {
                                objectName: "managementHostScope"
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: root.selectedTransport
                                    ? qsTr("宿主：%1").arg(String(root.selectedTransport.origin))
                                    : qsTr("未选择宿主")
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                            }
                            GX.Label {
                                objectName: "managementSessionScope"
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: root.selectedSession
                                    ? qsTr("会话：%1\n会话标识：%2").arg(root.selectedSession.title).arg(root.selectedSession.sessionId)
                                    : qsTr("未选择会话")
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                            }
                            GX.Label {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                visible: !!root.selectedSession
                                text: root.selectedSession && root.selectedSession.cwd
                                    ? qsTr("工作目录：%1").arg(root.selectedSession.cwd)
                                    : qsTr("宿主尚未返回工作目录")
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                            }
                            GX.Label {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                visible: !!root.selectedSession && !!root.selectedSession.agentPreset
                                text: root.selectedSession ? qsTr("预设：%1").arg(root.selectedSession.agentPreset) : ""
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                            }
                        }
                    }

                    GX.Label {
                        objectName: "managementState"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        visible: text.length > 0
                        text: root.stateText
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAnywhere
                        Accessible.role: root.online && root.sessionReady && root.readError.length && !root.busy
                            ? Accessible.AlertMessage : Accessible.StatusBar
                        Accessible.name: text
                    }
                    GX.Label {
                        objectName: "managementReadOnly"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        visible: root.catalogReady
                        text: qsTr("可用技能：%1 项").arg(catalogue.count)
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                    Item { implicitHeight: Metrics.spaceXS }
                }

                delegate: GX.ItemDelegate {
                    id: skillRow
                    required property int index
                    required property var modelData
                    readonly property string invocationText: modelData.modelInvocable
                        ? qsTr("模型可调用") : qsTr("仅用户可调用")
                    objectName: "managementSkill_" + modelData.id
                    width: catalogue.width
                    text: "/" + modelData.name
                    focusPolicy: Qt.StrongFocus
                    focus: ListView.isCurrentItem
                    highlighted: ListView.isCurrentItem && catalogue.activeFocus
                    Accessible.role: Accessible.ListItem
                    Accessible.name: text + "\n" + modelData.description + "\n" + invocationText
                    Accessible.description: (modelData.whenToUse || "")
                        + (modelData.path ? "\n" + qsTr("来源：%1").arg(modelData.path) : "")
                    Accessible.readOnly: true
                    Accessible.selectable: true
                    Accessible.selected: ListView.isCurrentItem
                    onClicked: {
                        catalogue.currentIndex = index
                        catalogue.forceActiveFocus(Qt.MouseFocusReason)
                    }
                    contentItem: ColumnLayout {
                        spacing: Metrics.spaceS
                        GX.Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            text: skillRow.text
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                            font.weight: Font.DemiBold
                        }
                        GX.Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            text: skillRow.modelData.description
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                        }
                        GX.Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            visible: !!skillRow.modelData.whenToUse
                            text: skillRow.modelData.whenToUse || ""
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                        }
                        GX.Label {
                            objectName: "managementInvocation_" + skillRow.modelData.id
                            Layout.fillWidth: true
                            text: skillRow.invocationText
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        GX.Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            visible: !!skillRow.modelData.path
                            text: skillRow.modelData.path ? qsTr("来源：%1").arg(skillRow.modelData.path) : ""
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                            font.pixelSize: Metrics.smallSize
                        }
                    }
                }
            }
        }
    }
}
