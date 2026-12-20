cmake_minimum_required(VERSION 3.21)

find_package(Qt6 REQUIRED COMPONENTS DBus)
find_package(PkgConfig REQUIRED)
pkg_check_modules(GXDE_PORTAL_XCB REQUIRED IMPORTED_TARGET GLOBAL xcb xcb-xfixes)
target_sources(gxde_portal PRIVATE portal.cpp x11.cpp native.h window_grid_session.cpp)
target_link_libraries(gxde_portal PRIVATE Qt6::DBus PkgConfig::GXDE_PORTAL_XCB PkgConfig::GXDE_EFFECTS_GIO)
target_include_directories(gxde_portal PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
# Concrete optional consumers of the frozen v1 interface, not another copy of portal.h.
install(FILES "${CMAKE_CURRENT_SOURCE_DIR}/../include/gxde_portal/window_grid_session.h"
              "${CMAKE_CURRENT_SOURCE_DIR}/../include/gxde_portal/drag_popup.h"
              "${CMAKE_CURRENT_SOURCE_DIR}/../include/gxde_portal/foreground_fullscreen.h"
              "${CMAKE_CURRENT_SOURCE_DIR}/../include/gxde_portal/native_window_grid.h"
        DESTINATION "${CMAKE_INSTALL_INCLUDEDIR}/gxde_portal")

pkg_check_modules(GXDE_PORTAL_WAYLAND QUIET IMPORTED_TARGET GLOBAL wayland-client)
find_program(GXDE_PORTAL_WAYLAND_SCANNER wayland-scanner)
if(GXDE_PORTAL_WAYLAND_FOUND AND GXDE_PORTAL_WAYLAND_SCANNER)
    enable_language(C)
    set(portal_protocols
        gxde-drop-focus-v1
        wlr-foreign-toplevel-management-unstable-v1
        treeland-dde-shell-v1)
    foreach(protocol IN LISTS portal_protocols)
        set(xml "${CMAKE_CURRENT_SOURCE_DIR}/protocols/${protocol}.xml")
        set(header "${CMAKE_CURRENT_BINARY_DIR}/${protocol}-client-protocol.h")
        set(code "${CMAKE_CURRENT_BINARY_DIR}/${protocol}-protocol.c")
        add_custom_command(OUTPUT "${header}" "${code}"
            COMMAND "${GXDE_PORTAL_WAYLAND_SCANNER}" client-header "${xml}" "${header}"
            COMMAND "${GXDE_PORTAL_WAYLAND_SCANNER}" private-code "${xml}" "${code}"
            DEPENDS "${xml}" VERBATIM)
        target_sources(gxde_portal PRIVATE "${header}" "${code}")
        list(APPEND portal_generated "${header}" "${code}")
    endforeach()
    add_custom_target(gxde_portal_protocols DEPENDS ${portal_generated})
    add_dependencies(gxde_portal gxde_portal_protocols)
    target_sources(gxde_portal PRIVATE wayland.cpp)
    target_include_directories(gxde_portal PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
    target_link_libraries(gxde_portal PRIVATE PkgConfig::GXDE_PORTAL_WAYLAND)
    target_compile_definitions(gxde_portal PRIVATE GXDE_PORTAL_WAYLAND=1)

    # 6.3 supports per-window shell integration; never select a process-wide shell.
    find_package(LayerShellQt 6.3 QUIET)
    if(TARGET LayerShellQt::Interface)
        set_property(TARGET LayerShellQt::Interface PROPERTY IMPORTED_GLOBAL TRUE)
        target_link_libraries(gxde_portal PRIVATE LayerShellQt::Interface)
        target_compile_definitions(gxde_portal PRIVATE GXDE_PORTAL_LAYERSHELL=1)
        if(LayerShellQt_VERSION VERSION_GREATER_EQUAL 6.6)
            # Window::setActivateOnShow(false) is needed even for on-demand keyboard input.
            target_compile_definitions(gxde_portal PRIVATE GXDE_PORTAL_PASSIVE_MAP=1)
        endif()
    else()
        message(STATUS "GXDE portal: Wayland overlays unavailable (LayerShellQt >= 6.3 not found)")
    endif()
else()
    message(STATUS "GXDE portal: native Wayland fallback unavailable (wayland-client/wayland-scanner missing)")
endif()

if(GXDE_BUILD_TESTS)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    add_executable(gxde_daemon_services_test tests/daemon_services_test.cpp)
    target_link_libraries(gxde_daemon_services_test PRIVATE GXDE::Portal Qt6::DBus Qt6::Test)
    foreach(scenario IN ITEMS absence activatable ownership query_failure disconnected)
        add_test(NAME gxde_daemon_services_${scenario}
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/daemon_services_bus.py"
                $<TARGET_FILE:gxde_daemon_services_test> ${scenario})
        set_tests_properties(gxde_daemon_services_${scenario} PROPERTIES TIMEOUT 20)
    endforeach()

    gxde_add_test(gxde_portal_linux_test gxde_portal tests/portal_test.cpp)
    target_link_libraries(gxde_portal_linux_test PRIVATE Qt6::DBus PkgConfig::GXDE_PORTAL_XCB)
    if(TARGET LayerShellQt::Interface AND GXDE_PORTAL_WAYLAND_FOUND AND GXDE_PORTAL_WAYLAND_SCANNER)
        find_package(Qt6 REQUIRED COMPONENTS WaylandCompositor)
        pkg_check_modules(GXDE_PORTAL_WAYLAND_SERVER REQUIRED IMPORTED_TARGET GLOBAL wayland-server)
        gxde_add_test(gxde_portal_wayland_grant_test gxde_portal tests/wayland_grant_test.cpp)
        target_link_libraries(gxde_portal_wayland_grant_test PRIVATE Qt6::WaylandCompositor LayerShellQt::Interface
            PkgConfig::GXDE_PORTAL_WAYLAND PkgConfig::GXDE_PORTAL_WAYLAND_SERVER)
    endif()
endif()
