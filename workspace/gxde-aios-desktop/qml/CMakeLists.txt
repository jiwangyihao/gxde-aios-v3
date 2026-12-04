qt_add_qml_module(gxde_ui STATIC URI Gxde.Desktop VERSION 1.0 CLASS_NAME GxdeDesktopPlugin
    OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/Gxde/Desktop"
    IMPORT_PATH "${CMAKE_BINARY_DIR}" "${GXDE_GXTK7_QML_ROOT}"
    QML_FILES
        WorkbenchDialog.qml
        WorkbenchSettings.qml SurfaceCard.qml ActionIconButton.qml AppGlyph.qml
        Glyphs.js
        Main.qml ChatWorkspace.qml ChatNavigation.qml ChatTranscript.qml ChatMessage.qml
        ChatAppearanceDialog.qml ChatColors.js
        ChatComposer.qml ChatMarkdown.qml ChatDraft.qml ChatRequestCard.qml ChatQuestion.qml
        ChatMarkdownBody.qml ChatCodeBlock.qml
        ChatAttachmentChip.qml
        ChatQueue.qml ChatSessionInfo.qml ChatAccountingDialog.qml
        MessageVersionsDialog.qml
        AttachmentPreviewDialog.qml DraftDestinationDialog.qml
        ShellMetrics.js
        LegacyHistoryDialog.qml PreferenceMigrationDialog.qml
        ModelRequestSettingsPage.qml
        DataDirectoryPage.qml
        ConnectionProxyPage.qml
        PortalAutoPopupSwitch.qml
        AboutDialog.qml
        RemotePanel.qml PortalWindow.qml TodoWindow.qml DeskItemTile.qml DeskWindowTarget.qml DeskActionTile.qml
        WindowJumpGrid.qml
        ExtensionSlot.qml KitSettings.qml KitPanel.qml KitView.qml KitNode.qml KitChart.qml MascotHost.qml)
target_link_libraries(gxde_ui PUBLIC gxde_native Qt6::Quick Qt6::QuickControls2)
