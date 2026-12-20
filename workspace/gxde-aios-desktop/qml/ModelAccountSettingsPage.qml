pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics
import "AccountPresets.js" as AccountPresets

Item {
    id: page
    objectName: "modelAccountSettings"
    required property var controller
    required property bool editing
    required property bool connected
    required property string hostLabel
    signal feedbackReady(Item message)
    implicitHeight: contents.implicitHeight
    property bool initialized: false
    readonly property bool writing: controller.draftMode === "create" || controller.draftMode === "edit"
    readonly property bool choosing: editing && controller.available && !controller.busy && controller.draftMode === ""
    readonly property Item overviewEntry: accountBox.enabled ? accountBox : addButton.enabled ? addButton
        : reloadButton.visible && reloadButton.enabled ? reloadButton : null
    readonly property var selected: controller.selectedAccount
    readonly property Item feedback: writing ? draftFeedback : controller.draftMode === "delete" ? deleteFeedback
        : controller.draftMode === "revoke" ? revokeFeedback : overviewFeedback
    readonly property Item feedbackStart: reloadButton.activeFocus && accountBox.enabled ? accountBox : null
    property int draftTypeIndex: 0
    property int draftRegionIndex: 0
    property bool syncingDraft: false
    readonly property var accountPreset: draftTypeIndex > 0 ? AccountPresets.plans[draftTypeIndex - 1] : null
    readonly property bool savedEndpoint: controller.draftMode === "edit" && endpointField.text === controller.draftAccount.baseURL
    readonly property bool showingCatalog: savedEndpoint && controller.catalogReady
    readonly property var presetModels: {
        if (!accountPreset) return []
        const models = accountPreset.models
        const savedModel = savedEndpoint ? controller.draftAccount.model : ""
        return savedModel && models.indexOf(savedModel) < 0 ? models.concat([savedModel]) : models
    }
    readonly property var catalogRows: {
        if (!showingCatalog) return []
        const rows = []
        const choices = controller.catalogChoices
        for (let i = 0; i < choices.length; ++i) rows.push({ id: choices[i] })
        return rows
    }

    function focusOverview() {
        if (!overviewEntry) return
        overviewEntry.forceActiveFocus(Qt.TabFocusReason)
        feedbackReady(feedback)
    }
    function syncDraft() {
        const draft = controller.draftAccount
        const preset = AccountPresets.matchEndpoint(draft.baseURL || "")
        syncingDraft = true
        draftTypeIndex = preset.typeIndex
        draftRegionIndex = preset.regionIndex
        nameField.text = draft.name || ""
        endpointField.text = draft.baseURL || ""
        modelField.text = draft.model || ""
        secretField.clear()
        changeDefaultBox.checked = false
        controller.clearCatalog()
        syncingDraft = false
    }
    function choosePreset(typeIndex, regionIndex) {
        if (typeIndex === draftTypeIndex && regionIndex === draftRegionIndex) return
        syncingDraft = true
        draftTypeIndex = typeIndex
        draftRegionIndex = regionIndex
        endpointField.text = accountPreset ? accountPreset.regions[regionIndex].url : ""
        modelField.text = accountPreset ? accountPreset.models[0] : ""
        secretField.clear()
        changeDefaultBox.checked = false
        controller.clearCatalog()
        syncingDraft = false
    }
    function focusDraft() {
        if (!editing || controller.busy || controller.draftMode === "") return
        Qt.callLater(() => {
            if (!page.editing || page.controller.busy) return
            if (page.writing) nameField.forceActiveFocus(Qt.TabFocusReason)
            else if (page.controller.draftMode === "delete") cancelDelete.forceActiveFocus(Qt.TabFocusReason)
            else if (page.controller.draftMode === "revoke") cancelRevoke.forceActiveFocus(Qt.TabFocusReason)
        })
    }
    function cancelDraft() {
        controller.cancel()
        Qt.callLater(page.focusOverview)
    }
    function updateEditing() {
        if (!initialized) return
        secretField.clear()
        if (editing) controller.open()
        else controller.close()
    }
    function saveDraft() {
        if (!saveButton.enabled) return
        controller.save(nameField.text, endpointField.text, modelField.text, secretField.text,
                        changeDefaultBox.visible && changeDefaultBox.checked)
        // clear() also drops undo history. There is no credential property on the controller.
        secretField.clear()
    }
    onEditingChanged: updateEditing()
    Component.onCompleted: { initialized = true; updateEditing() }
    Component.onDestruction: { secretField.clear(); controller.close() }
    Connections {
        target: page.Window.window
        function onVisibleChanged() {
            if (!page.Window.window.visible) secretField.clear()
        }
    }
    Connections {
        target: page.controller
        function onDraftChanged() { page.syncDraft() }
        function onCatalogChanged() {
            Qt.callLater(() => {
                // The catalog and busy state notify separately. Read both after the bindings settle.
                if (!page.editing || page.controller.busy || !page.savedEndpoint) return
                if (page.showingCatalog) catalogBox.forceActiveFocus(Qt.TabFocusReason)
                draftFeedback.revealDiscovery()
            })
        }
        function onInputRejected(field) {
            if (!page.editing) return
            const target = field === "name" ? nameField : field === "baseURL" ? endpointField
                         : field === "model" ? (page.showingCatalog ? catalogBox : page.accountPreset ? presetModelBox : modelField)
                         : secretField
            target.forceActiveFocus(Qt.TabFocusReason)
            page.feedbackReady(page.feedback)
        }
        function onOperationFinished(success) {
            if (!page.editing) return
            Qt.callLater(() => {
                if (!page.editing) return
                if (success) page.focusOverview()
                else {
                    reloadButton.forceActiveFocus(Qt.TabFocusReason)
                    page.feedbackReady(page.feedback)
                }
            })
        }
    }

    // Pointer/keyboard gestures retain their press-time host snapshot and stable
    // ID. AT-SPI's atomic press action captures the same identity at activation.
    component AccountAction: SettingsActionButton {
        property string pressedId: ""
        property string pressedToken: ""
        signal chosen(string accountId, string token)
        onPressed: {
            pressedId = page.controller.selectedId
            pressedToken = page.controller.snapshotToken
        }
        onClicked: {
            chosen(pressedId, pressedToken)
            pressedId = ""
            pressedToken = ""
        }
        Accessible.onPressAction: {
            if (enabled) chosen(page.controller.selectedId, page.controller.snapshotToken)
        }
    }

    component AccountChoice: GX.ComboBox {
        Layout.minimumHeight: 24
        id: control
        property bool translateLabel: false
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        focusPolicy: Qt.StrongFocus
        displayText: translateLabel ? qsTranslate("ModelAccountSettingsPage", currentText) : currentText
        onModelChanged: if (popup) popup.close()
        onEnabledChanged: if (!enabled && popup) popup.close()
        onVisibleChanged: if (!visible && popup) popup.close()
        contentItem: GX.Label {
            text: control.displayText
            font: control.font
            color: control.labelColor
            textFormat: Text.PlainText
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }
        delegate: GX.ItemDelegate {
            id: option
            required property int index
            width: control.width
            text: control.translateLabel ? qsTranslate("ModelAccountSettingsPage", control.textAt(index)) : control.textAt(index)
            enabled: control.enabled
            highlighted: control.highlightedIndex === index
            Accessible.name: text
            Accessible.role: Accessible.ListItem
            Accessible.selectable: enabled
            Accessible.selected: control.currentIndex === index
            Accessible.onPressAction: {
                if (!enabled) return
                control.activated(index)
                control.popup.close()
            }
            contentItem: GX.Label {
                text: option.text
                color: option.selected && GX.GxdePalette.dark ? GX.GxdePalette.window : GX.GxdePalette.text
                Accessible.ignored: true
                textFormat: Text.PlainText
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }
        }
    }

    ColumnLayout {
        id: contents
        width: page.width
        spacing: Metrics.spaceM
        ModelSettingsLabel {
            minimumLineHeight: 26
            Layout.fillWidth: true
            text: qsTr("模型账号")
            font.bold: true
            font.pixelSize: Metrics.titleSize
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
        }
        ModelSettingsLabel {
            objectName: "modelAccountHost"
            Layout.fillWidth: true
            text: qsTr("当前账号宿主：%1").arg(page.hostLabel)
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
        }
        ModelSettingsLabel {
            objectName: "modelAccountDefault"
            Layout.fillWidth: true
            font.bold: true
            text: !page.controller.available && !page.controller.activeId
                ? qsTr("新会话默认账号：尚未确认")
                : page.controller.activeId
                    ? qsTr("新会话默认账号：%1").arg(page.controller.activeName)
                    : qsTr("新会话默认账号：未使用已管理账号（保留宿主现有默认配置）")
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            Accessible.name: text
        }
        LiveComboBox {
            Layout.minimumHeight: 24
            id: accountBox
            focusPolicy: Qt.StrongFocus
            objectName: "modelAccountSelector"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Accessible.name: qsTr("选择账号")
            Accessible.description: page.selected.id ? qsTr("所选账号：%1。%2").arg(page.selected.name).arg(page.selected.model) : qsTr("尚无可选账号")
            enabled: page.choosing && count > 0
            sourceModel: page.controller.accounts
            owner: page.controller
            identityRoles: ["id"]
            textRole: "label"
            selection: page.selected.id ? page.selected : null
            onChosen: (row, index) => page.controller.select(row.id)
            contentItem: GX.Label {
                text: accountBox.displayText
                color: accountBox.labelColor
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                elide: Text.ElideNone
                verticalAlignment: Text.AlignVCenter
            }
            delegate: GX.ItemDelegate {
                id: accountOption
                required property int index
                required property var modelData
                width: accountBox.width
                text: modelData.label
                enabled: accountBox.enabled
                onPressed: accountBox.beginChoice(index)
                Accessible.name: text
                Accessible.description: modelData.id
                Accessible.role: Accessible.ListItem
                Accessible.selectable: enabled
                Accessible.selected: index === accountBox.currentIndex
                Accessible.onPressAction: {
                    if (!enabled) return
                    accountBox.beginChoice(index)
                    accountBox.activated(index)
                    accountBox.popup.close()
                }
                highlighted: accountBox.highlightedIndex === index
                contentItem: GX.Label {
                    text: accountOption.text
                    color: accountOption.selected && GX.GxdePalette.dark ? GX.GxdePalette.window : GX.GxdePalette.text
                    Accessible.ignored: true
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    elide: Text.ElideNone
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
        ModelSettingsLabel {
            Layout.fillWidth: true
            visible: page.controller.available && page.controller.accounts.length === 0
            text: qsTr("尚无已管理账号。添加后可选择账号并设为新会话默认。")
            wrapMode: Text.Wrap
        }
        ModelSettingsLabel {
            Layout.fillWidth: true
            visible: !!page.selected.id && !page.writing && page.controller.draftMode !== "delete"
            text: page.selected.id ? qsTr("服务地址：%1\n模型标识：%2\n凭据：%3")
                .arg(page.selected.baseURL).arg(page.selected.model)
                .arg(page.selected.configured ? qsTr("已在宿主配置，不显示密钥") : qsTr("未配置，请编辑并提供密钥")) : ""
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            visible: page.controller.draftMode === ""
            AccountAction {
                id: addButton
                objectName: "modelAccountAdd"
                text: qsTr("添加账号")
                highlighted: true
                enabled: page.choosing && page.controller.accounts.length < 64
                onChosen: (accountId, token) => { page.controller.beginCreate(token); page.focusDraft() }
            }
            AccountAction {
                objectName: "modelAccountEdit"
                text: qsTr("编辑账号")
                enabled: page.choosing && !!page.selected.id
                onChosen: (accountId, token) => { page.controller.beginEdit(accountId, token); page.focusDraft() }
            }
            AccountAction {
                objectName: "modelAccountDelete"
                text: qsTr("删除账号")
                enabled: page.choosing && !!page.selected.id && page.selected.id !== page.controller.activeId
                Accessible.description: page.selected.id === page.controller.activeId ? qsTr("不能删除当前默认账号，请先切换默认账号。") : qsTr("删除前需要确认；不会改动其他账号或会话。")
                onChosen: (accountId, token) => { page.controller.beginDelete(accountId, token); page.focusDraft() }
            }
            AccountAction {
                objectName: "modelAccountSwitch"
                text: qsTr("设为默认")
                enabled: page.choosing && !!page.selected.id && !!page.selected.configured && page.selected.id !== page.controller.activeId
                Accessible.description: qsTr("只更改新会话的默认提供者和模型，已有会话保持不变。")
                onChosen: (accountId, token) => page.controller.switchDefault(accountId, token)
            }
            AccountAction {
                objectName: "modelAccountRevoke"
                text: qsTr("撤销凭据")
                enabled: page.choosing && !!page.selected.id
                Accessible.description: qsTr("撤销前需要确认；保留账号、路由、默认选择及已有会话，包括当前默认账号。")
                onChosen: (accountId, token) => { page.controller.beginRevoke(accountId, token); page.focusDraft() }
            }
            AccountAction {
                objectName: "modelAccountExport"
                text: qsTr("导出账号配置")
                enabled: page.choosing
                Accessible.description: qsTr("选择本机新文件，仅导出连接和路由配置，不包含密钥；不会覆盖已有文件。")
                onChosen: (accountId, token) => page.controller.exportConfiguration(page, token)
            }
            SettingsActionButton {
                id: reloadButton
                objectName: "modelAccountReload"
                text: qsTr("重新读取账号")
                enabled: page.editing && page.connected && !page.controller.busy
                onClicked: page.controller.reload()
            }
            GX.BusyIndicator {
                running: page.controller.busy
                visible: running
                implicitHeight: 24
                implicitWidth: 24
                Accessible.name: qsTr("正在处理账号操作")
            }
        }
        ModelSettingsLabel {
            id: overviewFeedback
            objectName: "modelAccountStatus"
            Layout.fillWidth: true
            visible: page.controller.draftMode === ""
            text: page.controller.statusText
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            Accessible.role: Accessible.StatusBar
            Accessible.name: text
            onHeightChanged: if (page.editing && visible) page.feedbackReady(overviewFeedback)
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: Metrics.spaceS
            visible: page.writing
            enabled: page.editing && !page.controller.busy
            ModelSettingsLabel {
                Layout.fillWidth: true
                text: page.controller.draftMode === "create" ? qsTr("添加 OpenAI 兼容账号") : qsTr("编辑账号：%1").arg(page.controller.draftAccount.name || "")
                font.bold: true
                wrapMode: Text.WrapAnywhere
                textFormat: Text.PlainText
            }
            ModelSettingsLabel { text: qsTr("账号名称"); Accessible.ignored: true }
            GX.TextField {
                id: nameField
                objectName: "modelAccountName"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                background: SettingsFieldBackground { editor: nameField }
                Accessible.name: qsTr("账号名称")
                Accessible.description: page.controller.statusText
                maximumLength: 128
                placeholderText: qsTr("用于区分账号的名称")
                selectByMouse: true
                KeyNavigation.tab: typeBox
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: Metrics.spaceM
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    spacing: Metrics.spaceS
                    ModelSettingsLabel { text: qsTr("账号类型"); Accessible.ignored: true }
                    AccountChoice {
                        id: typeBox
                        objectName: "modelAccountType"
                        Accessible.name: qsTr("账号类型")
                        Accessible.description: qsTr("更换账号类型或区域会清除密钥输入，并重置服务地址和模型。")
                        model: [{ id: "general", label: qsTr("通用 OpenAI 兼容账号") }].concat(AccountPresets.plans)
                        textRole: "label"
                        valueRole: "id"
                        currentIndex: page.draftTypeIndex
                        onActivated: index => {
                            if (index !== page.draftTypeIndex) page.choosePreset(index, 0)
                        }
                        KeyNavigation.tab: regionBox.visible ? regionBox : endpointField
                        KeyNavigation.backtab: nameField
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    spacing: Metrics.spaceS
                    visible: !!page.accountPreset
                    ModelSettingsLabel { text: qsTr("账号区域"); Accessible.ignored: true }
                    AccountChoice {
                        id: regionBox
                        objectName: "modelAccountRegion"
                        Accessible.name: qsTr("账号区域")
                        Accessible.description: qsTr("更换账号类型或区域会清除密钥输入，并重置服务地址和模型。")
                        model: page.accountPreset ? page.accountPreset.regions : []
                        textRole: "label"
                        valueRole: "id"
                        translateLabel: true
                        currentIndex: page.draftRegionIndex
                        onActivated: index => page.choosePreset(page.draftTypeIndex, index)
                        KeyNavigation.tab: endpointField
                        KeyNavigation.backtab: typeBox
                    }
                }
            }
            ModelSettingsLabel { text: qsTr("服务地址"); Accessible.ignored: true }
            GX.TextField {
                id: endpointField
                objectName: "modelAccountEndpoint"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                background: SettingsFieldBackground { editor: endpointField }
                Accessible.name: qsTr("服务地址")
                Accessible.description: page.accountPreset
                    ? qsTr("预设服务地址由账号类型和区域固定；更换类型或区域必须填写新密钥。")
                    : qsTr("HTTPS OpenAI 兼容 API 基础地址；仅回环地址可用 HTTP。更换地址必须填写新密钥。")
                maximumLength: 2048
                placeholderText: qsTr("https://服务地址/v1")
                selectByMouse: true
                readOnly: !!page.accountPreset
                inputMethodHints: Qt.ImhUrlCharactersOnly | Qt.ImhNoPredictiveText
                onTextChanged: {
                    if (page.syncingDraft) return
                    secretField.clear()
                    modelField.clear()
                    page.controller.clearCatalog()
                }
                KeyNavigation.tab: page.accountPreset ? presetModelBox : modelField
                KeyNavigation.backtab: page.accountPreset ? regionBox : typeBox
            }
            ModelSettingsLabel { text: qsTr("账号预设模型"); visible: presetModelBox.visible; Accessible.ignored: true }
            AccountChoice {
                id: presetModelBox
                objectName: "modelAccountPresetModel"
                visible: !!page.accountPreset
                Accessible.name: qsTr("账号预设模型")
                Accessible.description: qsTr("当前模型：%1。可选择预设模型，或发现已保存账号的模型。").arg(modelField.text)
                model: page.presetModels
                currentIndex: page.presetModels.indexOf(modelField.text)
                displayText: currentIndex >= 0 ? currentText : modelField.text
                onActivated: index => modelField.text = page.presetModels[index]
                KeyNavigation.tab: changeDefaultBox.visible ? changeDefaultBox : secretField
                KeyNavigation.backtab: endpointField
            }
            ModelSettingsLabel { text: qsTr("模型标识"); visible: modelField.visible; Accessible.ignored: true }
            GX.TextField {
                id: modelField
                objectName: "modelAccountModel"
                visible: !page.accountPreset
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                background: SettingsFieldBackground { editor: modelField }
                Accessible.name: qsTr("模型标识")
                Accessible.description: qsTr("填写服务端的准确模型标识。")
                maximumLength: 256
                placeholderText: qsTr("服务端模型 ID")
                selectByMouse: true
                inputMethodHints: Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase
                KeyNavigation.tab: changeDefaultBox.visible ? changeDefaultBox : secretField
                KeyNavigation.backtab: endpointField
            }
            GX.CheckBox {
                id: changeDefaultBox
                focusPolicy: Qt.StrongFocus
                objectName: "modelAccountChangeDefaultModel"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                visible: page.controller.draftMode === "edit" && !!page.controller.draftAccount.defaultModel
                text: qsTr("将所选模型设为新会话默认")
                Accessible.name: text
                Accessible.description: nativeDefaultHint.text
                contentItem: GX.Label {
                    leftPadding: changeDefaultBox.mirrored ? 0 : changeDefaultBox.indicator.width + changeDefaultBox.spacing
                    rightPadding: changeDefaultBox.mirrored ? changeDefaultBox.indicator.width + changeDefaultBox.spacing : 0
                    text: changeDefaultBox.text
                    font: changeDefaultBox.font
                    color: changeDefaultBox.enabled ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    verticalAlignment: Text.AlignVCenter
                    Accessible.ignored: true
                }
                KeyNavigation.tab: secretField
                KeyNavigation.backtab: page.accountPreset ? presetModelBox : modelField
            }
            ModelSettingsLabel {
                id: nativeDefaultHint
                objectName: "modelAccountNativeDefaultModel"
                Layout.fillWidth: true
                visible: changeDefaultBox.visible
                text: qsTr("当前默认模型：%1。未勾选时保留此模型；更改仅影响新会话。")
                    .arg(page.controller.draftAccount.defaultModel || "")
                textFormat: Text.PlainText
                wrapMode: Text.WrapAnywhere
                Accessible.name: text
            }
            ModelSettingsLabel { text: qsTr("API 密钥"); Accessible.ignored: true }
            GX.TextField {
                id: secretField
                objectName: "modelAccountSecret"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                background: SettingsFieldBackground { editor: secretField }
                Accessible.name: qsTr("API 密钥")
                Accessible.description: qsTr("密钥不回显、不在桌面保存；提交、取消、关闭或更换连接后清除。编辑时留空保留原凭据，更换服务地址必须填写新密钥。")
                maximumLength: 16384
                echoMode: TextInput.Password
                passwordMaskDelay: 0
                inputMethodHints: Qt.ImhHiddenText | Qt.ImhSensitiveData | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase
                placeholderText: page.controller.draftMode === "create" ? qsTr("添加账号必须提供新密钥") : qsTr("留空保留原凭据；更换地址需新密钥")
                KeyNavigation.tab: discoverButton.visible && discoverButton.enabled ? discoverButton : editorActions.firstAction
                KeyNavigation.backtab: changeDefaultBox.visible ? changeDefaultBox : page.accountPreset ? presetModelBox : modelField
            }
            ModelSettingsLabel {
                Layout.fillWidth: true
                text: qsTr("密钥仅通过当前已认证的 DSH 连接发送一次。编辑时留空保留原凭据；更换服务地址需要新密钥。")
                wrapMode: Text.Wrap
            }
            AccountAction {
                id: discoverButton
                objectName: "modelAccountDiscoverCatalog"
                text: qsTr("发现账号模型")
                visible: page.controller.draftMode === "edit"
                enabled: page.editing && page.controller.available && !page.controller.busy
                    && page.savedEndpoint && !!page.selected.configured
                Accessible.description: discoveryHint.text
                onChosen: (accountId, token) => {
                    if (enabled && accountId === page.controller.selectedId && token === page.controller.snapshotToken)
                        page.controller.discoverCatalog(endpointField.text)
                }
                KeyNavigation.tab: catalogBox.visible && catalogBox.enabled ? catalogBox : editorActions.firstAction
                KeyNavigation.backtab: secretField
            }
            ModelSettingsLabel {
                id: discoveryHint
                Layout.fillWidth: true
                visible: discoverButton.visible
                text: page.savedEndpoint
                    ? qsTr("仅使用此账号已保存的服务地址和凭据发现模型，不提交草稿；发现后仍需点击“保存账号”。")
                    : qsTr("服务地址已改变。请先保存账号，再发现该地址的模型。")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            ModelSettingsLabel { text: qsTr("账号目录模型"); visible: catalogBox.visible; Accessible.ignored: true }
            LiveComboBox {
                Layout.minimumHeight: 24
                id: catalogBox
                focusPolicy: Qt.StrongFocus
                objectName: "modelAccountCatalogModel"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                visible: page.showingCatalog
                enabled: page.editing && !page.controller.busy && page.showingCatalog
                Accessible.name: qsTr("账号目录模型")
                Accessible.description: catalogHint.text
                sourceModel: page.catalogRows
                owner: page.controller.selectedId + "\n" + page.controller.snapshotToken + "\n" + endpointField.text
                identityRoles: ["id"]
                textRole: "id"
                selection: modelField.text ? { id: modelField.text } : null
                displayText: currentIndex >= 0 ? currentText : qsTr("选择发现的模型")
                onChosen: (row, index) => modelField.text = row.id
                KeyNavigation.tab: editorActions.firstAction
                KeyNavigation.backtab: discoverButton.enabled ? discoverButton : secretField
                contentItem: GX.Label {
                    text: catalogBox.displayText
                    color: catalogBox.labelColor
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    verticalAlignment: Text.AlignVCenter
                }
                delegate: GX.ItemDelegate {
                    id: catalogOption
                    required property int index
                    required property var modelData
                    width: catalogBox.width
                    text: modelData.id
                    enabled: catalogBox.enabled
                    onPressed: catalogBox.beginChoice(index)
                    highlighted: catalogBox.highlightedIndex === index
                    Accessible.name: text
                    Accessible.role: Accessible.ListItem
                    Accessible.selectable: enabled
                    Accessible.selected: index === catalogBox.currentIndex
                    Accessible.onPressAction: {
                        if (!enabled) return
                        catalogBox.beginChoice(index)
                        catalogBox.activated(index)
                        catalogBox.popup.close()
                    }
                    contentItem: GX.Label {
                        text: catalogOption.text
                        color: catalogOption.selected && GX.GxdePalette.dark ? GX.GxdePalette.window : GX.GxdePalette.text
                        Accessible.ignored: true
                        textFormat: Text.PlainText
                        elide: Text.ElideMiddle
                        verticalAlignment: Text.AlignVCenter
                    }
                }
            }
            ModelSettingsLabel {
                id: catalogHint
                Layout.fillWidth: true
                visible: catalogBox.visible
                text: qsTr("已发现 %1 个模型；请选择目录模型，再点击“保存账号”。").arg(page.catalogRows.length)
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            Flow {
                id: editorActions
                readonly property Item firstAction: cancelButton
                readonly property Item previousField: catalogBox.visible && catalogBox.enabled ? catalogBox
                    : discoverButton.visible && discoverButton.enabled ? discoverButton : secretField
                Layout.alignment: Qt.AlignRight
                spacing: Metrics.spaceM
                SettingsActionButton {
                    id: cancelButton
                    objectName: "modelAccountCancel"
                    text: qsTr("取消")
                    enabled: page.editing && !page.controller.busy
                    KeyNavigation.tab: saveButton.enabled ? saveButton : null
                    KeyNavigation.backtab: editorActions.previousField
                    onClicked: page.cancelDraft()
                }
                SettingsActionButton {
                    id: saveButton
                    objectName: "modelAccountSave"
                    highlighted: true
                    text: qsTr("保存账号")
                    enabled: page.editing && page.controller.available && !page.controller.busy && page.writing
                        && nameField.text.trim().length > 0 && endpointField.text.trim().length > 0 && modelField.text.trim().length > 0
                        && (page.controller.draftMode === "edit" || secretField.text.length > 0)
                        && (!page.showingCatalog || catalogBox.currentIndex >= 0)
                    KeyNavigation.backtab: cancelButton
                    onClicked: page.saveDraft()
                }
            }
            ModelSettingsLabel {
                id: draftFeedback
                Layout.fillWidth: true
                text: page.controller.statusText
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.StatusBar
                Accessible.name: text
                // Adding the chooser and wrapping the status can change both bounds after focus moves.
                function revealDiscovery() {
                    if (page.editing && visible && !page.controller.busy
                            && (catalogBox.activeFocus || discoverButton.activeFocus))
                        page.feedbackReady(draftFeedback)
                }
                onYChanged: revealDiscovery()
                onHeightChanged: revealDiscovery()
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            visible: page.controller.draftMode === "delete"
            ModelSettingsLabel {
                Layout.fillWidth: true
                text: qsTr("确认删除“%1”？将移除该账号的原生提供者路由及专属凭据；不会改动其他账号或已有会话。").arg(page.controller.draftAccount.name || "")
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
            }
            Flow {
                Layout.fillWidth: true
                spacing: Metrics.spaceM
                SettingsActionButton {
                    objectName: "modelAccountConfirmDelete"
                    text: qsTr("确认删除")
                    enabled: page.editing && page.controller.available && !page.controller.busy
                    onClicked: page.controller.confirmDelete()
                }
                SettingsActionButton {
                    id: cancelDelete
                    text: qsTr("取消")
                    enabled: page.editing && !page.controller.busy
                    onClicked: page.cancelDraft()
                }
            }
            ModelSettingsLabel {
                id: deleteFeedback
                Layout.fillWidth: true
                text: page.controller.statusText
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.StatusBar
                Accessible.name: text
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            visible: page.controller.draftMode === "revoke"
            ModelSettingsLabel {
                Layout.fillWidth: true
                text: qsTr("确认撤销“%1”的凭据？账号、服务地址、模型、默认选择及已有会话均保留；再次使用该账号前需填写新密钥。").arg(page.controller.draftAccount.name || "")
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
            }
            Flow {
                Layout.fillWidth: true
                spacing: Metrics.spaceM
                SettingsActionButton {
                    id: cancelRevoke
                    objectName: "modelAccountCancelRevoke"
                    text: qsTr("取消")
                    enabled: page.editing && !page.controller.busy
                    onClicked: page.cancelDraft()
                    KeyNavigation.tab: confirmRevoke
                }
                SettingsActionButton {
                    id: confirmRevoke
                    objectName: "modelAccountConfirmRevoke"
                    text: qsTr("确认撤销")
                    enabled: page.editing && page.controller.available && !page.controller.busy
                    onClicked: page.controller.confirmRevoke()
                    KeyNavigation.backtab: cancelRevoke
                }
            }
            ModelSettingsLabel {
                id: revokeFeedback
                Layout.fillWidth: true
                text: page.controller.statusText
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.StatusBar
                Accessible.name: text
            }
        }
    }
}
