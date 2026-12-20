# Only package and compile the implementation supported by the selected Qt.
set(chat_session_filter ChatSessionFilter.qml)
if(Qt6_VERSION VERSION_LESS 6.10)
    set(chat_session_filter qt68/ChatSessionFilter.qml)
    set_source_files_properties(${chat_session_filter} PROPERTIES QT_RESOURCE_ALIAS ChatSessionFilter.qml)
endif()
set(desk_item_card DeskItemCard.qml)
if(Qt6_VERSION VERSION_LESS 6.9)
    set(desk_item_card qt68/DeskItemCard.qml)
    set_source_files_properties(${desk_item_card} PROPERTIES QT_RESOURCE_ALIAS DeskItemCard.qml)
endif()

qt_add_qml_module(gxde_ui STATIC URI Gxde.Desktop VERSION 1.0 CLASS_NAME GxdeDesktopPlugin
    OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/Gxde/Desktop"
    IMPORT_PATH "${CMAKE_BINARY_DIR}" "${GXDE_GXTK7_QML_ROOT}"
    QML_FILES
        ${chat_session_filter} ${desk_item_card}
        WorkbenchDialog.qml
        WorkbenchNotice.qml
        SettingsFieldBackground.qml
        SettingsActionButton.qml
        MascotLicenseDialog.qml
        LiveComboBox.qml
        WorkbenchSettings.qml SurfaceCard.qml ActionIconButton.qml AppGlyph.qml
        Glyphs.js
        Main.qml ChatWorkspace.qml ChatNavigation.qml ChatTranscript.qml ChatMessage.qml
        ChatWorkspaceTree.qml ChatManagementView.qml SidebarSelection.qml
        ChatAppearanceDialog.qml ChatColors.js
        ChatComposer.qml ChatMarkdown.qml ChatDraft.qml ChatRequestCard.qml ChatQuestion.qml
        ChatQuestionDock.qml
        ChatHeaderData.qml
        ChatMarkdownBody.qml ChatCodeBlock.qml
        ChatAttachmentChip.qml
        ChatQueue.qml ChatSessionInfo.qml ChatAccountingDialog.qml
        MessageVersionsDialog.qml
        AttachmentPreviewDialog.qml DraftDestinationDialog.qml
        DownloadReplaceDialog.qml
        ExternalLinkDialog.qml
        ShellMetrics.js
        LegacyHistoryDialog.qml PreferenceMigrationDialog.qml
        ModelRequestSettingsPage.qml
        ModelSettingsLabel.qml
        ModelPricingEditor.qml
        CatalogMetadataEditor.qml
        ModelAccountSettingsPage.qml
        AccountPresets.js
        SearchSettingsPage.qml
        DataDirectoryPage.qml
        ConnectionProxyPage.qml
        McpStdioPage.qml
        PortalAutoPopupSwitch.qml
        PortalFactory.qml
        PortalDialog.qml PortalDialogButton.qml
        PortalSegmentDialog.qml
        PortalDecodedAddressDialog.qml
        PortalSpeechDialog.qml
        AboutDialog.qml
        RemotePanel.qml PortalWindow.qml TodoWindow.qml DeskItemTile.qml DeskWindowTarget.qml DeskActionTile.qml
        WindowJumpGrid.qml
        ExtensionSlot.qml KitSettings.qml KitPanel.qml KitView.qml KitNode.qml KitChart.qml MascotHost.qml
    RESOURCES composer-shadow.png)
target_link_libraries(gxde_ui PUBLIC gxde_native Qt6::Quick Qt6::QuickControls2)
