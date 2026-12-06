# Include from tests/CMakeLists.txt after Qt6::Test has been found.
add_executable(tst_about_localization "${CMAKE_CURRENT_LIST_DIR}/../tests/tst_about_localization.cpp")
target_link_libraries(tst_about_localization PRIVATE gxde_app Qt6::Test)
target_compile_definitions(tst_about_localization PRIVATE
    GXDE_CONTRACTS_DIR="${GXDE_CONTRACTS_DIR}"
    GXDE_EXPECTED_DESKTOP_RELEASE="${PROJECT_VERSION}")
add_test(NAME about_localization COMMAND tst_about_localization)
set_tests_properties(about_localization PROPERTIES
    LABELS "integration;private-offscreen;localization"
    TIMEOUT 30
    ENVIRONMENT "GXDE_ABOUT_ARTIFACTS=${CMAKE_BINARY_DIR}/artifacts/about-localization")

# Opt in with the actual installed bridge; a schema sample is not a running bridge.
set(GXDE_TEST_ABOUT_BRIDGE "" CACHE FILEPATH "Installed dsh-go-bridge/package.json for the native About test")
if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND GXDE_TEST_ABOUT_BRIDGE)
    foreach(input GXDE_TEST_DSH_NODE GXDE_TEST_DSH_ENTRY GXDE_TEST_ABOUT_BRIDGE)
        if(NOT EXISTS "${${input}}")
            message(FATAL_ERROR "Missing native About test dependency: ${input}")
        endif()
    endforeach()
    find_program(GXDE_PREFERENCE_PYTHON NAMES python3 HINTS /usr/bin REQUIRED)
    add_test(NAME about_window_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/d1/about_window_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --release "${PROJECT_VERSION}" --node "${GXDE_TEST_DSH_NODE}" --cli "${GXDE_TEST_DSH_ENTRY}"
        --bridge "${GXDE_TEST_ABOUT_BRIDGE}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/about-window")
    set_tests_properties(about_window_x11 PROPERTIES LABELS "integration;private-x11;localization" TIMEOUT 120)
endif()

# This checks the installed app, not the QuickTest shell or a build-tree executable.
set(GXDE_TEST_ABOUT_INSTALL_PREFIX "" CACHE PATH "Desktop installation for About reading checks")
if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND GXDE_TEST_ABOUT_INSTALL_PREFIX)
    find_program(GXDE_PREFERENCE_PYTHON NAMES python3 HINTS /usr/bin REQUIRED)
    foreach(layout IN ITEMS narrow wide)
        add_test(NAME about_reading_${layout}_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/d1/about_reading_x11.py" --layout "${layout}"
            --prefix "${GXDE_TEST_ABOUT_INSTALL_PREFIX}" --clipboard $<TARGET_FILE:portal_drag_source>
            --qml-root "${GXDE_GXTK7_QML_ROOT}" --library-root "$<TARGET_FILE_DIR:GxdeBernese::Qt6>"
            --artifacts "${CMAKE_BINARY_DIR}/artifacts/about-reading")
        set_tests_properties(about_reading_${layout}_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 90)
    endforeach()
endif()
