target_sources(gxde_portal PRIVATE portal_windows.cpp)
target_compile_definitions(gxde_portal PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX _WIN32_WINNT=0x0A00)
target_link_libraries(gxde_portal PRIVATE user32 dwmapi shell32 shcore ole32 propsys uuid)
