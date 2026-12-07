# Included by the root after gxde_app is created. Catalogs stay in the binary
# tree and are embedded; installed applications never need a source-tree path.
# Qt's lrelease executable can be installed without its LinguistTools CMake
# package. Ask the host Qt installation for its tool directory first.
find_program(GXDE_ABOUT_QTPATHS NAMES qtpaths6 qtpaths
    HINTS "${QT_HOST_PATH}/bin" "${QT6_INSTALL_PREFIX}/bin")
if(GXDE_ABOUT_QTPATHS)
    execute_process(COMMAND "${GXDE_ABOUT_QTPATHS}" --query QT_HOST_BINS
        OUTPUT_VARIABLE desktop_about_qt_bins OUTPUT_STRIP_TRAILING_WHITESPACE)
endif()
find_program(GXDE_ABOUT_LRELEASE NAMES lrelease6 lrelease-qt6 lrelease
    HINTS "${desktop_about_qt_bins}" "${QT_HOST_PATH}/bin" "${QT6_INSTALL_PREFIX}/bin" REQUIRED)
set(desktop_about_root "${CMAKE_CURRENT_LIST_DIR}/..")
target_sources(gxde_app PRIVATE
    "${desktop_about_root}/app/AboutInfo.cpp" "${desktop_about_root}/app/AboutInfo.h"
    "${desktop_about_root}/app/DesktopTranslations.cpp" "${desktop_about_root}/app/DesktopTranslations.h")
target_compile_definitions(gxde_app PRIVATE GXDE_DESKTOP_RELEASE="${PROJECT_VERSION}")
set(desktop_about_catalogs)
foreach(locale en en_GB zh)
    set(catalog "${CMAKE_CURRENT_BINARY_DIR}/translations/gxde_desktop_${locale}.qm")
    add_custom_command(OUTPUT "${catalog}"
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${CMAKE_CURRENT_BINARY_DIR}/translations"
        COMMAND "${GXDE_ABOUT_LRELEASE}" "${desktop_about_root}/translations/gxde_desktop_${locale}.ts" -qm "${catalog}"
        DEPENDS "${desktop_about_root}/translations/gxde_desktop_${locale}.ts"
        VERBATIM)
    list(APPEND desktop_about_catalogs "${catalog}")
endforeach()
qt_add_resources(gxde_app desktop_about_translations
    PREFIX "/gxde/i18n"
    BASE "${CMAKE_CURRENT_BINARY_DIR}/translations"
    FILES ${desktop_about_catalogs})
