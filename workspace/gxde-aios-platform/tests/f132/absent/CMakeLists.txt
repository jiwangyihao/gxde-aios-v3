# Included by the private GXDE F132 subproject, not the public test suite.
add_executable(f132_absent_client client.cpp)
target_link_libraries(f132_absent_client PRIVATE GXDE::Portal Qt6::Widgets Qt6::DBus PkgConfig::F132_PEER_WAYLAND)
target_compile_definitions(f132_absent_client PRIVATE _GNU_SOURCE)
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    target_link_options(f132_absent_client PRIVATE -static-libstdc++ -static-libgcc)
endif()
set(F132_ABSENT_EVIDENCE_ROOT "${CMAKE_BINARY_DIR}/evidence" CACHE PATH "Outside-source private F132 absence receipts")
foreach(scale IN ITEMS equal mixed)
    add_test(NAME f132_absent_dual_${scale}
        COMMAND sh "${CMAKE_CURRENT_SOURCE_DIR}/private-session.sh"
            "$<TARGET_FILE:f132_absent_client>" "${F132_LAB_ROOT}" "${F132_ABSENT_EVIDENCE_ROOT}" "${scale}")
    set_tests_properties(f132_absent_dual_${scale} PROPERTIES TIMEOUT 65)
endforeach()
