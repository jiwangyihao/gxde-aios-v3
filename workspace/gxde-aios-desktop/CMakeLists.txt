cmake_minimum_required(VERSION 3.22)
project(gxde-aios-desktop VERSION 0.1.0 LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
include(CTest)
include(GNUInstallDirs)
set(GXDE_DESKTOP_QT_MIN_VERSION 6.10)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    set(GXDE_DESKTOP_QT_MIN_VERSION 6.8.2)
endif()
find_package(Qt6 ${GXDE_DESKTOP_QT_MIN_VERSION} REQUIRED COMPONENTS Core Gui Network WebSockets Qml Quick QuickControls2 Widgets)
# Older Qt releases export this with Quick; newer kits package it separately.
if(NOT TARGET Qt6::QuickPrivate)
    find_package(Qt6QuickPrivate ${Qt6_VERSION} EXACT REQUIRED CONFIG)
endif()
qt_standard_project_setup(REQUIRES ${GXDE_DESKTOP_QT_MIN_VERSION} SUPPORTS_UP_TO 6.10)
find_path(QRENCODE_INCLUDE_DIR qrencode.h REQUIRED)
find_library(QRENCODE_LIBRARY NAMES qrencode REQUIRED)
set(GXDE_CONTRACTS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../contracts" CACHE PATH "Frozen GXDE AIOS consumer fixtures")

# W5 owns all native window/drag backends. Never substitute an OS-specific shell implementation.
if(NOT TARGET GXDE::Portal)
    set(GXDE_PLATFORM_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../gxde-aios-platform" CACHE PATH "gxde-aios-platform checkout")
    add_subdirectory("${GXDE_PLATFORM_SOURCE_DIR}" platform EXCLUDE_FROM_ALL)
endif()
include(cmake/gxtk7/Discover.cmake)
add_subdirectory(src)
# Ship optional artwork as its own install component, not as compiled QML data.
add_subdirectory(../mascot-packs "${CMAKE_CURRENT_BINARY_DIR}/mascot-packs")
include(cmake/ManagedHostRuntime.cmake)
qt_add_qml_module(gxde_native STATIC URI Gxde.Native VERSION 1.0 CLASS_NAME GxdeNativePlugin
    OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/Gxde/Native" SOURCES app/NativeTypes.h app/SettingsFont.h app/SettingsFont.cpp
    app/PortalBackground.h app/PortalBackground.cpp)
target_include_directories(gxde_native PRIVATE app)
target_link_libraries(gxde_native PUBLIC gxde_desktop_core Qt6::Qml Qt6::Quick)
target_link_libraries(gxde_native PRIVATE Qt6::QuickPrivate)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    find_package(PkgConfig REQUIRED)
    get_target_property(qt_gui_features Qt6::Gui QT_ENABLED_PUBLIC_FEATURES)
    if("xcb" IN_LIST qt_gui_features)
        pkg_check_modules(GXDE_PORTAL_FRAME REQUIRED IMPORTED_TARGET xcb)
        target_link_libraries(gxde_native PRIVATE PkgConfig::GXDE_PORTAL_FRAME)
        target_compile_definitions(gxde_native PRIVATE GXDE_PORTAL_XCB_FRAME)
    endif()
    pkg_check_modules(GXDE_SETTINGS_GOBJECT REQUIRED IMPORTED_TARGET gobject-2.0)
    target_link_libraries(gxde_native PRIVATE PkgConfig::GXDE_SETTINGS_GOBJECT ${CMAKE_DL_LIBS})
endif()
add_subdirectory(qml)

add_library(gxde_app STATIC app/AppEnvironment.cpp app/AppEnvironment.h app/ChatHosts.cpp app/ChatHosts.h)
target_sources(gxde_app PRIVATE app/LaunchLinkAccessibility.cpp)
target_link_libraries(gxde_app PRIVATE Qt6::QuickPrivate)
if(WIN32)
    target_sources(gxde_app PRIVATE app/WindowsPortalSurface.cpp)
endif()
target_include_directories(gxde_app PUBLIC app)
target_link_libraries(gxde_app PUBLIC gxde_desktop_core gxde_nativeplugin gxde_uiplugin)
include(cmake/DesktopAbout.cmake)
qt_add_executable(gxde-aios-desktop WIN32 MACOSX_BUNDLE app/main.cpp)
if(APPLE)
    set(desktop_macos_icon "${CMAKE_CURRENT_SOURCE_DIR}/app/gxde-aios-desktop.icns")
    set_source_files_properties("${desktop_macos_icon}" PROPERTIES MACOSX_PACKAGE_LOCATION "Resources")
    target_sources(gxde-aios-desktop PRIVATE "${desktop_macos_icon}")
    set_target_properties(gxde-aios-desktop PROPERTIES MACOSX_BUNDLE_ICON_FILE "gxde-aios-desktop.icns")
endif()
# The deployment consumer checks this definition after Discover.cmake validates the SDK.
target_compile_definitions(gxde-aios-desktop PRIVATE GXDE_DESKTOP_GXTK7)
if(WIN32 AND GXDE_DSH_MANAGED_RUNTIME)
    target_compile_definitions(gxde-aios-desktop PRIVATE GXDE_WINDOWS_MANAGED_HOST)
endif()
get_target_property(qt_library_type Qt6::Core TYPE)
if(qt_library_type STREQUAL "SHARED_LIBRARY")
    # System QML plugins load dynamically; the application modules are imported in UiImports.h.
    set_property(TARGET gxde-aios-desktop PROPERTY QT_QML_MODULE_NO_IMPORT_SCAN TRUE)
endif()
qt_add_resources(gxde_app desktop_icon PREFIX "/" FILES app/icon.svg app/chat-mark.svg app/gxde-aios-todo.svg)
target_link_libraries(gxde-aios-desktop PRIVATE gxde_app)
install(TARGETS gxde-aios-desktop
    RUNTIME DESTINATION "${CMAKE_INSTALL_BINDIR}" COMPONENT Desktop
    BUNDLE DESTINATION . COMPONENT Desktop)
# The QML presets and Host capacity facts share one upstream notice bundle.
set(preset_notice_source "${CMAKE_CURRENT_SOURCE_DIR}/../gxde-aios-plugins/packages/workspace")
if(APPLE)
    set(preset_notice_destination "gxde-aios-desktop.app/Contents/Resources/licenses/alibaba-presets")
else()
    set(preset_notice_destination "${CMAKE_INSTALL_DATADIR}/doc/gxde-aios-desktop/licenses/alibaba-presets")
endif()
install(FILES
    "${preset_notice_source}/LICENSE-alibaba-presets.txt"
    "${preset_notice_source}/NOTICE-alibaba-presets-upstream.txt"
    "${preset_notice_source}/NOTICE-alibaba-presets.txt"
    DESTINATION "${preset_notice_destination}" COMPONENT Desktop)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    set(portal_media_source "${CMAKE_CURRENT_SOURCE_DIR}/../gxde-aios-plugins/packages/portal/media")
    set(portal_media_dir "${CMAKE_INSTALL_LIBEXECDIR}/gxde-aios/portal-media")
    file(RELATIVE_PATH portal_media_relative "/${CMAKE_INSTALL_BINDIR}" "/${portal_media_dir}")
    target_compile_definitions(gxde_desktop_core PRIVATE GXDE_PORTAL_MEDIA_DIR="${portal_media_relative}")
    install(PROGRAMS "${portal_media_source}/gxde-portal-media"
        DESTINATION "${portal_media_dir}" COMPONENT PortalMedia EXCLUDE_FROM_ALL)
    install(FILES "${portal_media_source}/background.py"
        "${portal_media_source}/audio.py" "${portal_media_source}/vocals.py"
        DESTINATION "${portal_media_dir}" COMPONENT PortalMedia EXCLUDE_FROM_ALL)
    set(GXDE_PORTAL_SENSEVOICE_DIR "" CACHE PATH "Optional offline SenseVoice assets for Portal transcription")
    if(GXDE_PORTAL_SENSEVOICE_DIR)
        install(FILES "${GXDE_PORTAL_SENSEVOICE_DIR}/model.int8.onnx"
                      "${GXDE_PORTAL_SENSEVOICE_DIR}/tokens.txt"
                      "${GXDE_PORTAL_SENSEVOICE_DIR}/silero_vad.onnx"
                DESTINATION "${portal_media_dir}/sensevoice" COMPONENT PortalMedia EXCLUDE_FROM_ALL)
    endif()
    if(GXDE_BUILD_COMPUTER_USE)
        add_dependencies(gxde-aios-desktop gxde-computer-use)
        install(TARGETS gxde-computer-use
            RUNTIME DESTINATION "${CMAKE_INSTALL_BINDIR}" COMPONENT Desktop)
        get_target_property(computer_use_source_dir gxde-computer-use SOURCE_DIR)
        install(FILES "${computer_use_source_dir}/gxde-computer-use-safety.desktop"
            DESTINATION "${CMAKE_INSTALL_DATADIR}/applications" COMPONENT Desktop)
    endif()
    install(FILES cmake/gxtk7/licenses/GPL-3.0.txt cmake/gxtk7/licenses/Apache-2.0.txt
        cmake/gxtk7/licenses/LGPL-2.1.txt cmake/gxtk7/licenses/UPSTREAM-NOTICES.txt
        DESTINATION "${CMAKE_INSTALL_DATADIR}/doc/gxde-aios-desktop/licenses/gxtk7" COMPONENT Desktop)
    set(desktop_executable "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop")
    set(desktop_hook "${CMAKE_CURRENT_BINARY_DIR}/gxde-aios-desktop.slimy")
    include(cmake/ConfigureKeepaliveHook.cmake)
    target_compile_definitions(gxde_desktop_core PRIVATE GXDE_K9_HOOK_PATH="${CMAKE_INSTALL_FULL_DATADIR}/gxde-k9/slimy/gxde-aios-desktop.slimy")
    install(PROGRAMS "${desktop_hook}" DESTINATION "${CMAKE_INSTALL_DATADIR}/gxde-k9/slimy" COMPONENT Desktop)
    install(FILES app/gxde-aios-desktop.desktop app/gxde-aios-portal.desktop app/gxde-aios-todo.desktop
        DESTINATION "${CMAKE_INSTALL_DATADIR}/applications" COMPONENT Desktop)
    install(FILES app/gxde-aios-portal.svg app/gxde-aios-todo.svg
        DESTINATION "${CMAKE_INSTALL_DATADIR}/icons/hicolor/scalable/apps" COMPONENT Desktop)
    install(FILES app/icon.svg DESTINATION "${CMAKE_INSTALL_DATADIR}/icons/hicolor/scalable/apps"
        RENAME gxde-aios-desktop.svg COMPONENT Desktop)
endif()
if(BUILD_TESTING)
    find_package(Qt6 ${GXDE_DESKTOP_QT_MIN_VERSION} REQUIRED COMPONENTS Test QuickTest)
    add_subdirectory(tests)
endif()
