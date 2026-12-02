# Include from tests/CMakeLists.txt after Qt6::Test has been found.
add_executable(tst_about_localization "${CMAKE_CURRENT_LIST_DIR}/../tests/tst_about_localization.cpp")
target_link_libraries(tst_about_localization PRIVATE gxde_app Qt6::Test)
target_compile_definitions(tst_about_localization PRIVATE
    GXDE_CONTRACTS_DIR="${GXDE_CONTRACTS_DIR}"
    GXDE_EXPECTED_DESKTOP_RELEASE="${PROJECT_VERSION}")
add_test(NAME about_localization COMMAND tst_about_localization)
set_tests_properties(about_localization PROPERTIES
    LABELS "integration;private-offscreen;localization"
    TIMEOUT 30
    ENVIRONMENT "GXDE_ABOUT_ARTIFACTS=${CMAKE_BINARY_DIR}/artifacts/about-localization")
