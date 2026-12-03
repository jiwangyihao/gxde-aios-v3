set(GXDE_DSH_RUNTIME_DIR "" CACHE PATH "Prepared, relocatable GXDE DSH runtime payload; empty keeps developer launch behavior")
set(GXDE_DSH_MANAGED_RUNTIME OFF)
set(GXDE_DSH_RUNTIME_RELATIVE_DIR "")
if(GXDE_DSH_RUNTIME_DIR)
    if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
        message(FATAL_ERROR "GXDE_DSH_RUNTIME_DIR currently supports native Linux desktop installations only")
    endif()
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
    get_filename_component(GXDE_DSH_RUNTIME_DIR "${GXDE_DSH_RUNTIME_DIR}" ABSOLUTE BASE_DIR "${CMAKE_CURRENT_SOURCE_DIR}")
    if(NOT IS_DIRECTORY "${GXDE_DSH_RUNTIME_DIR}"
        OR NOT EXISTS "${GXDE_DSH_RUNTIME_DIR}/gxde-host-runtime.json"
        OR IS_DIRECTORY "${GXDE_DSH_RUNTIME_DIR}/gxde-host-runtime.json")
        message(FATAL_ERROR "GXDE_DSH_RUNTIME_DIR must contain a prepared gxde-host-runtime.json payload")
    endif()
    set(GXDE_DSH_MANAGED_RUNTIME ON)
    set(runtime_destination "${CMAKE_INSTALL_LIBEXECDIR}/gxde-aios/host")
    file(RELATIVE_PATH GXDE_DSH_RUNTIME_RELATIVE_DIR
        "/${CMAKE_INSTALL_BINDIR}" "/${runtime_destination}")
    install(DIRECTORY "${GXDE_DSH_RUNTIME_DIR}/"
        DESTINATION "${runtime_destination}" USE_SOURCE_PERMISSIONS COMPONENT Desktop)
endif()

# Only the relative installed location is compiled in, never the preparation
# directory, configure-time prefix, or DESTDIR. QProcess runs Node + JS directly.
string(REPLACE "\\" "\\\\" GXDE_DSH_RUNTIME_RELATIVE_DIR_CPP "${GXDE_DSH_RUNTIME_RELATIVE_DIR}")
string(REPLACE "\"" "\\\"" GXDE_DSH_RUNTIME_RELATIVE_DIR_CPP "${GXDE_DSH_RUNTIME_RELATIVE_DIR_CPP}")
configure_file("${CMAKE_CURRENT_LIST_DIR}/ManagedHostRuntime.h.in"
    "${CMAKE_CURRENT_BINARY_DIR}/ManagedHostRuntime.h" @ONLY)
target_include_directories(gxde_desktop_core PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
