pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Templates as T
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import Gxde.Native 1.0 as Native
import "ShellMetrics.js" as Metrics

GX.GXSettingsDialog {
    id: settingsDialog
    objectName: "settingsDialog"
    required property var shell
    required property var portalGate
    property Component composerSettings: null
    property Item selectedPage: null

    transientParent: shell
    font: Native.SettingsFont.value
    closeOnEscape: activeFocusItem !== null
    title: qsTr("工作台设置")
    translationContext: "WorkbenchSettings"
    enableBlurWindow: false
    // Cocoa supplies the sheet's shadow and clips its corners. Transparent
    // margins inside the sheet expose the native background instead.
    Binding {
        when: Qt.platform.os === "osx"
        settingsDialog.shadowRadius: 0
        settingsDialog.windowRadius: 0
    }
    frameWidth: Math.max(1, Math.min(840, shell.width - 2 * shadowRadius))
    frameHeight: Math.max(1, Math.min(640, shell.height - 2 * shadowRadius))

    WorkbenchNotice { id: notice }
    function notify(text) { notice.showMessage(text) }

    property string selectedGroup: "engine"
    property Item opener: null
    property bool fromChatConnection: false
    readonly property int textPixelSize: font.pixelSize > 0 ? font.pixelSize
            : Math.round(font.pointSize * Screen.logicalPixelDensity * 25.4 / 72)
    property var sectionItems: ({})
    property ListView navigationItem: null
    property Flickable settingsViewport: null
    property bool restoringSection: false
    property bool scrollSelectsSection: false
    property var sectionHeadings: ({})

    // An unnamed option group gives GXSettingsDialog one navigation row and one native title per page.
    function pageGroup(key, name) {
        return { key, name, groups: [{ key: "page", options: [{ key: "content", type: key, groupName: name }] }] }
    }
    settings: ({ groups: [
        pageGroup("engine", qsTr("引擎连接")),
        pageGroup("desktop", qsTr("桌面集成")),
        pageGroup("remote", qsTr("远程设备")),
        pageGroup("extensions", qsTr("社区扩展")),
        pageGroup("model", qsTr("模型请求")),
        pageGroup("data", qsTr("数据目录")),
        pageGroup("proxy", qsTr("连接代理")),
        pageGroup("mcpStdio", qsTr("MCP stdio"))
    ] })
    delegates: ({ engine: engineDelegate, desktop: desktopDelegate, remote: remoteDelegate, extensions: extensionsDelegate,
                  model: modelDelegate, data: dataDelegate, proxy: proxyDelegate, mcpStdio: mcpStdioDelegate })

    function openSection(key, opener, chatConnection = false) {
        if (!visible) {
            settingsDialog.opener = opener || shell.activeFocusItem
            fromChatConnection = chatConnection
        }
        selectedGroup = key
        if (visible) {
            raise()
            requestActivate()
            restoreSection()
        } else {
            open()
        }
    }

    function registerSection(key, item) {
        sectionItems[key] = item
        Qt.callLater(updateNavigationTarget)
    }

    function updateNavigationTarget() {
        if (!navigationItem) return
        navigationItem.KeyNavigation.tab = Qt.binding(() => {
            const section = sectionItems[selectedGroup]
            return section ? section.firstFocusable() : null
        })
        const section = sectionItems[selectedGroup]
        navigationItem.Accessible.description = section ? section.Accessible.name : ""
    }

    function restoreSection() {
        if (!visible) return
        scrollSelectsSection = false
        restoringSection = true
        scrollToGroup(selectedGroup, false)
        alignSelectedHeading()
        Qt.callLater(alignSelectedHeading)
        restoringSection = false
        updateNavigationTarget()
        if (navigationItem) navigationItem.forceActiveFocus(Qt.PopupFocusReason)
    }

    function alignSelectedHeading() {
        if (!visible || scrollSelectsSection || !settingsViewport || focusedSection()) return
        const heading = sectionHeadings[selectedGroup]
        if (!heading) return
        const top = heading.mapToItem(settingsViewport.contentItem, 0, 0).y - Metrics.spaceS
        settingsViewport.contentY = Math.max(0, Math.min(top, settingsViewport.contentHeight - settingsViewport.height))
    }

    function moveSection(delta) {
        if (!navigationItem) return
        const keys = navigationItem.model.filter(entry => entry.level > 0).map(entry => entry.key)
        if (!keys.length) return
        scrollSelectsSection = false
        selectedGroup = keys[(keys.indexOf(selectedGroup) + delta + keys.length) % keys.length]
        restoreSection()
    }

    function revealNavigationEntry() {
        const view = navigationItem
        if (!view || !view.currentItem) return
        view.forceLayout()
        const row = view.currentItem
        if (row.y < view.contentY || row.height > view.height)
            view.contentY = row.y
        else if (row.y + row.height > view.contentY + view.height)
            view.contentY = row.y + row.height - view.height
    }

    function adaptNavigationEntries() {
        if (!navigationItem) return
        for (const entry of navigationItem.contentItem.children) {
            const data = entry["modelData"]
            if (!data || data.level < 1) continue
            entry.objectName = "settingsNavigation_" + data.key
            for (const caption of entry.children) {
                if (!(caption instanceof Text)) continue
                caption.objectName = "settingsNavigationLabel_" + data.key
                caption.font.pixelSize = Qt.binding(() => Math.max(16, settingsDialog.textPixelSize))
                caption.width = Qt.binding(() => Math.max(0, entry.width - caption.x - Metrics.spaceM))
                caption.wrapMode = Text.Wrap
                caption.elide = Text.ElideNone
                caption.textFormat = Text.PlainText
                caption.Accessible.ignored = true
                caption.color = Qt.binding(() => entry["selected"]
                    ? (settingsDialog.dark ? GX.GxdePalette.highlight : Qt.darker(GX.GxdePalette.accent, 1.8))
                    : GX.GxdePalette.text)
                entry.height = Qt.binding(() => Math.max(30, caption.implicitHeight + Metrics.spaceXS))
            }
            if (entry.Accessible.role !== Accessible.ListItem) {
                entry.Accessible.role = Accessible.ListItem
                entry.Accessible.focusable = true
                entry.Accessible.selected = Qt.binding(() => entry["selected"])
                entry.Accessible.pressAction.connect(() => {
                    navigationItem.forceActiveFocus(Qt.OtherFocusReason)
                    navigationItem.groupClicked(entry["modelData"].key)
                })
            }
            entry.Accessible.name = data.text
        }
        Qt.callLater(revealNavigationEntry)
    }

    Connections {
        target: settingsDialog.navigationItem ? settingsDialog.navigationItem.contentItem : null
        function onChildrenChanged() { Qt.callLater(settingsDialog.adaptNavigationEntries) }
    }
    Connections {
        target: settingsDialog.navigationItem
        function onCurrentIndexChanged() { Qt.callLater(settingsDialog.revealNavigationEntry) }
        function onGroupClicked(key) {
            if (!settingsDialog.sectionItems[key]) return
            settingsDialog.scrollSelectsSection = false
            settingsDialog.selectedGroup = key
        }
    }
    Connections {
        target: settingsDialog.navigationItem ? settingsDialog.navigationItem.currentItem : null
        function onHeightChanged() { Qt.callLater(settingsDialog.revealNavigationEntry) }
        function onYChanged() { Qt.callLater(settingsDialog.revealNavigationEntry) }
    }
    Connections {
        target: settingsDialog.settingsViewport
        function onMovementStarted() { settingsDialog.scrollSelectsSection = true }
        function onContentHeightChanged() {
            // A font change can finish laying out rows after keyboard navigation has scrolled.
            if (settingsDialog.navigationItem && settingsDialog.navigationItem.activeFocus)
                Qt.callLater(settingsDialog.alignSelectedHeading)
        }
    }
    Connections {
        target: settingsDialog.settingsViewport ? settingsDialog.settingsViewport.ScrollBar.vertical : null
        function onPressedChanged() { if (target.pressed) settingsDialog.scrollSelectsSection = true }
    }
    // Observe wheel input without consuming it: GXSettingsDialog owns the scrolling.
    WheelHandler {
        parent: settingsDialog.settingsViewport
        target: null
        blocking: false
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: event => {
            if (event.angleDelta.y || event.pixelDelta.y) settingsDialog.scrollSelectsSection = true
            event.accepted = false
        }
    }

    // GXSettingsDialog owns the navigation and scroller. Identify only their
    // direct native types, never translated captions or positional child indices.
    function adaptNativeLayout() {
        for (const item of frameData) {
            if (item instanceof ListView) navigationItem = item
            else if (item instanceof Flickable) settingsViewport = item
        }
        if (navigationItem) {
            navigationItem.objectName = "settingsNavigation"
            navigationItem["currentKey"] = Qt.binding(() => selectedGroup)
            navigationItem.Accessible.role = Accessible.List
            navigationItem.Accessible.name = qsTr("设置分区")
            updateNavigationTarget()
            adaptNavigationEntries()
        }
        if (!settingsViewport) return
        settingsViewport.objectName = "settingsViewport"
        for (const column of settingsViewport.contentItem.children) {
            if (!(column instanceof Column)) continue
            for (const row of column.children) {
                if (row["isTitle"]) {
                    for (const line of row.children) {
                        if (line instanceof Row) {
                            for (const caption of line.children)
                                if (caption instanceof Text) adaptHeading(row, caption, line)
                        }
                    }
                }
                if (!(row instanceof GX.Button)) continue
                const button = row
                // Upstream always provides a reset button, but these independent
                // connection, authorization and host actions have no global reset.
                button.objectName = "settingsResetUnavailable"
                button.enabled = false
                button.highlighted = false
                button.text = qsTr("请在各分区修改设置")
                button.Accessible.description = qsTr("连接与登录请选“引擎连接”，手机配对请选“远程设备”，代理请选“连接代理”；模型和数据请分别选“模型请求”和“数据目录”。")
                button.width = Qt.binding(() => Math.min(310, column.width))
            }
        }
    }

    Component {
        id: headingMeasure
        Text {
            required property Text caption
            visible: false
            Accessible.ignored: true
            textFormat: Text.PlainText
            renderType: caption.renderType
            font: caption.font
            text: caption.text
        }
    }

    function adaptHeading(row, caption, line) {
        const key = row["entry"].key
        if (sectionHeadings[key] === caption) return
        caption.font.pixelSize = Qt.binding(() => Math.max(Metrics.bodySize, settingsDialog.textPixelSize))
        const measure = headingMeasure.createObject(caption, {caption: caption})
        caption.objectName = "settingsHeading_" + key
        sectionHeadings[key] = caption
        // The shaped unwrapped Text includes glyph overhang; font advances alone can wrap the last glyph.
        caption.width = Qt.binding(() => Math.min(Math.ceil(measure.implicitWidth), Math.max(0, row.width - 16)))
        caption.wrapMode = Text.Wrap
        caption.textFormat = Text.PlainText
        caption.Accessible.role = Accessible.Heading
        caption.Accessible.name = Qt.binding(() => caption.text)
        line.height = Qt.binding(() => Math.max(20, caption.implicitHeight))
        row.height = Qt.binding(() => line.height + Metrics.spaceM)
    }

    function focusedSection() {
        let section = activeFocusItem
        while (section && !(section instanceof SettingsSection)) section = section.parent
        return section
    }

    function revealFocusedItem(feedback, contextStart) {
        if (!visible || !settingsViewport || !activeFocusItem) return
        const section = focusedSection()
        if (!section || activeFocusItem === section || !activeFocusItem.enabled) return
        const key = section.groupKey
        scrollSelectsSection = false
        restoringSection = true
        if (selectedGroup !== key) {
            selectedGroup = key
            scrollToGroup(key, false)
        }
        const rect = activeFocusItem.mapToItem(settingsViewport.contentItem,
                                               Qt.rect(0, 0, activeFocusItem.width, activeFocusItem.height))
        let top = rect.y
        let bottom = rect.y + rect.height
        if (feedback) {
            const message = feedback.mapToItem(settingsViewport.contentItem, Qt.rect(0, 0, feedback.width, feedback.height))
            const first = Math.min(top, message.y)
            const last = Math.max(bottom, message.y + message.height)
            // Keep the keyboard target visible if a very short viewport cannot fit both.
            if (last - first <= settingsViewport.height - 2 * Metrics.spaceM) {
                top = first
                bottom = last
            }
            // Include the refreshed selection above the message when the whole range fits.
            if (contextStart && contextStart.visible) {
                const start = contextStart.mapToItem(settingsViewport.contentItem, 0, 0).y
                if (bottom - start <= settingsViewport.height - 2 * Metrics.spaceM)
                    top = Math.min(top, start)
            }
        }
        let position = settingsViewport.contentY
        if (top < position + Metrics.spaceM)
            position = top - Metrics.spaceM
        else if (bottom > position + settingsViewport.height - Metrics.spaceM)
            position = bottom - settingsViewport.height + Metrics.spaceM
        settingsViewport.contentY = Math.max(0, Math.min(position,
                                            settingsViewport.contentHeight - settingsViewport.height))
        restoringSection = false
    }

    onCurrentGroupChanged: {
        if (!visible || restoringSection || !scrollSelectsSection) return
        if (sectionItems[currentGroup]) {
            const section = focusedSection()
            if (section && section.groupKey !== currentGroup && navigationItem)
                navigationItem.forceActiveFocus(Qt.OtherFocusReason)
            selectedGroup = currentGroup
        }
    }
    onSelectedGroupChanged: Qt.callLater(updateNavigationTarget)
    onActiveFocusItemChanged: {
        if (navigationItem && navigationItem.activeFocus) Qt.callLater(alignSelectedHeading)
        else Qt.callLater(revealFocusedItem)
    }
    Component.onCompleted: Qt.callLater(adaptNativeLayout)
    onOpened: {
        shell.appKeepalivePreferences.refresh()
        Qt.callLater(restoreSection)
    }
    onClosed: {
        notice.close()
        if (shell.visible) shell.requestActivate()
        shell.restoreFocus(opener, fromChatConnection)
        opener = null
    }

    Shortcut {
        sequence: "Down"
        context: Qt.WindowShortcut
        enabled: settingsDialog.visible && settingsDialog.navigationItem && settingsDialog.navigationItem.activeFocus
        onActivated: settingsDialog.moveSection(1)
    }
    Shortcut {
        sequence: "Up"
        context: Qt.WindowShortcut
        enabled: settingsDialog.visible && settingsDialog.navigationItem && settingsDialog.navigationItem.activeFocus
        onActivated: settingsDialog.moveSection(-1)
    }

    Shortcut {
        sequences: ["Ctrl+Tab", "Ctrl+PgDown"]
        context: Qt.WindowShortcut
        enabled: settingsDialog.activeFocusItem !== null
        onActivated: settingsDialog.moveSection(1)
    }
    Shortcut {
        sequences: ["Ctrl+Shift+Tab", "Ctrl+PgUp"]
        context: Qt.WindowShortcut
        enabled: settingsDialog.activeFocusItem !== null
        onActivated: settingsDialog.moveSection(-1)
    }

    component SettingsSection: FocusScope {
        id: section
        readonly property string groupKey: option.type
        objectName: "settingsSection_" + groupKey
        required property var option
        required property var dialog
        default property alias sectionContent: body.data
        readonly property bool editing: dialog.visible && dialog.selectedGroup === groupKey
        // Upstream's option holder sizes itself from childrenRect: using its
        // width here would form a binding loop. Its parent is the full-width row.
        width: Math.max(0, parent.parent.width - parent.x - (dialog.frameWidth >= 720 ? 30 : Metrics.spaceM))
        implicitHeight: body.implicitHeight
        height: implicitHeight
        Accessible.role: Accessible.Grouping
        Accessible.name: option.groupName
        KeyNavigation.backtab: dialog.navigationItem
        Component.onCompleted: {
            dialog.registerSection(groupKey, section)
            Qt.callLater(dialog.adaptNativeLayout)
            Qt.callLater(labelControls, body)
        }

        function labelControls(parentItem) {
            for (const item of parentItem.children) {
                if (item instanceof T.AbstractButton && !item.Accessible.name.length)
                    item.Accessible.name = Qt.binding(() => item.text)
                labelControls(item)
            }
        }

        function firstFocusable() {
            let item = nextItemInFocusChain(true)
            while (item && item !== section) {
                let ancestor = item.parent
                while (ancestor && ancestor !== section) ancestor = ancestor.parent
                if (!ancestor) break
                if (item.activeFocusOnTab && item.visible && item.enabled) return item
                item = item.nextItemInFocusChain(true)
            }
            return section
        }
        // The SDK creates each delegate under a plain Item, not a font-bearing control.
        T.Control {
            anchors.fill: parent
            font: section.dialog.font
            focusPolicy: Qt.NoFocus
            contentItem: ColumnLayout {
                id: body
                enabled: section.editing
                spacing: Metrics.spaceL
            }
        }
    }

    Component {
        id: engineDelegate
        SettingsSection {
            id: engineSection
            readonly property var hosts: dialog.shell.appChatHosts
            readonly property var transport: hosts.currentTransport
            readonly property var owned: dialog.shell.appOwnedEngine
            readonly property bool choosingTools: editing && owned.canStart
            onChoosingToolsChanged: if (choosingTools) Qt.callLater(owned.refreshCapabilities)
            onTransportChanged: launchUrl.clear()
            onEditingChanged: if (!editing) launchUrl.clear()
            Connections {
                target: engineSection.dialog
                function onClosed() { launchUrl.clear() }
            }
            GX.Label {
                text: qsTr("启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。")
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            GX.ComboBox {
                id: settingsHostSelector
                visible: count > 1
                model: engineSection.hosts.labels
                currentIndex: engineSection.hosts.currentIndex
                Accessible.name: qsTr("聊天宿主")
                onActivated: index => engineSection.hosts.select(index)
            }
            GX.TextField {
                id: launchUrl
                objectName: "launchUrl"
                Layout.fillWidth: true
                enabled: engineSection.editing
                placeholderText: "http://127.0.0.1:3080/?token=…"
                echoMode: TextInput.Password
                inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                readonly property string launchLinkPurpose: qsTr("DSH 启动链接")
                Accessible.name: launchLinkPurpose
                selectByMouse: true
                background: SettingsFieldBackground { editor: launchUrl }
                onAccepted: if (loginButton.enabled) loginButton.clicked()
            }
            Flow {
                Layout.fillWidth: true
                spacing: Metrics.spaceM
                SettingsActionButton {
                    id: loginButton
                    objectName: "loginButton"
                    highlighted: true
                    text: qsTr("连接")
                    Accessible.name: text
                    enabled: engineSection.editing && launchUrl.text.trim().length > 0 && !engineSection.transport.authenticating
                    onClicked: {
                        engineSection.transport.login(launchUrl.text.trim())
                        launchUrl.clear()
                    }
                }
                SettingsActionButton {
                    objectName: "disconnectEngine"
                    text: qsTr("断开")
                    enabled: engineSection.transport.authenticated || engineSection.transport.authenticating
                    onClicked: engineSection.transport.logout()
                }
                SettingsActionButton {
                    objectName: "addChatHost"
                    text: qsTr("添加聊天宿主")
                    Accessible.description: qsTr("保留现有聊天连接；传送门和待办仍使用桌面宿主。")
                    onClicked: { engineSection.hosts.add(); launchUrl.forceActiveFocus(Qt.OtherFocusReason) }
                }
                GX.BusyIndicator {
                    running: engineSection.transport.authenticating
                    visible: running
                    implicitHeight: 24
                    implicitWidth: 24
                    Accessible.name: qsTr("正在连接 DSH")
                }
            }
            GX.Label {
                text: engineSection.transport.statusText
                wrapMode: Text.WrapAnywhere
                textFormat: Text.PlainText
                Layout.fillWidth: true
                Accessible.role: Accessible.StatusBar
            }
            GX.Label {
                text: engineSection.transport.origin.toString()
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.WrapAnywhere
            }
            GX.Label {
                Layout.topMargin: Metrics.spaceM
                Layout.fillWidth: true
                text: qsTr("桌面管理的本机引擎")
                wrapMode: Text.Wrap
            }
            GX.Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: engineSection.owned.statusText
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: Metrics.spaceXS
                GX.CheckBox {
                    objectName: "browserUseEnabled"
                    Layout.fillWidth: true
                    text: qsTr("本次启用隔离浏览器工具")
                    checked: engineSection.owned.browserUseEnabled
                    enabled: engineSection.choosingTools && engineSection.owned.browserUseSupported
                    onCheckedChanged: if (enabled) engineSection.owned.browserUseEnabled = checked
                    Accessible.name: text
                    Accessible.description: browserUseHint.text
                }
                GX.Label {
                    id: browserUseHint
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                    text: engineSection.owned.browserUseSupported
                        ? qsTr("启动引擎前可开启隔离浏览器。开启后，浏览器操作不会逐次询问。")
                        : qsTr("未安装可用的隔离浏览器，不会改用你的浏览器。")
                }
                GX.CheckBox {
                    objectName: "computerUseEnabled"
                    Layout.topMargin: Metrics.spaceS
                    Layout.fillWidth: true
                    text: qsTr("本次启用电脑控制工具")
                    checked: engineSection.owned.computerUseEnabled
                    enabled: engineSection.choosingTools && engineSection.owned.computerUseSupported
                        && !engineSection.owned.checkingComputerUse
                    onCheckedChanged: if (enabled) engineSection.owned.computerUseEnabled = checked
                    Accessible.name: text
                    Accessible.description: computerUseHint.text
                }
                GX.Label {
                    id: computerUseHint
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                    text: engineSection.owned.checkingComputerUse ? qsTr("正在检查本机电脑控制组件…")
                        : engineSection.owned.computerUseSupported ? qsTr("开启工具不代表授权。控制电脑前，仍需在本机确认。")
                        : engineSection.owned.canStart ? qsTr("未安装可用的本机电脑控制组件。") : qsTr("本次未启用电脑控制。")
                }
            }
            Flow {
                Layout.fillWidth: true
                spacing: Metrics.spaceM
                SettingsActionButton {
                    objectName: "ownedEngineStart"
                    text: qsTr("启动本机引擎")
                    enabled: engineSection.owned.canStart
                    onClicked: engineSection.owned.start()
                }
                SettingsActionButton {
                    objectName: "ownedEngineRestart"
                    text: qsTr("重启本机引擎")
                    enabled: engineSection.owned.canRestart
                    onClicked: engineSection.owned.restart()
                }
                SettingsActionButton {
                    objectName: "ownedEngineStop"
                    text: qsTr("停止本机引擎")
                    enabled: engineSection.owned.canStop
                    onClicked: {
                        const shell = engineSection.dialog.shell
                        if (shell.appKeepalivePreferences.enabled && !shell.appKeepalivePreferences.setEnabled(false))
                            engineSection.dialog.notify(shell.appKeepalivePreferences.error)
                        else shell.appOwnedEngine.stop()
                    }
                }
            }
            GX.Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: qsTr("粘贴链接即可连接。重启本机引擎会中断当前任务。")
            }
        }
    }

    Component {
        id: desktopDelegate
        SettingsSection {
            id: desktopSection
            SettingsActionButton {
                objectName: "legacyHistoryButton"
                text: qsTranslate("LegacyHistoryDialog", "旧版聊天归档")
                onClicked: desktopSection.dialog.shell.openDesktopRoute("history", this)
            }
            SettingsActionButton {
                id: localSafetyButton
                objectName: "localSafetySettingsButton"
                visible: Qt.platform.os === "linux"
                text: qsTr("打开本机安全中心"); Accessible.name: text
                Accessible.description: qsTr("查看或停止本机电脑控制，无需连接 DSH。")
                onClicked: {
                    forceActiveFocus(Qt.OtherFocusReason)
                    desktopSection.dialog.shell.openLocalSafetyCenter(desktopSection.dialog)
                }
            }
            GX.Label {
                objectName: "approvalNoticeStatus"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: desktopSection.dialog.shell.appApprovalNotices.statusText
                Accessible.name: text
            }
            GX.CheckBox {
                id: hideFullscreen
                objectName: "portalHideOnFullscreen"
                Layout.fillWidth: true
                text: qsTr("全屏时隐藏传送门")
                Accessible.name: text
                Accessible.description: qsTr("退出全屏后，仅在面板已固定或暂存区有内容时恢复。")
                checked: desktopSection.dialog.shell.appPanelPreferences.hideOnFullscreen
                onToggled: desktopSection.dialog.shell.appPanelPreferences.hideOnFullscreen = checked
            }
            PortalAutoPopupSwitch {
                objectName: "chatPortalAutoPopup"
                Layout.fillWidth: true
                horizontalPadding: hideFullscreen.horizontalPadding
                spacing: hideFullscreen.spacing
                gate: desktopSection.dialog.portalGate
                onSaveFailed: desktopSection.dialog.notify(qsTr("自动弹出偏好未能保存。"))
            }
            GX.CheckBox {
                objectName: "desktopKeepalive"
                Layout.fillWidth: true
                visible: Qt.platform.os === "linux"
                text: qsTr("登录后保活桌面与本机引擎")
                Accessible.name: text
                Accessible.description: keepaliveHint.text
                enabled: desktopSection.dialog.shell.appKeepalivePreferences.available
                    && (desktopSection.dialog.shell.appKeepalivePreferences.enabled || desktopSection.dialog.shell.appOwnedEngine.canRestart)
                checked: enabled && desktopSection.dialog.shell.appKeepalivePreferences.enabled
                nextCheckState: function() {
                    const prefs = desktopSection.dialog.shell.appKeepalivePreferences
                    if (!prefs.setEnabled(!checked)) desktopSection.dialog.notify(prefs.error)
                    return prefs.enabled ? Qt.Checked : Qt.Unchecked
                }
            }
            GX.Label {
                id: keepaliveHint
                objectName: "desktopKeepaliveHint"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                visible: Qt.platform.os === "linux"
                text: !desktopSection.dialog.shell.appKeepalivePreferences.available
                    ? desktopSection.dialog.shell.appKeepalivePreferences.unavailableReason
                    : desktopSection.dialog.shell.appKeepalivePreferences.enabled
                        ? qsTr("已请求登录保活。关闭窗口后本机引擎可继续运行；外接引擎不受管理。")
                        : desktopSection.dialog.shell.appOwnedEngine.canRestart
                            ? qsTr("启用后，普通用户登录时由 GXDE K9 启动桌面与本机引擎。退出应用或停止本机引擎会取消保活。")
                            : qsTr("请先启动本机引擎，再启用保活。外接引擎不受管理。")
            }
            SettingsActionButton {
                objectName: "chooseLegacyPreferences"
                text: qsTr("选择旧 config.ini")
                Accessible.name: text
                Accessible.description: qsTr("预览旧版桌面偏好；仅在逐项选择并确认后写入。")
                enabled: !desktopSection.dialog.shell.appPreferenceMigration.choosing
                onClicked: desktopSection.dialog.shell.appPreferenceMigration.choose(desktopSection.dialog)
            }
            GX.Label {
                text: desktopSection.dialog.shell.appPlatform.settingsStatus
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            GX.Label {
                id: trayStatus
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                property bool available: false
                text: available ? qsTr("系统托盘可用") : qsTr("无系统托盘，可用命令行唤醒工作台、传送门和待办窗")
                Timer {
                    running: desktopSection.editing && desktopSection.dialog.shell.visible
                    interval: 1000
                    repeat: true
                    triggeredOnStart: true
                    onTriggered: trayStatus.available = desktopSection.dialog.shell.appHost.trayAvailable()
                }
            }
        }
    }

    Component {
        id: remoteDelegate
        SettingsSection {
            id: remoteSection
            RemotePanel {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                remote: remoteSection.dialog.shell.appRemote
                editing: remoteSection.editing
            }
        }
    }
    Component {
        id: extensionsDelegate
        SettingsSection {
            id: extensionsSection
            SurfaceCard {
                objectName: "settingsExtensionCard"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                visible: settingsExtensionSlot.entries.length > 0
                ColumnLayout {
                    width: parent.width
                    spacing: Metrics.spaceS
                    GX.Label {
                        Layout.fillWidth: true
                        text: qsTr("扩展设置面板")
                        font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                    ExtensionSlot {
                        id: settingsExtensionSlot
                        objectName: "settingsExtensionSlot"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        host: extensionsSection.dialog.shell.appExtensions
                        slotName: "settings"
                        sessionId: extensionsSection.dialog.shell.appEngine.selectedSessionId
                    }
                }
            }
            KitSettings {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                host: extensionsSection.dialog.shell.appExtensions
            }
        }
    }
    Component {
        id: modelDelegate
        SettingsSection {
            id: modelSection
            ModelAccountSettingsPage {
                id: accountPage
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                controller: modelSection.dialog.shell.appChatHosts.accountSettings
                connected: modelSection.dialog.shell.appChatHosts.currentTransport.authenticated
                hostLabel: modelSection.dialog.shell.appChatHosts.labels[modelSection.dialog.shell.appChatHosts.currentIndex] || ""
                editing: modelSection.editing
                // A failed initial read can enable reload without enabling account selection.
                onOverviewEntryChanged: if (editing) Qt.callLater(modelSection.dialog.updateNavigationTarget)
                onFeedbackReady: message => Qt.callLater(modelSection.dialog.revealFocusedItem, message, accountPage.feedbackStart)
            }
            SearchSettingsPage {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                controller: modelSection.dialog.shell.appChatHosts.searchSettings
                hostLabel: modelSection.dialog.shell.appChatHosts.labels[modelSection.dialog.shell.appChatHosts.currentIndex] || ""
                editing: modelSection.editing
                onFeedbackReady: message => Qt.callLater(modelSection.dialog.revealFocusedItem, message)
            }
            Loader {
                Layout.fillWidth: true
                sourceComponent: modelSection.dialog.composerSettings
            }
            ModelRequestSettingsPage {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                controller: modelSection.dialog.shell.appModelRequestSettings
                catalogController: modelSection.dialog.shell.appCatalogMetadata
                editing: modelSection.editing
                onFeedbackReady: message => Qt.callLater(modelSection.dialog.revealFocusedItem, message)
            }
        }
    }
    Component {
        id: dataDelegate
        SettingsSection {
            id: dataSection
            DataDirectoryPage {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                store: dataSection.dialog.shell.appDesk
                ownerWindow: dataSection.dialog
                onFeedbackReady: message => Qt.callLater(dataSection.dialog.revealFocusedItem, message)
            }
        }
    }
    Component {
        id: proxyDelegate
        SettingsSection {
            id: proxySection
            ConnectionProxyPage {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                controller: proxySection.dialog.shell.appConnectionProxy
                editing: proxySection.editing
                onFeedbackReady: message => Qt.callLater(proxySection.dialog.revealFocusedItem, message)
            }
        }
    }
    Component {
        id: mcpStdioDelegate
        SettingsSection {
            id: mcpStdioSection
            McpStdioPage {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                controller: mcpStdioSection.dialog.shell.appMcpStdio
                editing: mcpStdioSection.editing
                onFeedbackReady: message => Qt.callLater(mcpStdioSection.dialog.revealFocusedItem, message)
            }
        }
    }
}
