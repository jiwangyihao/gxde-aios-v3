pkg_check_modules(GXDE_COMPUTER_X11_XCB REQUIRED IMPORTED_TARGET GLOBAL xcb xcb-shm xcb-xtest xcb-randr xcb-res xcb-shape xkbcommon xkbcommon-x11 icu-uc)

target_sources(gxde_computer PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/x11_channel.cpp)
target_link_libraries(gxde_computer PRIVATE PkgConfig::GXDE_COMPUTER_X11_XCB)

if(GXDE_BUILD_TESTS)
    pkg_check_modules(GXDE_X11_TEST REQUIRED IMPORTED_TARGET GLOBAL x11 xtst xrandr)
    gxde_add_test(gxde_x11_native_tests gxde_computer tests/x11_channel_test.cpp)
    target_link_libraries(gxde_x11_native_tests PRIVATE PkgConfig::GXDE_X11_TEST)
endif()
