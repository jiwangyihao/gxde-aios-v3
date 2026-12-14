cmake_minimum_required(VERSION 3.22)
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
qt_add_resources(gx7-installed-consumer appearance
    PREFIX /gx7 BASE "${CMAKE_CURRENT_SOURCE_DIR}/.." FILES ../window/AppearanceWindow.qml)

if(CMAKE_SYSTEM_NAME STREQUAL "Darwin")
    set_target_properties(gx7-installed-consumer PROPERTIES
        MACOSX_BUNDLE TRUE
        MACOSX_BUNDLE_GUI_IDENTIFIER "org.gxde.gx7-installed-consumer")
    set_property(TARGET gx7-installed-consumer APPEND PROPERTY
        INSTALL_RPATH "@executable_path/../Frameworks")
    # This installs the real Qt consumer, not Qt or the SDK. A developer kit
    # may supply CMAKE_INSTALL_RPATH; self-contained deployment is separate.
    install(TARGETS gx7-installed-consumer BUNDLE DESTINATION .)
endif()

set(GX7_QML_ROOT "$ENV{GX7_QML_ROOT}" CACHE PATH
    "Installed import root containing QtQuick/Controls/Gxde/qmldir")
set(GX7_EVIDENCE_DIR "" CACHE PATH "Optional directory for JSON and PNG evidence")
include(CTest)
if(BUILD_TESTING AND WIN32)
    add_executable(gx7-win32-frame-edges ../win32/tests/frame_edges.cpp)
    add_executable(gx7-win32-frame-probe ../win32/tests/native_frame_probe.cpp)
    target_compile_definitions(gx7-win32-frame-probe PRIVATE NOMINMAX WINVER=0x0A00 _WIN32_WINNT=0x0A00)
    target_link_libraries(gx7-win32-frame-probe PRIVATE Qt6::Quick Qt6::QuickControls2 Qt6::Test user32)
    qt_add_resources(gx7-win32-frame-probe frame-fixture PREFIX /gx7/tests FILES Consumer.qml)
    if(NOT CMAKE_CROSSCOMPILING)
        add_test(NAME gx7-win32-frame-edges COMMAND gx7-win32-frame-edges)
    endif()
    # The native HWND probe is opt-in: it shows and maximizes only its own window.
endif()
if(BUILD_TESTING AND GX7_QML_ROOT)
    # Inspect the installed artifact even for a foreign target; never execute
    # target code to decide its platform or CPU.
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    include("${CMAKE_CURRENT_SOURCE_DIR}/../target-architectures.cmake")
    if(APPLE)
        set(target_platform macos)
    else()
        string(TOLOWER "${CMAKE_SYSTEM_NAME}" target_platform)
    endif()
    set(arch_args)
    foreach(arch IN LISTS GX7_TARGET_ARCHITECTURES)
        list(APPEND arch_args --arch "${arch}")
    endforeach()
    set(artifact_evidence)
    if(GX7_EVIDENCE_DIR)
        list(APPEND artifact_evidence --evidence "${GX7_EVIDENCE_DIR}/installed-artifacts.json")
    endif()
    add_test(NAME gx7-installed-artifacts
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/inspect-installed.py"
            --qml-root "${GX7_QML_ROOT}" --qt-version "${Qt6_VERSION}" --platform "${target_platform}"
            ${arch_args} ${artifact_evidence})
    set_tests_properties(gx7-installed-artifacts PROPERTIES LABELS sdk-inspection FIXTURES_SETUP gx7-images)
    if(CMAKE_CROSSCOMPILING)
        message(STATUS "Cross-built consumer: runtime tests require the target OS; only file inspection is registered")
        return()
    endif()
    if(WIN32)
        # The QML plugin is not next to the backing/Bernese DLLs. Resolve the
        # installed roles, including a non-default CMAKE_INSTALL_BINDIR.
        file(REAL_PATH "${GX7_QML_ROOT}/.." sdk_prefix)
        set(layout_file "${sdk_prefix}/share/gxde-gxtk7-cross/layout.json")
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${layout_file}")
        file(READ "${layout_file}" layout)
        string(JSON count LENGTH "${layout}" files)
        math(EXPR last "${count} - 1")
        set(runtime_dirs "$<TARGET_FILE_DIR:Qt6::Core>")
        foreach(index RANGE 0 ${last})
            string(JSON role GET "${layout}" files ${index} role)
            if(role STREQUAL "backing" OR role STREQUAL "bernese")
                string(JSON path GET "${layout}" files ${index} path)
                file(REAL_PATH "${sdk_prefix}/${path}" image)
                cmake_path(IS_PREFIX sdk_prefix "${image}" NORMALIZE local_image)
                if(NOT local_image)
                    message(FATAL_ERROR "Installed ${role} is outside the SDK: ${image}")
                endif()
                cmake_path(GET image PARENT_PATH dir)
                list(APPEND runtime_dirs "${dir}")
            endif()
        endforeach()
        list(REMOVE_DUPLICATES runtime_dirs)
        list(TRANSFORM runtime_dirs PREPEND "PATH=path_list_prepend:")
    endif()
    if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
        find_program(GX7_BASH bash REQUIRED)
        set(consumer_launcher "${GX7_BASH}" "${CMAKE_CURRENT_SOURCE_DIR}/run-private-linux.sh")
        option(GX7_TEST_WAYLAND_BLUR "Test inside a private Wayland session with KWin blur" OFF)
        if(GX7_TEST_WAYLAND_BLUR)
            find_package(Qt6 REQUIRED COMPONENTS WaylandClientPrivate)
            add_executable(gx7-wayland-blur wayland_blur.cpp)
            target_link_libraries(gx7-wayland-blur PRIVATE Qt6::Quick Qt6::QuickControls2 Qt6::WaylandClientPrivate Qt6::Test)
            qt_add_resources(gx7-wayland-blur appearance
                PREFIX /gx7 BASE "${CMAKE_CURRENT_SOURCE_DIR}/.." FILES ../window/AppearanceWindow.qml)
            add_test(NAME gx7-wayland-blur COMMAND gx7-wayland-blur)
            set_tests_properties(gx7-wayland-blur PROPERTIES FIXTURES_REQUIRED gx7-images TIMEOUT 30
                ENVIRONMENT "GX7_QML_ROOT=${GX7_QML_ROOT};QT_QPA_PLATFORM=wayland;QSG_RENDER_LOOP=basic")
        endif()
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
        set_tests_properties(gx7-installed-${mode} PROPERTIES TIMEOUT 90 LABELS installed-plugin
            FIXTURES_REQUIRED gx7-images)
        if(WIN32)
            set_property(TEST gx7-installed-${mode} PROPERTY ENVIRONMENT_MODIFICATION "${runtime_dirs}")
        endif()
    endforeach()
elseif(BUILD_TESTING)
    message(STATUS "Set GX7_QML_ROOT to register installed-image and runtime checks")
endif()
