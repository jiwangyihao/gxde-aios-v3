# wlr-protocols b010a03648b88d143236de193bddbfea0c08bc84, unstable/wlr-virtual-pointer-unstable-v1.xml.
# Supply the locked XML locally; no configure-time downloads.
set(F132_POINTER_XML "" CACHE FILEPATH "Pinned wlr-virtual-pointer-unstable-v1.xml")
if(NOT EXISTS "${F132_POINTER_XML}")
    message(FATAL_ERROR "Set F132_POINTER_XML to the locked wlr-protocols XML")
endif()
file(SHA256 "${F132_POINTER_XML}" pointer_hash)
if(NOT pointer_hash STREQUAL "3ff6d540be0bc5228195bf072bde42117ea17945a5c2061add5d3cf97d6bb524")
    message(FATAL_ERROR "Unexpected virtual pointer protocol hash")
endif()
find_package(PkgConfig REQUIRED)
pkg_check_modules(F132_WL REQUIRED IMPORTED_TARGET wayland-client)
find_program(F132_SCANNER wayland-scanner REQUIRED)
set(header "${CMAKE_CURRENT_BINARY_DIR}/f132-pointer-client.h")
set(protocol "${CMAKE_CURRENT_BINARY_DIR}/f132-pointer.c")
add_custom_command(OUTPUT "${header}" "${protocol}"
    COMMAND "${F132_SCANNER}" client-header "${F132_POINTER_XML}" "${header}"
    COMMAND "${F132_SCANNER}" private-code "${F132_POINTER_XML}" "${protocol}"
    DEPENDS "${F132_POINTER_XML}" VERBATIM)
add_executable(f132_pointer "${CMAKE_CURRENT_LIST_DIR}/pointer.c" "${protocol}" "${header}")
target_include_directories(f132_pointer PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
target_link_libraries(f132_pointer PRIVATE PkgConfig::F132_WL)
