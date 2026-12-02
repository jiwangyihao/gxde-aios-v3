cmake_minimum_required(VERSION 3.22)
project(gxde-aios-desktop VERSION 0.1.0 LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
include(CTest)
include(GNUInstallDirs)
find_package(Qt6 6.10 REQUIRED COMPONENTS Core Gui Network WebSockets Qml Quick QuickControls2 Widgets)
qt_standard_project_setup(REQUIRES 6.10)
find_path(QRENCODE_INCLUDE_DIR qrencode.h REQUIRED)
find_library(QRENCODE_LIBRARY NAMES qrencode REQUIRED)
set(GXDE_CONTRACTS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../contracts" CACHE PATH "Frozen GXDE AIOS consumer fixtures")

# W5 owns all native window/drag backends. Never substitute an OS-specific shell implementation.
if(NOT TARGET GXDE::Portal)
    set(GXDE_PLATFORM_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../gxde-aios-platform" CACHE PATH "gxde-aios-platform checkout")
    add_subdirectory("${GXDE_PLATFORM_SOURCE_DIR}" platform EXCLUDE_FROM_ALL)
endif()
add_subdirectory(src)
qt_add_qml_module(gxde_native STATIC URI Gxde.Native VERSION 1.0 CLASS_NAME GxdeNativePlugin
    OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/Gxde/Native" SOURCES app/NativeTypes.h)
target_include_directories(gxde_native PRIVATE app)
target_link_libraries(gxde_native PUBLIC gxde_desktop_core Qt6::Qml Qt6::Quick)
add_subdirectory(qml)

add_library(gxde_app STATIC app/AppEnvironment.cpp app/AppEnvironment.h)
target_include_directories(gxde_app PUBLIC app)
target_link_libraries(gxde_app PUBLIC gxde_desktop_core gxde_nativeplugin gxde_uiplugin)
qt_add_executable(gxde-aios-desktop WIN32 MACOSX_BUNDLE app/main.cpp)
get_target_property(qt_library_type Qt6::Core TYPE)
if(qt_library_type STREQUAL "SHARED_LIBRARY")
    # System QML plugins load dynamically; the two application modules are explicitly imported in UiImports.h.
    set_property(TARGET gxde-aios-desktop PROPERTY QT_QML_MODULE_NO_IMPORT_SCAN TRUE)
endif()
qt_add_resources(gxde_app desktop_icon PREFIX "/" FILES app/icon.svg app/gxde-aios-todo.svg)
target_link_libraries(gxde-aios-desktop PRIVATE gxde_app)
install(TARGETS gxde-aios-desktop
    RUNTIME DESTINATION "${CMAKE_INSTALL_BINDIR}" COMPONENT Desktop
    BUNDLE DESTINATION . COMPONENT Desktop)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    install(FILES app/gxde-aios-portal.desktop app/gxde-aios-todo.desktop
        DESTINATION "${CMAKE_INSTALL_DATADIR}/applications" COMPONENT Desktop)
    install(FILES app/gxde-aios-portal.svg app/gxde-aios-todo.svg
        DESTINATION "${CMAKE_INSTALL_DATADIR}/icons/hicolor/scalable/apps" COMPONENT Desktop)
endif()
if(BUILD_TESTING)
    find_package(Qt6 6.10 REQUIRED COMPONENTS Test QuickTest)
    add_subdirectory(tests)
endif()
