cmake_minimum_required(VERSION 3.21)
project(GX7InstalledConsumer VERSION 1.0 LANGUAGES CXX)

# Deliberately no GXTK7 package, headers, source tree, or backing-library link.
find_package(Qt6 6.10 REQUIRED COMPONENTS Core Gui Qml Quick QuickControls2 Test)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

qt_add_executable(gx7-installed-consumer
    main.cpp
    inventory.cpp
    exercise.cpp
    checks.h
)
target_link_libraries(gx7-installed-consumer PRIVATE
    Qt6::Core Qt6::Gui Qt6::Qml Qt6::Quick Qt6::QuickControls2 Qt6::Test
    ${CMAKE_DL_LIBS}
)
qt_add_resources(gx7-installed-consumer consumer-fixtures
    PREFIX /gx7/tests
    FILES Consumer.qml upstream-inventory.json
)

set(GX7_QML_ROOT "$ENV{GX7_QML_ROOT}" CACHE PATH
    "Installed import root containing QtQuick/Controls/Gxde/qmldir")
set(GX7_EVIDENCE_DIR "" CACHE PATH "Optional directory for JSON and PNG evidence")
include(CTest)
if(BUILD_TESTING AND GX7_QML_ROOT)
    if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
        find_program(GX7_BASH bash REQUIRED)
        set(consumer_launcher "${GX7_BASH}" "${CMAKE_CURRENT_SOURCE_DIR}/run-private-linux.sh")
    else()
        set(consumer_launcher)
    endif()
    foreach(mode IN ITEMS inventory exercise)
        set(evidence_args)
        if(GX7_EVIDENCE_DIR)
            file(MAKE_DIRECTORY "${GX7_EVIDENCE_DIR}")
            list(APPEND evidence_args --evidence "${GX7_EVIDENCE_DIR}/${mode}.json")
        endif()
        add_test(NAME gx7-installed-${mode}
            COMMAND ${consumer_launcher} $<TARGET_FILE:gx7-installed-consumer>
                --qml-root "${GX7_QML_ROOT}" --mode ${mode} ${evidence_args})
        set_tests_properties(gx7-installed-${mode} PROPERTIES TIMEOUT 90 LABELS installed-plugin)
    endforeach()
elseif(BUILD_TESTING)
    message(STATUS "Set GX7_QML_ROOT to register installed-plugin CTest cases; the CLI also accepts --qml-root.")
endif()
