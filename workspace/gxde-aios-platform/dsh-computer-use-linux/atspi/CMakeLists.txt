target_sources(gxde_computer PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/atspi_channel.cpp)
target_link_libraries(gxde_computer PRIVATE Qt6::DBus)

if(GXDE_BUILD_TESTS)
    find_program(GXDE_ATSPI_DBUS_DAEMON dbus-daemon REQUIRED)
    gxde_add_test(gxde_atspi_transport gxde_computer
        ${CMAKE_CURRENT_SOURCE_DIR}/atspi_transport_test.cpp)
    target_link_libraries(gxde_atspi_transport PRIVATE Qt6::DBus)
    target_compile_definitions(gxde_atspi_transport PRIVATE
        GXDE_ATSPI_DBUS_DAEMON="${GXDE_ATSPI_DBUS_DAEMON}")
endif()
