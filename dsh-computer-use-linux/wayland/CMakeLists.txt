pkg_check_modules(GXDE_PIPEWIRE REQUIRED IMPORTED_TARGET GLOBAL libpipewire-0.3>=0.3.65)

target_sources(gxde_computer PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/portal_session.cpp
    ${CMAKE_CURRENT_SOURCE_DIR}/portal_session.h
    ${CMAKE_CURRENT_SOURCE_DIR}/pipewire_capture.cpp
    ${CMAKE_CURRENT_SOURCE_DIR}/pipewire_capture.h
    ${CMAKE_CURRENT_SOURCE_DIR}/wayland_channel.cpp)
target_link_libraries(gxde_computer PRIVATE Qt6::DBus PkgConfig::GXDE_PIPEWIRE)

if(GXDE_BUILD_TESTS)
    gxde_add_test(gxde_wayland_portal_test gxde_computer
        tests/wayland_portal_test.cpp)
    target_include_directories(gxde_wayland_portal_test PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/..)
    target_link_libraries(gxde_wayland_portal_test PRIVATE Qt6::DBus PkgConfig::GXDE_PIPEWIRE)
    foreach(tool pipewire pw-dump pw-link)
        find_program(GXDE_TEST_${tool} ${tool} REQUIRED)
    endforeach()
    gxde_add_test(gxde_pipewire_frames gxde_computer tests/pipewire_frames.cpp)
    target_include_directories(gxde_pipewire_frames PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
    target_link_libraries(gxde_pipewire_frames PRIVATE Qt6::DBus PkgConfig::GXDE_PIPEWIRE)
    target_compile_definitions(gxde_pipewire_frames PRIVATE GXDE_PW_CONF="${CMAKE_CURRENT_SOURCE_DIR}/tests/synthetic.conf")
endif()
