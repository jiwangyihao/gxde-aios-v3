# SPDX-License-Identifier: GPL-3.0-or-later
# The SDK and its independent consumer use their own compiler configuration,
# not the architecture of the host Python/CMake process.
if(APPLE)
    # Never infer an Apple target from the build host or a universal Qt kit.
    if(NOT "${CMAKE_OSX_ARCHITECTURES}" MATCHES "^(arm64|x86_64|arm64;x86_64|x86_64;arm64)$")
        message(FATAL_ERROR "Set CMAKE_OSX_ARCHITECTURES to arm64, x86_64, or both exactly once; got '${CMAKE_OSX_ARCHITECTURES}'")
    endif()
    set(GX7_TARGET_ARCHITECTURES "${CMAKE_OSX_ARCHITECTURES}")
elseif(WIN32 AND CMAKE_VS_PLATFORM_NAME)
    set(GX7_TARGET_ARCHITECTURES "${CMAKE_VS_PLATFORM_NAME}")
elseif(WIN32 AND MSVC AND CMAKE_CXX_COMPILER_ARCHITECTURE_ID)
    set(GX7_TARGET_ARCHITECTURES "${CMAKE_CXX_COMPILER_ARCHITECTURE_ID}")
else()
    set(GX7_TARGET_ARCHITECTURES "${CMAKE_SYSTEM_PROCESSOR}")
endif()
