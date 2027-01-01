set(slot_policy "${GXDE_CONTRACTS_DIR}/ui/slots.json")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${slot_policy}")
file(READ "${slot_policy}" GXDE_SLOT_POLICY_JSON)
configure_file(extensions/FrozenSlots.h.in FrozenSlots.h @ONLY)

find_package(ICU REQUIRED COMPONENTS i18n uc)
add_library(gxde_desktop_core STATIC
    net/DshTransport.cpp net/DshTransport.h net/DshCurrency.h
    history/LegacyHistory.cpp history/LegacyHistory.h
    history/MessageVersionIndex.cpp history/MessageVersionIndex.h
    preferences/PreferenceOutcome.h preferences/PreferenceTargetFile.h preferences/LegacyIni.h preferences/LegacyIni.cpp
    preferences/PanelPreferences.h preferences/PanelPreferences.cpp
    preferences/PreferenceMigration.h preferences/PreferenceMigration.cpp
    preferences/ModelRequestSettings.cpp preferences/ModelRequestSettings.h
    preferences/ModelPricing.cpp
    preferences/CatalogMetadataSettings.cpp preferences/CatalogMetadataSettings.h
    preferences/AccountSettings.cpp preferences/AccountSettings.h
    preferences/AccountLabel.h
    preferences/SearchSettings.cpp preferences/SearchSettings.h
    preferences/AccountExportTarget.cpp preferences/AccountExportTarget.h
    preferences/ConnectionProxySettings.cpp preferences/ConnectionProxySettings.h
    preferences/McpStdioSettings.cpp preferences/McpStdioSettings.h
    preferences/KeepalivePreferences.cpp preferences/KeepalivePreferences.h
    preferences/ChatWindowBackground.cpp preferences/ChatWindowBackground.h
    input/AttachmentDrop.cpp input/AttachmentDrop.h
    input/ChatFilePicker.cpp input/ChatFilePicker.h
    input/SelectedFilePolicy.cpp input/SelectedFilePolicy.h
    input/LocalPreviewImage.cpp input/LocalPreviewImage.h
    platform/DesktopDataPaths.cpp platform/DesktopDataPaths.h
    platform/DesktopServices.cpp platform/DesktopServices.h
    platform/ShellHost.cpp platform/ShellHost.h
    platform/ApprovalNotices.cpp platform/ApprovalNotices.h
    platform/PlatformBridge.cpp platform/PlatformBridge.h
    engine/ChatEngine.cpp engine/ChatEngine.h
    engine/DshManagement.cpp engine/DshManagement.h
    engine/OwnedEngine.cpp engine/OwnedEngine.h
    engine/ChatSession.cpp engine/ChatSession.h
    engine/ChatMessageModel.cpp engine/ChatMessageModel.h
    chatview/ChatMarkdownDocument.cpp chatview/ChatMarkdownDocument.h
    chatview/MathTypesetter.cpp chatview/MathTypesetter.h
    chatview/MarkdownSections.cpp chatview/MarkdownSections.h
    desk/DeskStore.cpp desk/DeskStore.h desk/DeskDragSource.cpp desk/DeskDragSource.h
    desk/PortalStagingClient.cpp desk/PortalStagingClient.h
    desk/PortalLocalMedia.cpp
    desk/LocalStagingPipe.cpp desk/LocalStagingPipe.h
    desk/DeskDataDirectory.cpp
    desk/SharedTodoClient.cpp desk/SharedTodoClient.h
    desk/FactoryFile.cpp desk/FactoryFile.h
    desk/LocalSpeech.cpp desk/LocalSpeech.h
    desk/LinkDownload.cpp desk/LinkDownload.h
    desk/PortalPopupGate.cpp desk/PortalPopupGate.h
    desk/PortalPlacement.cpp desk/PortalPlacement.h
    desk/TodoWindowPlacement.cpp desk/TodoWindowPlacement.h
    remote/RemoteController.cpp remote/RemoteController.h
    remote/RemoteProtocol.cpp remote/RemoteProtocol.h remote/RemoteQrCode.cpp remote/RemoteQrCode.h
    extensions/ExtensionHost.cpp extensions/ExtensionHost.h
    extensions/KitDocument.cpp extensions/KitDocument.h extensions/MascotPacks.cpp extensions/MascotPacks.h)
if(Qt6_VERSION VERSION_LESS 6.10)
    target_sources(gxde_desktop_core PRIVATE engine/SessionFilterModel.cpp engine/SessionFilterModel.h)
endif()
target_include_directories(gxde_desktop_core PUBLIC . "${GXDE_CONTRACTS_DIR}/include" PRIVATE "${QRENCODE_INCLUDE_DIR}" "${CMAKE_CURRENT_BINARY_DIR}")
target_link_libraries(gxde_desktop_core PUBLIC Qt6::Core Qt6::Gui Qt6::Quick Qt6::QuickControls2
    Qt6::Network Qt6::WebSockets Qt6::Widgets GXDE::Portal GXDE::WindowEffects
    PRIVATE GXDE::AudioMetadata "${QRENCODE_LIBRARY}" ICU::i18n ICU::uc)
if(APPLE)
    target_link_libraries(gxde_desktop_core PRIVATE "-framework ApplicationServices")
endif()
if(gxde_native_notifications)
    target_link_libraries(gxde_desktop_core PUBLIC GXDE::Notifications)
    target_compile_definitions(gxde_desktop_core PUBLIC GXDE_DESKTOP_NOTIFICATIONS=1)
endif()

# Only the Linux GXDE::Portal target exports this concrete fallback. Other platforms
# keep ordinary task navigation; none of the native window APIs belong in the shell.
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    find_package(PkgConfig REQUIRED)
    get_target_property(qt_gui_features Qt6::Gui QT_ENABLED_PUBLIC_FEATURES)
    if("xcb" IN_LIST qt_gui_features)
        # X11 builds require the source-side receipt observer. A successful
        # XdndFinished alone does not prove delivery to the final receiver.
        pkg_check_modules(GXDE_XRECORD REQUIRED IMPORTED_TARGET x11 xtst)
        target_link_libraries(gxde_desktop_core PRIVATE PkgConfig::GXDE_XRECORD)
    endif()
    pkg_check_modules(GXDE_KEEPALIVE_GLIB REQUIRED IMPORTED_TARGET glib-2.0)
    target_link_libraries(gxde_desktop_core PRIVATE PkgConfig::GXDE_KEEPALIVE_GLIB)
    target_compile_definitions(gxde_desktop_core PRIVATE GXDE_DESKTOP_WINDOW_GRID=1)
endif()
