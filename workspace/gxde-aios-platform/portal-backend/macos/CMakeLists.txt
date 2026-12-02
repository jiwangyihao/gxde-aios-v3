enable_language(OBJCXX)

find_library(GXDE_PORTAL_APPKIT_FRAMEWORK AppKit REQUIRED)
find_library(GXDE_PORTAL_APPLICATIONSERVICES_FRAMEWORK ApplicationServices REQUIRED)
find_library(GXDE_PORTAL_COREGRAPHICS_FRAMEWORK CoreGraphics REQUIRED)

target_sources(gxde_portal PRIVATE portal_macos.mm)
target_compile_options(gxde_portal PRIVATE "$<$<COMPILE_LANGUAGE:OBJCXX>:-fobjc-arc>")
set_property(TARGET gxde_portal PROPERTY OBJCXX_STANDARD 17)
set_property(TARGET gxde_portal PROPERTY OBJCXX_STANDARD_REQUIRED ON)
target_link_libraries(gxde_portal PRIVATE
    "${GXDE_PORTAL_APPKIT_FRAMEWORK}"
    "${GXDE_PORTAL_APPLICATIONSERVICES_FRAMEWORK}"
    "${GXDE_PORTAL_COREGRAPHICS_FRAMEWORK}")
