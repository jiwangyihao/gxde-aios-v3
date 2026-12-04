cmake_minimum_required(VERSION 3.22)
project(gxde_d_frame_native LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
set(GXDE_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(GXDE_BUILD_COMPUTER_USE OFF CACHE BOOL "" FORCE)
get_filename_component(GXDE_PLATFORM_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
find_package(Qt6 6.8 REQUIRED COMPONENTS Core Gui)
# The normal production target compiles decoration_scheme.cpp; no test substitute.
add_subdirectory("${GXDE_PLATFORM_SOURCE_DIR}" platform EXCLUDE_FROM_ALL)
add_executable(d_frame_client client.cpp)
target_link_libraries(d_frame_client PRIVATE GXDE::WindowEffects Qt6::Gui)
file(GENERATE OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/d-frame-linkage.txt"
    CONTENT "client=$<TARGET_FILE:d_frame_client>\nWindowEffects=$<TARGET_FILE:gxde_window_effects>\nsource=${GXDE_PLATFORM_SOURCE_DIR}\n")
# Intentionally not registered with the shared build or CTest. See session.py --help.
