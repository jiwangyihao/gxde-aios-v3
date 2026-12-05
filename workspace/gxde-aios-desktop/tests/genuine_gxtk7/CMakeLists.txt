cmake_minimum_required(VERSION 3.22)
project(genuine_gxtk7_probe LANGUAGES CXX)

if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "This native X11 probe is for Linux")
endif()
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
find_package(Qt6 6.8 REQUIRED COMPONENTS Core Gui Qml Quick QuickControls2)
find_package(GxdeBerneseQt6 0.1.1 REQUIRED CONFIG)

# Deliberately do not link GXTK7: its installed qmldir and plugin must load it.
qt_add_executable(genuine-gxtk7-probe main.cpp)
qt_add_resources(genuine-gxtk7-probe probe_qml PREFIX "/probe" FILES Probe.qml)
target_link_libraries(genuine-gxtk7-probe PRIVATE
    Qt6::Core Qt6::Gui Qt6::Qml Qt6::Quick Qt6::QuickControls2 GxdeBernese::Qt6)

include(CTest)
if(BUILD_TESTING)
    find_package(Qt6 6.8 REQUIRED COMPONENTS Test)
    qt_add_executable(tst_combobox_accessibility tst_combobox_accessibility.cpp)
    target_link_libraries(tst_combobox_accessibility PRIVATE Qt6::Quick Qt6::QuickControls2 Qt6::Test)
    add_test(NAME combobox_option_accessibility COMMAND tst_combobox_accessibility)
endif()
