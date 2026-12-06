cmake_minimum_required(VERSION 3.22)

# Usable independently: building an artwork-only package does not require Qt or a compiler.
if(CMAKE_CURRENT_SOURCE_DIR STREQUAL CMAKE_SOURCE_DIR)
    project(gxde-aios-mascot-sparky VERSION 0.1.0 LANGUAGES NONE)
    set(CMAKE_INSTALL_DATADIR "share" CACHE PATH "Read-only architecture-independent data")
endif()

include("${CMAKE_CURRENT_SOURCE_DIR}/InstallLayout.cmake")
gxde_mascot_layout("${CMAKE_SYSTEM_NAME}" gxde_desktop_core data_dir)
set(pack spark.sparky)
set(pack_dir "${data_dir}/mascots/${pack}")
install(SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/CheckRelease.cmake" COMPONENT MascotSparky)
install(FILES "${pack}/mascot.json" DESTINATION "${pack_dir}" COMPONENT MascotSparky)
foreach(dir IN ITEMS art originals)
    install(FILES "${pack}/${dir}/figure.png" "${pack}/${dir}/figure-dark.png"
            DESTINATION "${pack_dir}/${dir}" COMPONENT MascotSparky)
endforeach()
install(FILES "${pack}/licenses/ATTRIBUTION.txt"
        DESTINATION "${pack_dir}/licenses" COMPONENT MascotSparky)
# Host-side trust pins are never read from the untrusted mascot.json itself.
install(FILES "${pack}.approval.json" DESTINATION "${data_dir}/mascot-approvals"
        RENAME "${pack}.json" COMPONENT MascotSparky)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    install(FILES "${pack}/licenses/ATTRIBUTION.txt"
            DESTINATION "${CMAKE_INSTALL_DATADIR}/doc/gxde-aios-mascot-sparky"
            RENAME copyright COMPONENT MascotSparky)
endif()

if(CMAKE_CURRENT_SOURCE_DIR STREQUAL CMAKE_SOURCE_DIR)
    set(CPACK_PACKAGE_DESCRIPTION_SUMMARY "Sparky light and dark artwork for GXDE AIOS")
    if(CMAKE_SYSTEM_NAME STREQUAL "Windows" OR CMAKE_SYSTEM_NAME STREQUAL "Darwin")
        # Extract into the portable EXE directory or the .app itself, with no wrapper.
        set(CPACK_GENERATOR ZIP)
        set(CPACK_SYSTEM_NAME "${CMAKE_SYSTEM_NAME}")
        set(CPACK_PACKAGING_INSTALL_PREFIX "/")
        set(CPACK_INCLUDE_TOPLEVEL_DIRECTORY OFF)
    else()
        set(CPACK_DEBIAN_PACKAGE_MAINTAINER "Local Build <local-build@example.invalid>")
        set(CPACK_DEBIAN_PACKAGE_ARCHITECTURE all)
        set(CPACK_DEBIAN_PACKAGE_SECTION graphics)
        set(CPACK_DEBIAN_FILE_NAME DEB-DEFAULT)
        set(CPACK_PACKAGING_INSTALL_PREFIX "/usr")
        set(CPACK_GENERATOR DEB)
    endif()
    include(CPack)
endif()
