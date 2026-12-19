# The same component is used by private installs and the formal Debian builder.
set(portal_media_source "${CMAKE_CURRENT_LIST_DIR}/../../gxde-aios-plugins/packages/portal/media")
set(portal_media_dir "${CMAKE_INSTALL_LIBEXECDIR}/gxde-aios/portal-media")
set(GXDE_PORTAL_MEDIA_RUNTIME_DIR "" CACHE PATH "Prepared offline PortalMedia component")
if(GXDE_PORTAL_MEDIA_RUNTIME_DIR)
    if(NOT EXISTS "${GXDE_PORTAL_MEDIA_RUNTIME_DIR}/gxde-portal-media.json")
        message(FATAL_ERROR "GXDE_PORTAL_MEDIA_RUNTIME_DIR must contain a prepared media component")
    endif()
    install(DIRECTORY "${GXDE_PORTAL_MEDIA_RUNTIME_DIR}/"
        DESTINATION "${portal_media_dir}" USE_SOURCE_PERMISSIONS COMPONENT PortalMedia EXCLUDE_FROM_ALL)
else()
    install(PROGRAMS "${portal_media_source}/gxde-portal-media"
        DESTINATION "${portal_media_dir}" COMPONENT PortalMedia EXCLUDE_FROM_ALL)
    install(FILES "${portal_media_source}/background.py" "${portal_media_source}/audio.py"
        "${portal_media_source}/transcribe.cjs"
        "${portal_media_source}/vocals.py" "${portal_media_source}/model-lock.json"
        "${portal_media_source}/background-lock.json"
        "${portal_media_source}/demucs-lock.json"
        DESTINATION "${portal_media_dir}" COMPONENT PortalMedia EXCLUDE_FROM_ALL)
    install(DIRECTORY "${portal_media_source}/licenses"
        DESTINATION "${portal_media_dir}" COMPONENT PortalMedia EXCLUDE_FROM_ALL)
endif()
