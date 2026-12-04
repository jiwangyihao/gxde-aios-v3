# GXTK7 exports a dynamic QML module, not a CMake package. Its backing library
# links Bernese; the application must not register a second copy of its types.
find_package(GxdeBerneseQt6 0.1.1 QUIET CONFIG)
if(NOT TARGET GxdeBernese::Qt6)
    message(FATAL_ERROR "GXTK7 requires GxdeBerneseQt6 0.1.1 or compatible (GxdeBernese::Qt6). Install libgxde-bernese-qt6-dev or set CMAKE_PREFIX_PATH to its SDK prefix.")
endif()

cmake_path(ABSOLUTE_PATH QT6_INSTALL_QML BASE_DIRECTORY "${QT6_INSTALL_PREFIX}" NORMALIZE OUTPUT_VARIABLE _gxde_qt_qml_root)
set(GXDE_GXTK7_QML_ROOT "${_gxde_qt_qml_root}" CACHE PATH "QML import root containing the installed QtQuick/Controls/Gxde module")
set(_gxde_module "${GXDE_GXTK7_QML_ROOT}/QtQuick/Controls/Gxde")
foreach(_file IN ITEMS qmldir gxde_style_plugin.qmltypes
        "${CMAKE_SHARED_MODULE_PREFIX}gxde_style_pluginplugin${CMAKE_SHARED_MODULE_SUFFIX}"
        "${CMAKE_SHARED_LIBRARY_PREFIX}gxde_style_plugin${CMAKE_SHARED_LIBRARY_SUFFIX}")
    if(NOT EXISTS "${_gxde_module}/${_file}")
        message(FATAL_ERROR "Incomplete QtQuick.Controls.Gxde module: missing ${_gxde_module}/${_file}. Install qml6-module-qtquick-controls-gxde or set GXDE_GXTK7_QML_ROOT to its QML import root.")
    endif()
endforeach()
file(STRINGS "${_gxde_module}/qmldir" _gxde_exports)
foreach(_entry IN ITEMS "module QtQuick.Controls.Gxde" "GXMainWindow 1.0 GXMainWindow.qml"
        "GXSettingsDialog 1.0 GXSettingsDialog.qml" "GXAbstractDialog 1.0 GXAbstractDialog.qml")
    if(NOT _entry IN_LIST _gxde_exports)
        message(FATAL_ERROR "Invalid GXTK7 module ${_gxde_module}/qmldir: missing '${_entry}'.")
    endif()
endforeach()
message(STATUS "GXTK7: ${_gxde_module}/qmldir; Bernese ${GxdeBerneseQt6_VERSION}: ${GxdeBerneseQt6_DIR}")
