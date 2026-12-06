find_package(Qt6 QUIET COMPONENTS WaylandCompositor)
if(NOT TARGET Qt6::WaylandCompositor)
    return()
endif()
find_package(PkgConfig REQUIRED)
pkg_check_modules(PORTAL_WL_CLIENT QUIET wayland-client wayland-protocols)
find_program(PORTAL_WL_SCANNER wayland-scanner)
if(NOT PORTAL_WL_CLIENT_FOUND OR NOT PORTAL_WL_SCANNER)
    return()
endif()
enable_language(C)
add_subdirectory(../../../gxde-aios-platform/tests/f135/wayland-delivery receiver)
add_executable(portal_wayland_drop_seat seat.cpp)
target_link_libraries(portal_wayland_drop_seat PRIVATE Qt6::Quick Qt6::WaylandCompositor)

set(GXDE_TEST_WAYLAND_DROP_APP "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" CACHE FILEPATH
    "Installed Portal executable for the independent Wayland receiver test")
set(artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-wayland-drop")
file(MAKE_DIRECTORY "${artifacts}")
set(sdk_args)
if(GXDE_GXTK7_QML_ROOT MATCHES "^(.+)/lib/([^/]+/)?qt6/qml/?$")
    list(APPEND sdk_args --gxtk7-prefix "${CMAKE_MATCH_1}")
elseif(GXDE_GXTK7_QML_ROOT MATCHES "^(.+)/qml/?$")
    list(APPEND sdk_args --gxtk7-prefix "${CMAKE_MATCH_1}")
endif()
add_test(NAME portal_wayland_drop_v1 COMMAND bash
    "${CMAKE_CURRENT_SOURCE_DIR}/../portal_single_writer/run-isolated.sh"
    --wayland-drop $<TARGET_FILE:portal_wayland_drop_seat> $<TARGET_FILE:f135_wayland_receiver>
    --app "${GXDE_TEST_WAYLAND_DROP_APP}" --source $<TARGET_FILE:portal_drag_source>
    --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${artifacts}" ${sdk_args})
set_tests_properties(portal_wayland_drop_v1 PROPERTIES LABELS "integration;private-wayland;installation" TIMEOUT 145)
