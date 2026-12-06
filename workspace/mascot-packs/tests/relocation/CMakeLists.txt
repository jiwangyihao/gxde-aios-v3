cmake_minimum_required(VERSION 3.22)
project(mascot_layout_witness LANGUAGES CXX)
include(GNUInstallDirs)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
get_filename_component(pack "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
set(src "${pack}/../gxde-aios-desktop/src")

# Exercise the component as a Desktop subproject, without needing a target SDK or building the UI.
if(DEFINED STAGE_LAYOUT)
    add_library(gxde_desktop_core STATIC "${src}/extensions/ExtensionHost.cpp")
    set(CMAKE_SYSTEM_NAME "${STAGE_LAYOUT}")
    add_subdirectory("${pack}" mascot-packs)
    return()
endif()

find_package(Qt6 REQUIRED COMPONENTS Core Gui Network WebSockets)
set(CMAKE_AUTOMOC ON)
file(READ "${pack}/../contracts/ui/slots.json" GXDE_SLOT_POLICY_JSON)
configure_file("${src}/extensions/FrozenSlots.h.in" FrozenSlots.h @ONLY)
add_library(witness_support STATIC
    "${src}/extensions/MascotPacks.cpp" "${src}/extensions/KitDocument.cpp"
    "${src}/platform/DesktopDataPaths.cpp"
    "${src}/net/DshTransport.cpp" "${src}/input/SelectedFilePolicy.cpp")
target_include_directories(witness_support PUBLIC "${src}" "${CMAKE_CURRENT_BINARY_DIR}")
target_link_libraries(witness_support PUBLIC Qt6::Core Qt6::Gui Qt6::Network Qt6::WebSockets)

# The Qt code runs on the build host; only the installed directory contract varies.
include("${pack}/InstallLayout.cmake")
foreach(system IN ITEMS Windows Darwin Linux)
    set(target "probe-${system}")
    add_executable(${target} read_installed.cpp "${src}/extensions/ExtensionHost.cpp")
    target_link_libraries(${target} PRIVATE witness_support)
    gxde_mascot_layout("${system}" ${target} data_dir)
endforeach()
