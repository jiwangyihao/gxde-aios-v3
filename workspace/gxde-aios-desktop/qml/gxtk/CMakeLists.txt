set_source_files_properties(Theme.qml PROPERTIES QT_QML_SINGLETON_TYPE TRUE)
qt_add_qml_module(gxde_kit STATIC URI GxdeKit VERSION 1.0 CLASS_NAME GxdeKitPlugin
    OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/GxdeKit"
    IMPORT_PATH "${CMAKE_BINARY_DIR}"
    QML_FILES
        Theme.qml WindowPalette.qml Glyphs.js Icon.qml
        Button.qml PrimaryButton.qml IconButton.qml ToolButton.qml
        TextField.qml TextArea.qml ComboBox.qml CheckBox.qml RadioButton.qml Switch.qml
        Frame.qml Card.qml GroupBox.qml Pane.qml Label.qml
        Menu.qml MenuItem.qml MenuSeparator.qml Dialog.qml DialogButtonBox.qml
        ToolBar.qml TabBar.qml TabButton.qml ItemDelegate.qml Popup.qml ToolTip.qml
        ScrollView.qml ScrollBar.qml SplitView.qml ProgressBar.qml BusyIndicator.qml)
target_link_libraries(gxde_kit PUBLIC Qt6::Quick Qt6::QuickControls2)
