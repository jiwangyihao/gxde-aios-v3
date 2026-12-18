set(GXDE_DSH_RUNTIME_DIR "" CACHE PATH "Prepared, relocatable GXDE DSH runtime payload; empty keeps developer launch behavior")
set(GXDE_DSH_MANAGED_RUNTIME OFF)
set(GXDE_DSH_RUNTIME_RELATIVE_DIR "")
set(GXDE_DSH_RUNTIME_PLATFORM "")
if(CMAKE_SYSTEM_NAME STREQUAL "Darwin")
    set(GXDE_DSH_RUNTIME_PLATFORM "darwin")
elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    set(GXDE_DSH_RUNTIME_PLATFORM "linux")
elseif(WIN32)
    set(GXDE_DSH_RUNTIME_PLATFORM "win32")
endif()
if(GXDE_DSH_RUNTIME_DIR)
    if(NOT GXDE_DSH_RUNTIME_PLATFORM)
        message(FATAL_ERROR "No managed desktop Host for ${CMAKE_SYSTEM_NAME}")
    endif()
    if(GXDE_DSH_RUNTIME_PLATFORM STREQUAL "darwin")
        # Use the requested target or the compiler's identified default, never the host CPU.
        set(_gxde_runtime_architectures "${CMAKE_OSX_ARCHITECTURES}")
        if("${_gxde_runtime_architectures}" STREQUAL "")
            set(_gxde_runtime_architectures "${CMAKE_CXX_COMPILER_ARCHITECTURE_ID}")
            if(CMAKE_CXX_COMPILER_TARGET)
                if(CMAKE_CXX_COMPILER_TARGET MATCHES "^(arm64|aarch64)-apple-(darwin|macos)")
                    list(APPEND _gxde_runtime_architectures arm64)
                else()
                    list(APPEND _gxde_runtime_architectures "${CMAKE_CXX_COMPILER_TARGET}")
                endif()
            endif()
            list(REMOVE_DUPLICATES _gxde_runtime_architectures)
        endif()
        if(NOT "${_gxde_runtime_architectures}" STREQUAL "arm64")
            message(FATAL_ERROR
                "Managed macOS installations require a single arm64 target; "
                "set CMAKE_OSX_ARCHITECTURES=arm64 explicitly when the compiler target is unknown or incompatible")
        endif()
        set(runtime_destination "gxde-aios-desktop.app/Contents/Resources/gxde-aios/host")
        set(GXDE_DSH_RUNTIME_RELATIVE_DIR "../Resources/gxde-aios/host")
    elseif(WIN32)
        if(NOT CMAKE_SIZEOF_VOID_P EQUAL 8 OR NOT CMAKE_SYSTEM_PROCESSOR MATCHES "^(AMD64|amd64|x86_64|x64)$"
           OR NOT CMAKE_INSTALL_BINDIR STREQUAL "bin")
            message(FATAL_ERROR "The managed Windows Host requires x64 and the relocatable bin/ layout")
        endif()
        set(runtime_destination "host")
        set(GXDE_DSH_RUNTIME_RELATIVE_DIR "../host")
    else()
        # Absolute GNU install directories defeat --prefix and relocation. Relative
        # directories may be customized, but must remain within the install prefix.
        foreach(directory CMAKE_INSTALL_BINDIR CMAKE_INSTALL_LIBEXECDIR)
            if("${${directory}}" STREQUAL "" OR IS_ABSOLUTE "${${directory}}")
                message(FATAL_ERROR "Managed host installations require a relative ${directory}")
            endif()
            cmake_path(NORMAL_PATH ${directory} OUTPUT_VARIABLE normalized_directory)
            if(normalized_directory MATCHES "^\\.\\.(/|$)")
                message(FATAL_ERROR "${directory} must remain inside the installation prefix")
            endif()
        endforeach()
        set(runtime_destination "${CMAKE_INSTALL_LIBEXECDIR}/gxde-aios/host")
        file(RELATIVE_PATH GXDE_DSH_RUNTIME_RELATIVE_DIR
            "/${CMAKE_INSTALL_BINDIR}" "/${runtime_destination}")
    endif()
    get_filename_component(GXDE_DSH_RUNTIME_DIR "${GXDE_DSH_RUNTIME_DIR}" ABSOLUTE BASE_DIR "${CMAKE_CURRENT_SOURCE_DIR}")
    if(NOT IS_DIRECTORY "${GXDE_DSH_RUNTIME_DIR}"
        OR NOT EXISTS "${GXDE_DSH_RUNTIME_DIR}/gxde-host-runtime.json"
        OR IS_DIRECTORY "${GXDE_DSH_RUNTIME_DIR}/gxde-host-runtime.json")
        message(FATAL_ERROR "GXDE_DSH_RUNTIME_DIR must contain a prepared gxde-host-runtime.json payload")
    endif()
    if(WIN32)
        file(READ "${GXDE_DSH_RUNTIME_DIR}/gxde-host-runtime.json" _gxde_windows_host)
        string(JSON _platform GET "${_gxde_windows_host}" platform)
        string(JSON _arch GET "${_gxde_windows_host}" arch)
        if(NOT _platform STREQUAL "win32" OR NOT _arch STREQUAL "x64")
            message(FATAL_ERROR "Expected a native Windows x64 Host")
        endif()
    endif()
    if(GXDE_DSH_RUNTIME_PLATFORM STREQUAL "darwin")
        # Run only our static checker with a build-host interpreter, never the payload's Node.
        find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
        execute_process(COMMAND "${Python3_EXECUTABLE}" -E -s -B
            "${CMAKE_CURRENT_LIST_DIR}/../packaging/macos/check_host.py"
            "${GXDE_DSH_RUNTIME_DIR}"
            RESULT_VARIABLE _gxde_host_check ERROR_VARIABLE _gxde_host_error)
        if(NOT _gxde_host_check STREQUAL "0")
            message(FATAL_ERROR "Managed macOS host rejected for ${_gxde_runtime_architectures}: ${_gxde_host_error}")
        endif()
    elseif(EXISTS "${GXDE_DSH_RUNTIME_DIR}/scripts/start-cli.mjs" OR
           EXISTS "${GXDE_DSH_RUNTIME_DIR}/node_modules/@deepseek-harness-tui/dsh-tui")
        # Never run an executable from the supplied payload at configure time.
        find_program(GXDE_BUILD_NODE NAMES node nodejs REQUIRED NO_CMAKE_FIND_ROOT_PATH)
        set(_gxde_terminal_gate "${CMAKE_CURRENT_LIST_DIR}/../../gxde-aios-plugins/scripts/terminal-release.mjs")
        execute_process(COMMAND "${GXDE_BUILD_NODE}" "${_gxde_terminal_gate}" --verify "${GXDE_DSH_RUNTIME_DIR}"
            RESULT_VARIABLE _gxde_terminal_result ERROR_VARIABLE _gxde_terminal_error)
        if(NOT _gxde_terminal_result STREQUAL "0")
            message(FATAL_ERROR "Managed terminal rejected: ${_gxde_terminal_error}")
        endif()
        # The prefix may be installed well after configuration, from a different build directory.
        install(CODE "execute_process(COMMAND \"${GXDE_BUILD_NODE}\" \"${_gxde_terminal_gate}\"
            --verify \"${GXDE_DSH_RUNTIME_DIR}\" COMMAND_ERROR_IS_FATAL ANY)" COMPONENT Desktop)
    endif()
    set(GXDE_DSH_MANAGED_RUNTIME ON)
    install(DIRECTORY "${GXDE_DSH_RUNTIME_DIR}/"
        DESTINATION "${runtime_destination}" USE_SOURCE_PERMISSIONS COMPONENT Desktop)
    if(GXDE_DSH_RUNTIME_PLATFORM STREQUAL "linux" AND EXISTS "${GXDE_DSH_RUNTIME_DIR}/scripts/start-cli.mjs")
        configure_file("${CMAKE_CURRENT_LIST_DIR}/gxde-aios-cli.in"
            "${CMAKE_CURRENT_BINARY_DIR}/gxde-aios-cli" @ONLY)
        install(PROGRAMS "${CMAKE_CURRENT_BINARY_DIR}/gxde-aios-cli"
            DESTINATION "${CMAKE_INSTALL_BINDIR}" COMPONENT Desktop)
    endif()
endif()

# Only the relative installed location is compiled in, never the preparation
# directory, configure-time prefix, or DESTDIR. QProcess runs Node + JS directly.
string(REPLACE "\\" "\\\\" GXDE_DSH_RUNTIME_RELATIVE_DIR_CPP "${GXDE_DSH_RUNTIME_RELATIVE_DIR}")
string(REPLACE "\"" "\\\"" GXDE_DSH_RUNTIME_RELATIVE_DIR_CPP "${GXDE_DSH_RUNTIME_RELATIVE_DIR_CPP}")
configure_file("${CMAKE_CURRENT_LIST_DIR}/ManagedHostRuntime.h.in"
    "${CMAKE_CURRENT_BINARY_DIR}/ManagedHostRuntime.h" @ONLY)
target_include_directories(gxde_desktop_core PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
