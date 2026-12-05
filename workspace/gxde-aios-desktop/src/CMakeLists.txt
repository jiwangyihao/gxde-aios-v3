set(slot_policy "${GXDE_CONTRACTS_DIR}/ui/slots.json")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${slot_policy}")
file(READ "${slot_policy}" GXDE_SLOT_POLICY_JSON)
configure_file(extensions/FrozenSlots.h.in FrozenSlots.h @ONLY)

find_package(ICU REQUIRED COMPONENTS i18n uc)
add_library(gxde_desktop_core STATIC
    net/DshTransport.cpp net/DshTransport.h
    history/LegacyHistory.cpp history/LegacyHistory.h
    history/MessageVersionIndex.cpp history/MessageVersionIndex.h
    preferences/PreferenceOutcome.h preferences/PreferenceTargetFile.h preferences/LegacyIni.h preferences/LegacyIni.cpp
    preferences/PanelPreferences.h preferences/PanelPreferences.cpp
    preferences/PreferenceMigration.h preferences/PreferenceMigration.cpp
    preferences/ModelRequestSettings.cpp preferences/ModelRequestSettings.h
    preferences/ConnectionProxySettings.cpp preferences/ConnectionProxySettings.h
    preferences/KeepalivePreferences.cpp preferences/KeepalivePreferences.h
    input/AttachmentDrop.cpp input/AttachmentDrop.h
    input/ChatFilePicker.cpp input/ChatFilePicker.h
    input/SelectedFilePolicy.cpp input/SelectedFilePolicy.h
    input/LocalPreviewImage.cpp input/LocalPreviewImage.h
    platform/DesktopServices.cpp platform/DesktopServices.h
    platform/ShellHost.cpp platform/ShellHost.h
    platform/ApprovalNotices.cpp platform/ApprovalNotices.h
    platform/PlatformBridge.cpp platform/PlatformBridge.h
    engine/ChatEngine.cpp engine/ChatEngine.h
    engine/OwnedEngine.cpp engine/OwnedEngine.h
    engine/ChatSession.cpp engine/ChatSession.h
    engine/ChatMessageModel.cpp engine/ChatMessageModel.h
    chatview/ChatMarkdownDocument.cpp chatview/ChatMarkdownDocument.h
    chatview/MathTypesetter.cpp chatview/MathTypesetter.h
    chatview/MarkdownSections.cpp chatview/MarkdownSections.h
    desk/DeskStore.cpp desk/DeskStore.h desk/DeskDragSource.cpp desk/DeskDragSource.h
    desk/PortalStagingClient.cpp desk/PortalStagingClient.h
    desk/DeskDataDirectory.cpp
    desk/SharedTodoClient.cpp desk/SharedTodoClient.h
    desk/FactoryFile.cpp desk/FactoryFile.h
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
# Find the data component relative to the executable, including after --prefix relocation.
if(APPLE)
    set(mascot_executable_dir "${CMAKE_INSTALL_PREFIX}/gxde-aios-desktop.app/Contents/MacOS")
else()
    set(mascot_executable_dir "${CMAKE_INSTALL_FULL_BINDIR}")
endif()
file(RELATIVE_PATH mascot_root "${mascot_executable_dir}" "${CMAKE_INSTALL_FULL_DATADIR}/gxde-aios/mascots")
target_compile_definitions(gxde_desktop_core PRIVATE GXDE_INSTALLED_MASCOT_ROOT="${mascot_root}")
target_include_directories(gxde_desktop_core PUBLIC . "${GXDE_CONTRACTS_DIR}/include" PRIVATE "${QRENCODE_INCLUDE_DIR}" "${CMAKE_CURRENT_BINARY_DIR}")
target_link_libraries(gxde_desktop_core PUBLIC Qt6::Core Qt6::Gui Qt6::Quick Qt6::QuickControls2
    Qt6::Network Qt6::WebSockets Qt6::Widgets GXDE::Portal GXDE::WindowEffects
    PRIVATE GXDE::AudioMetadata "${QRENCODE_LIBRARY}" ICU::i18n ICU::uc)
if(TARGET GXDE::Notifications)
    target_link_libraries(gxde_desktop_core PUBLIC GXDE::Notifications)
    target_compile_definitions(gxde_desktop_core PUBLIC GXDE_DESKTOP_NOTIFICATIONS=1)
endif()

# Only the Linux GXDE::Portal target exports this concrete fallback. Other platforms
# keep ordinary task navigation; none of the native window APIs belong in the shell.
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    target_compile_definitions(gxde_desktop_core PRIVATE GXDE_DESKTOP_WINDOW_GRID=1)
endif()
