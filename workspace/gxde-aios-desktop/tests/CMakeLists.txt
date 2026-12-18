add_subdirectory(account_settings)
add_subdirectory(message_versions)
set(native_tests transport engine notifiedapproval remote desk extensions chatview directdrop dragpreview legacy_ini todo_preference model_request_settings keepalive connection_proxy todo_surface download_confirmation chat_window_background session_reasoning dsh_management panel_data mcp_stdio)
foreach(name IN LISTS native_tests)
    add_executable(tst_${name} tst_${name}.cpp)
    target_link_libraries(tst_${name} PRIVATE gxde_desktop_core Qt6::Test)
    target_compile_definitions(tst_${name} PRIVATE GXDE_CONTRACTS_DIR="${GXDE_CONTRACTS_DIR}")
    add_test(NAME ${name} COMMAND tst_${name})
endforeach()
if(TARGET GXDE::Notifications)
    # Exercise the linked adapter even when publication is disabled in the desktop.
    target_link_libraries(tst_notifiedapproval PRIVATE GXDE::Notifications)
    target_compile_definitions(tst_notifiedapproval PRIVATE GXDE_TEST_NOTIFICATION_ADAPTER)
endif()
# Load the same Qt-selected QML resources and type registrations as the installed application.
target_link_libraries(tst_desk PRIVATE gxde_app)
target_link_libraries(tst_engine PRIVATE gxde_app)
target_link_libraries(tst_directdrop PRIVATE gxde_app)
target_link_libraries(tst_download_confirmation PRIVATE gxde_app)
include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/DesktopAboutTests.cmake")
add_executable(tst_mascotlicense tst_mascotlicense.cpp)
target_link_libraries(tst_mascotlicense PRIVATE gxde_app Qt6::Test)
target_compile_definitions(tst_mascotlicense PRIVATE GXDE_TEST_MASCOT_ROOT="${CMAKE_CURRENT_SOURCE_DIR}/../../mascot-packs")
add_test(NAME mascot_license_dialog COMMAND tst_mascotlicense)
set_tests_properties(mascot_license_dialog PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QUICK_BACKEND=software" TIMEOUT 30)
add_executable(tst_shell tst_shell.cpp)
target_link_libraries(tst_shell PRIVATE gxde_app Qt6::Test)
target_compile_definitions(tst_shell PRIVATE GXDE_CONTRACTS_DIR="${GXDE_CONTRACTS_DIR}")
add_test(NAME shell COMMAND tst_shell)
if(WIN32 OR CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(tst_windows_portal_surface tst_windows_portal_surface.cpp ../app/WindowsPortalSurface.cpp)
    target_include_directories(tst_windows_portal_surface PRIVATE ../app)
    target_link_libraries(tst_windows_portal_surface PRIVATE Qt6::Quick Qt6::Test)
    add_test(NAME windows_portal_surface COMMAND tst_windows_portal_surface)
    set_tests_properties(windows_portal_surface PROPERTIES
        ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QUICK_BACKEND=software;QSG_INFO=1" TIMEOUT 15)
endif()
if(WIN32)
    add_executable(tst_windows_portal_product tst_windows_portal_product.cpp)
    target_link_libraries(tst_windows_portal_product PRIVATE gxde_app Qt6::Test)
    add_test(NAME windows_portal_restart COMMAND tst_windows_portal_product -platform offscreen restartWithReusedPid)
    set_tests_properties(windows_portal_restart PROPERTIES TIMEOUT 15)
    add_test(NAME windows_portal_product_unavailable COMMAND tst_windows_portal_product -platform offscreen unavailable)
    set_tests_properties(windows_portal_product_unavailable PROPERTIES
        ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QUICK_BACKEND=software" TIMEOUT 30)
    # The Linux host runs one already-installed x64 kit. CTest must not build
    # or restage the release, nor run the native slot on the caller's desktop.
    if(CMAKE_CROSSCOMPILING AND CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux")
        set(GXDE_TEST_F134_KIT "" CACHE PATH "Matching windows-x64/ and observer/ installation root")
        if(GXDE_TEST_F134_KIT)
            set(GXDE_TEST_F134_WINE_ROOT "" CACHE PATH "Extracted Wine x64 distribution")
            set(GXDE_TEST_F134_PREFIX "" CACHE PATH "Clean prefix prepared once by run-f134-wine.sh prepare")
            set(GXDE_TEST_F134_RUNS "" CACHE PATH "Existing private F134 output directory")
            find_program(GXDE_F134_BASH bash REQUIRED NO_CMAKE_FIND_ROOT_PATH)
            add_test(NAME windows_portal_wine_x64 COMMAND "${GXDE_F134_BASH}"
                "${CMAKE_CURRENT_SOURCE_DIR}/../packaging/windows/tests/run-f134-wine.sh" run
                "${GXDE_TEST_F134_WINE_ROOT}" "${GXDE_TEST_F134_PREFIX}"
                "${GXDE_TEST_F134_KIT}" "${GXDE_TEST_F134_RUNS}")
            set_tests_properties(windows_portal_wine_x64 PROPERTIES LABELS "integration;wine;F134" TIMEOUT 260)
        endif()
    endif()
endif()
set(contract_manifest "${GXDE_CONTRACTS_DIR}/contract.json")
file(READ "${contract_manifest}" contract)
string(JSON preference_contract GET "${contract}" parts legacyDesktopPreferences)
set(preference_contract "${GXDE_CONTRACTS_DIR}/${preference_contract}")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${contract_manifest}" "${preference_contract}")
file(READ "${preference_contract}" contract)
string(JSON preference_sample GET "${contract}" fixture file)
get_filename_component(preference_directory "${preference_contract}" DIRECTORY)
set(preference_sample "${preference_directory}/${preference_sample}")
add_executable(tst_preference_migration tst_preference_migration.cpp)
target_link_libraries(tst_preference_migration PRIVATE gxde_app Qt6::Test)
target_compile_definitions(tst_preference_migration PRIVATE GXDE_PREFERENCE_FIXTURE="${preference_sample}")
add_test(NAME preference_migration COMMAND tst_preference_migration)
add_executable(tst_qml quicktest.cpp)
target_link_libraries(tst_qml PRIVATE gxde_app Qt6::QuickTest)
add_test(NAME qml COMMAND tst_qml -input "${CMAKE_CURRENT_SOURCE_DIR}/qml")
set_tests_properties(${native_tests} qml shell preference_migration PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QUICK_BACKEND=software;QT_QUICK_CONTROLS_STYLE=Fusion" TIMEOUT 60)

if(CMAKE_SYSTEM_NAME STREQUAL "Linux" OR CMAKE_SYSTEM_NAME STREQUAL "Darwin")
    add_executable(tst_owned_engine tst_owned_engine.cpp)
    target_link_libraries(tst_owned_engine PRIVATE gxde_desktop_core Qt6::Test)
    target_include_directories(tst_owned_engine PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/..")
    if(GXDE_DSH_MANAGED_RUNTIME)
        target_compile_definitions(tst_owned_engine PRIVATE GXDE_OWNED_TEST_BINDIR="${CMAKE_INSTALL_BINDIR}")
    else()
        target_compile_definitions(tst_owned_engine PRIVATE GXDE_OWNED_TEST_BINDIR="bin")
    endif()
    add_test(NAME owned_engine COMMAND tst_owned_engine)
    set_tests_properties(owned_engine PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen" TIMEOUT 30)
endif()

if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(catalog_metadata_actor catalog_metadata_actor.cpp)
    target_link_libraries(catalog_metadata_actor PRIVATE gxde_desktop_core)
    foreach(witness IN ITEMS parity_core_stock parity_header_stock parity_management_stock)
        add_executable(${witness} ${witness}.cpp)
        target_link_libraries(${witness} PRIVATE gxde_desktop_core Qt6::Test)
    endforeach()
    target_include_directories(parity_core_stock PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/..")
    target_compile_definitions(parity_core_stock PRIVATE GXDE_PARITY_CORE_BINDIR="${CMAKE_INSTALL_BINDIR}")
    # Opt-in witness; its launcher supplies a fresh HOME and the prepared stock Host.
    add_executable(tst_mcp_startup_stock tst_mcp_startup_stock.cpp)
    target_link_libraries(tst_mcp_startup_stock PRIVATE gxde_desktop_core Qt6::Test)
    target_compile_definitions(tst_mcp_startup_stock PRIVATE GXDE_MCP_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/..")
    add_executable(tst_local_speech tst_local_speech.cpp)
    target_link_libraries(tst_local_speech PRIVATE gxde_app Qt6::Test)
    set(GXDE_SPEECH_TEST_RUNTIME "${CMAKE_CURRENT_SOURCE_DIR}/../../gxde-aios-plugins" CACHE PATH
        "Installed DSH/Portal runtime for the isolated read-aloud test")

    find_program(GXDE_PREFERENCE_PYTHON NAMES python3 HINTS /usr/bin REQUIRED)
    add_test(NAME local_speech COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/local_speech/run-isolated.py"
        --binary $<TARGET_FILE:tst_local_speech> --runtime "${GXDE_SPEECH_TEST_RUNTIME}"
        --evidence-dir "${CMAKE_CURRENT_BINARY_DIR}/local-speech-results"
        --dependency-root "${CMAKE_BINARY_DIR}" --qml-import "${GXDE_GXTK7_QML_ROOT}"
        --library-path "$<TARGET_FILE_DIR:GxdeBernese::Qt6>")
    set_tests_properties(local_speech PROPERTIES LABELS "integration;private-x11;private-audio"
        SKIP_RETURN_CODE 77 TIMEOUT 150)
    set(GXDE_SPEECH_INSTALLED_PREFIX "" CACHE PATH "Installed Desktop prefix for the standalone Portal speech check")
    if(GXDE_SPEECH_INSTALLED_PREFIX)
        set(speech_installed_command "${GXDE_PREFERENCE_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/local_speech/installed-portal.py"
            --prefix "${GXDE_SPEECH_INSTALLED_PREFIX}" --runtime "${GXDE_SPEECH_TEST_RUNTIME}"
            --evidence-dir "${CMAKE_CURRENT_BINARY_DIR}/local-speech-installed-results"
            --clipboard "$<TARGET_FILE:portal_drag_source>"
            --qml-import "${GXDE_GXTK7_QML_ROOT}" --library-path "$<TARGET_FILE_DIR:GxdeBernese::Qt6>")
        add_test(NAME local_speech_installed_portal COMMAND ${speech_installed_command})
        foreach(scene IN ITEMS playback availability output-failure ownership)
            add_test(NAME portal_speech_session_${scene} COMMAND ${speech_installed_command} --speech-session ${scene})
            set_tests_properties(portal_speech_session_${scene} PROPERTIES
                LABELS "integration;private-x11;private-audio;installed" SKIP_RETURN_CODE 77 TIMEOUT 180)
        endforeach()
        add_test(NAME portal_reference_file_info COMMAND ${speech_installed_command} --reference-info)
        set_tests_properties(portal_reference_file_info PROPERTIES
            LABELS "integration;private-x11;installed" SKIP_RETURN_CODE 77 TIMEOUT 180)
        foreach(scheme IN ITEMS light dark)
            add_test(NAME local_speech_title_${scheme} COMMAND ${speech_installed_command} --title-scheme ${scheme})
            add_test(NAME local_speech_content_${scheme} COMMAND ${speech_installed_command} --content-scheme ${scheme})
            add_test(NAME portal_staging_draft_scroll_${scheme} COMMAND ${speech_installed_command} --draft-scroll-scheme ${scheme})
            set_tests_properties(portal_staging_draft_scroll_${scheme} PROPERTIES
                LABELS "integration;private-x11;installed" SKIP_RETURN_CODE 77 TIMEOUT 180)
            set_tests_properties(local_speech_content_${scheme} PROPERTIES
                LABELS "integration;private-x11;private-audio;installed" SKIP_RETURN_CODE 77 TIMEOUT 240)
        endforeach()
        foreach(scene IN ITEMS normal short)
            add_test(NAME portal_extraction_content_${scene} COMMAND ${speech_installed_command} --result-content ${scene})
            set_tests_properties(portal_extraction_content_${scene} PROPERTIES
                LABELS "integration;private-x11;installed" SKIP_RETURN_CODE 77 TIMEOUT 180)
        endforeach()
        set_tests_properties(local_speech_installed_portal local_speech_title_light local_speech_title_dark PROPERTIES
            LABELS "integration;private-x11;private-audio;installed" SKIP_RETURN_CODE 77 TIMEOUT 240)
    endif()
    add_test(NAME balance_observation_safety COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/balance_x11.py" --self-test)
    set_tests_properties(balance_observation_safety PROPERTIES TIMEOUT 20)
    add_test(NAME attachment_picker_keys_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/attachment_picker_keys_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/attachment-picker-keys")
    set_tests_properties(attachment_picker_keys_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 100)
    add_test(NAME proxy_settings_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/f142/settings_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/f142")
    set_tests_properties(proxy_settings_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 200)

    add_executable(tst_data_directory tst_data_directory.cpp)
    target_link_libraries(tst_data_directory PRIVATE gxde_desktop_core Qt6::Test)
    add_test(NAME data_directory_rollback COMMAND tst_data_directory)
    add_executable(portal_placement_read d1/placement_read.cpp)
    target_link_libraries(portal_placement_read PRIVATE Qt6::Core)
    add_test(NAME explicit_data_dir_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/explicit_data_dir_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --reader $<TARGET_FILE:portal_placement_read>)
    add_test(NAME manual_portal_form_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/explicit_data_dir_x11.py" --portal-form --app $<TARGET_FILE:gxde-aios-desktop>
        --reader $<TARGET_FILE:portal_placement_read>)
    set_tests_properties(explicit_data_dir_x11 manual_portal_form_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 120)
    foreach(scenario success readonly)
        add_test(NAME data_directory_switch_${scenario}_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/data_directory_switch_x11.py" --case ${scenario}
            --app $<TARGET_FILE:gxde-aios-desktop> --fixture "${CMAKE_CURRENT_SOURCE_DIR}/data_directory/sample.json"
            --artifacts "${CMAKE_BINARY_DIR}/artifacts/data-directory")
        set_tests_properties(data_directory_switch_${scenario}_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 120)
    endforeach()

    add_test(NAME preference_migration_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/preference_migration_x11.py"
        --app $<TARGET_FILE:gxde-aios-desktop> --fixture "${preference_sample}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/legacy-preferences")
    set_tests_properties(preference_migration_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 180)

    add_executable(portal_drag_source attachments/drag_source.cpp)
    target_link_libraries(portal_drag_source PRIVATE Qt6::Widgets)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(GXDE_DRAG_XCB QUIET IMPORTED_TARGET xcb)
    if(TARGET PkgConfig::GXDE_DRAG_XCB)
        add_executable(portal_drag_receipt_target drag_receipt/target.cpp)
        target_link_libraries(portal_drag_receipt_target PRIVATE Qt6::Core PkgConfig::GXDE_DRAG_XCB)
        # Requires a private X server and a WM honoring ICCCM resize increments.
        add_executable(portal_fractional_size EXCLUDE_FROM_ALL d1/portal_fractional_size.cpp)
        target_link_libraries(portal_fractional_size PRIVATE gxde_desktop_core Qt6::Test PkgConfig::GXDE_DRAG_XCB)
    endif()
    add_test(NAME portal_factory_files_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/attachments/verify.py" --scenario factory
        --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-factory")
    set_tests_properties(portal_factory_files_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 180)
    add_test(NAME portal_image_save_retry_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/attachments/verify.py" --scenario image-save
        --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-image-save")
    set_tests_properties(portal_image_save_retry_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 120)
    add_test(NAME portal_external_files_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/attachments/portal_external_files.py"
        --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-external-files")
    set_tests_properties(portal_external_files_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 240)
    add_test(NAME portal_download_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/attachments/verify.py" --scenario download
        --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-download")
    set_tests_properties(portal_download_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 150)
    add_test(NAME portal_auto_popup_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/portal_popup_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --source $<TARGET_FILE:portal_drag_source> --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-auto-popup")
    set_tests_properties(portal_auto_popup_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 115)
    add_test(NAME portal_grid_receipts_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/portal_popup_x11.py" --grid-receipts --app $<TARGET_FILE:gxde-aios-desktop>
        --gxtk7-import "${GXDE_GXTK7_QML_ROOT}" "$<TARGET_SONAME_FILE:GxdeBernese::Qt6>"
        --source $<TARGET_FILE:portal_drag_source> --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-grid-receipts")
    set_tests_properties(portal_grid_receipts_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 60)
    add_test(NAME portal_geometry_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/d1/portal_geometry_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-geometry")
    set_tests_properties(portal_geometry_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 65)
    foreach(scene IN ITEMS normal inset)
        add_test(NAME portal_first_open_${scene}_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/d1/portal_geometry_x11.py" --first-open ${scene}
            --app $<TARGET_FILE:gxde-aios-desktop> --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-first-open-${scene}")
        set_tests_properties(portal_first_open_${scene}_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 65)
    endforeach()

    # Multiple real RandR outputs require Xorg's dummy driver, not Xvfb screens.
    find_program(GXDE_GEOMETRY_XORG Xorg HINTS /usr/lib/xorg)
    find_program(GXDE_GEOMETRY_XRANDR xrandr)
    find_path(GXDE_GEOMETRY_MODULES drivers/dummy_drv.so HINTS /usr/lib/xorg/modules)
    if(GXDE_GEOMETRY_XORG AND GXDE_GEOMETRY_XRANDR AND GXDE_GEOMETRY_MODULES)
        add_library(portal_placement_observer MODULE d1/placement_observer.cpp)
        target_link_libraries(portal_placement_observer PRIVATE Qt6::Gui)
        add_test(NAME portal_geometry_outputs_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/d1/geometry_outputs_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
            --observer $<TARGET_FILE:portal_placement_observer>
            --reader $<TARGET_FILE:portal_placement_read> --xorg "${GXDE_GEOMETRY_XORG}"
            --modules "${GXDE_GEOMETRY_MODULES}" --xrandr "${GXDE_GEOMETRY_XRANDR}"
            --artifacts "${CMAKE_BINARY_DIR}/artifacts/geometry-outputs")
        set_tests_properties(portal_geometry_outputs_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 115)
    endif()

    set(GXDE_TEST_K9_ROOT "" CACHE PATH "Extracted official GXDE K9 package for the isolated installed keepalive check")
    if(GXDE_TEST_K9_ROOT AND GXDE_DSH_MANAGED_RUNTIME)
        add_test(NAME keepalive_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/keepalive_x11.py"
            --build "${CMAKE_BINARY_DIR}" --k9-root "${GXDE_TEST_K9_ROOT}"
            --qml-root "${GXDE_GXTK7_QML_ROOT}" --bernese-dir "$<TARGET_FILE_DIR:GxdeBernese::Qt6>"
            --artifacts "${CMAKE_BINARY_DIR}/artifacts/keepalive")
        set_tests_properties(keepalive_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 180)
    endif()

    # This opt-in integration uses a real XEmbed frontend, never a simulated tray menu.
    find_program(GXDE_TEST_STALONETRAY NAMES stalonetray DOC "XEmbed frontend for the isolated installed-entrypoint test")
    if(GXDE_TEST_STALONETRAY OR GXDE_TEST_DSH_NODE)
        add_test(NAME portal_copy_formats_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/attachments/verify.py" --scenario copy
            --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
            --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-copy")
        set_tests_properties(portal_copy_formats_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 110)
        find_program(GXDE_LINKS_STRACE NAMES strace)
        if(GXDE_LINKS_STRACE)
            add_test(NAME portal_extract_links_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/attachments/verify.py" --scenario links
                --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
                --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-links")
            set_tests_properties(portal_extract_links_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 100)
        endif()
    endif()
    if(GXDE_TEST_STALONETRAY)
        add_test(NAME installed_entrypoints_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/installed_entrypoints_x11.py" --build "${CMAKE_BINARY_DIR}"
            --bindir "${CMAKE_INSTALL_BINDIR}" --datadir "${CMAKE_INSTALL_DATADIR}"
            --clipboard $<TARGET_FILE:portal_drag_source>
            --tray "${GXDE_TEST_STALONETRAY}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/installed-entrypoints")
        set_tests_properties(installed_entrypoints_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 150)
        foreach(transition late restart)
            add_test(NAME installed_tray_${transition}_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/installed_entrypoints_x11.py" --build "${CMAKE_BINARY_DIR}"
                --bindir "${CMAKE_INSTALL_BINDIR}" --datadir "${CMAKE_INSTALL_DATADIR}"
                --tray "${GXDE_TEST_STALONETRAY}" --tray-recovery "${transition}"
                --artifacts "${CMAKE_BINARY_DIR}/artifacts/installed-tray-${transition}")
            set_tests_properties(installed_tray_${transition}_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 150)
        endforeach()
    endif()

    if(GXDE_DSH_MANAGED_RUNTIME)
        add_test(NAME portal_word_segments_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/attachments/verify.py" --scenario words
            --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" --source $<TARGET_FILE:portal_drag_source>
            --qml-root "${GXDE_GXTK7_QML_ROOT}" --bernese-dir "$<TARGET_FILE_DIR:GxdeBernese::Qt6>"
            --artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-words")
        set_tests_properties(portal_word_segments_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 105)
        add_subdirectory(wayland_drop)
        if(TARGET portal_drag_receipt_target)
            set(drag_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-drag-consume")
            file(MAKE_DIRECTORY "${drag_artifacts}")
            add_test(NAME portal_drag_consume_x11 COMMAND bash
                "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --drag-receipt $<TARGET_FILE:portal_drag_receipt_target>
                --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
                --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${drag_artifacts}")
            set_tests_properties(portal_drag_consume_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 145)
        endif()
        set(fullscreen_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-fullscreen")
        file(MAKE_DIRECTORY "${fullscreen_artifacts}")
        add_test(NAME portal_fullscreen_foreground_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --fullscreen
            --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${fullscreen_artifacts}")
        set_tests_properties(portal_fullscreen_foreground_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 105)
        add_test(NAME portal_fullscreen_manual_intent_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --fullscreen --scene manual-intent
            --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${fullscreen_artifacts}")
        set_tests_properties(portal_fullscreen_manual_intent_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 110)
        set(audio_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-audio-details")
        file(MAKE_DIRECTORY "${audio_artifacts}")
        add_test(NAME portal_audio_details_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --audio-details
            --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${audio_artifacts}")
        set_tests_properties(portal_audio_details_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 105)
    endif()

    # The grid uses W5's two native document actors and the authenticated desktop Portal service.
    # The exercised UI and window-grid lifetime are the production W4 components.
    set(grid_fixture_dir "${GXDE_PLATFORM_SOURCE_DIR}/tests/f031")
    if(EXISTS "${grid_fixture_dir}/grid.cpp")
        find_package(Qt6 REQUIRED COMPONENTS DBus)
        find_package(PkgConfig REQUIRED)
        pkg_check_modules(GXDE_GRID_XCB REQUIRED IMPORTED_TARGET xcb)
        add_library(f031_document_fixture OBJECT "${grid_fixture_dir}/grid.cpp")
        target_compile_definitions(f031_document_fixture PRIVATE main=gxde_f031_documents_main)
        target_link_libraries(f031_document_fixture PRIVATE GXDE::Portal Qt6::DBus Qt6::Test PkgConfig::GXDE_GRID_XCB)
        add_executable(tst_portalgrid_x11 tst_portalgrid_x11.cpp)
        target_link_libraries(tst_portalgrid_x11 PRIVATE gxde_app f031_document_fixture Qt6::DBus Qt6::Test PkgConfig::GXDE_GRID_XCB)
        add_test(NAME portalgrid_x11 COMMAND sh "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/grid-host.sh"
            $<TARGET_FILE:tst_portalgrid_x11> "${CMAKE_CURRENT_SOURCE_DIR}/../../gxde-aios-plugins")
        set_tests_properties(portalgrid_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 90)
    endif()

    add_executable(tst_chatappearance_navigation tst_chatappearance_navigation.cpp)
    target_link_libraries(tst_chatappearance_navigation PRIVATE gxde_app Qt6::Test)
    foreach(locale IN ITEMS zh_CN en_US)
        foreach(layout IN ITEMS narrow normal)
            set(case_name "chatappearance_navigation_${locale}_${layout}")
            add_test(NAME ${case_name} COMMAND sh "${CMAKE_CURRENT_SOURCE_DIR}/chatappearance_navigation.sh"
                $<TARGET_FILE:tst_chatappearance_navigation> ${locale} ${layout} "${CMAKE_BINARY_DIR}/artifacts/${case_name}")
            set_tests_properties(${case_name} PROPERTIES LABELS "integration;private-x11" TIMEOUT 60)
        endforeach()
    endforeach()

    add_test(NAME chat_theme_live_x11 COMMAND "${CMAKE_COMMAND}" -E env
        "QML_IMPORT_PATH=${GXDE_GXTK7_QML_ROOT}"
        "LD_LIBRARY_PATH=$<TARGET_FILE_DIR:GxdeBernese::Qt6>:$<TARGET_FILE_DIR:Qt6::Core>"
        "${GXDE_PREFERENCE_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/chat_theme_live_x11.py"
        --app $<TARGET_FILE:gxde-aios-desktop> --artifacts "${CMAKE_BINARY_DIR}/artifacts/chat-theme-live")
    set_tests_properties(chat_theme_live_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 120)

    # Measure the real Main through the existing isolated W5 display and unchanged ROIs.
    set(appearance_fixture_dir "${GXDE_PLATFORM_SOURCE_DIR}/tests/f054")
    if(EXISTS "${appearance_fixture_dir}/surface_evidence.cpp" AND EXISTS "${appearance_fixture_dir}/private-display.sh")
        find_package(Qt6 REQUIRED COMPONENTS DBus)
        find_package(PkgConfig REQUIRED)
        pkg_check_modules(GXDE_APPEARANCE_XCB REQUIRED IMPORTED_TARGET xcb)
        add_executable(tst_chatappearance_x11 tst_chatappearance_x11.cpp "${appearance_fixture_dir}/surface_evidence.cpp")
        target_include_directories(tst_chatappearance_x11 PRIVATE "${appearance_fixture_dir}")
        target_link_libraries(tst_chatappearance_x11 PRIVATE gxde_app Qt6::DBus Qt6::Test PkgConfig::GXDE_APPEARANCE_XCB)
        add_test(NAME chatappearance_x11 COMMAND sh "${appearance_fixture_dir}/private-display.sh" $<TARGET_FILE:tst_chatappearance_x11> compare-system)
        set_tests_properties(chatappearance_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 75)

        # Synthetic capability on a separate, test-owned X server: protocol acceptance, not titlebar pixels.
        add_executable(tst_chatdecoration_x11 tst_chatdecoration_x11.cpp)
        target_link_libraries(tst_chatdecoration_x11 PRIVATE gxde_app Qt6::DBus Qt6::Test PkgConfig::GXDE_APPEARANCE_XCB)
        add_test(NAME chatdecoration_surface_x11 COMMAND tst_chatdecoration_x11 explicitModeTracksNativeSurfaces)
        add_test(NAME chatdecoration_follow_system_x11 COMMAND tst_chatdecoration_x11 followSystemRestoresOnlyBoundWindow)
        set_tests_properties(chatdecoration_surface_x11 chatdecoration_follow_system_x11
            PROPERTIES LABELS "integration;private-x11;protocol-only" TIMEOUT 30)
    endif()
endif()

if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND GXDE_DSH_RUNTIME_DIR)
    set(draft_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-draft-consumer")
    file(MAKE_DIRECTORY "${draft_artifacts}")
    add_test(NAME portal_draft_consumer_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --draft-consumer
        --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
        --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${draft_artifacts}")
    set_tests_properties(portal_draft_consumer_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 265)
    set(remove_ack_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-remove-ack")
    file(MAKE_DIRECTORY "${remove_ack_artifacts}")
    add_test(NAME portal_remove_ack_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --remove-ack
        --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
        --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${remove_ack_artifacts}")
    set_tests_properties(portal_remove_ack_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 325)
    set(GXDE_TEST_GLOBAL_DRAG_APP "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" CACHE FILEPATH
        "Installed desktop executable for the isolated global-drag daemon test")
    set(global_drag_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-global-drag")
    file(MAKE_DIRECTORY "${global_drag_artifacts}")
    set(installed_portal_sdk_args)
    # Match the runner's installed layouts; official multiarch SDKs need not
    # contain the flat cross-SDK inventory manifest.
    if(GXDE_GXTK7_QML_ROOT MATCHES "^(.+)/lib/([^/]+/)?qt6/qml/?$")
        list(APPEND installed_portal_sdk_args --gxtk7-prefix "${CMAKE_MATCH_1}")
    elseif(GXDE_GXTK7_QML_ROOT MATCHES "^(.+)/qml/?$")
        list(APPEND installed_portal_sdk_args --gxtk7-prefix "${CMAKE_MATCH_1}")
    endif()
    set(media_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-media-services")
    file(MAKE_DIRECTORY "${media_artifacts}")
    foreach(locale IN ITEMS zh_CN en_US)
        add_test(NAME portal_media_services_${locale}_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --media-services --locale "${locale}"
            --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${media_artifacts}" ${installed_portal_sdk_args})
        set_tests_properties(portal_media_services_${locale}_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 120)
    endforeach()
    if(TARGET portal_drag_receipt_target)
        set(mime_drag_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-drag-mime")
        file(MAKE_DIRECTORY "${mime_drag_artifacts}")
        foreach(kind IN ITEMS text image)
            add_test(NAME portal_drag_consume_${kind}_x11 COMMAND bash
                "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --drag-receipt $<TARGET_FILE:portal_drag_receipt_target> --scene "${kind}"
                --app "${GXDE_TEST_GLOBAL_DRAG_APP}" --source $<TARGET_FILE:portal_drag_source>
                --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${mime_drag_artifacts}" ${installed_portal_sdk_args})
            set_tests_properties(portal_drag_consume_${kind}_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 145)
        endforeach()
    endif()
    add_test(NAME portal_global_drag_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --global-drag
        --app "${GXDE_TEST_GLOBAL_DRAG_APP}" --source $<TARGET_FILE:portal_drag_source>
        --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${global_drag_artifacts}" ${installed_portal_sdk_args})
    set_tests_properties(portal_global_drag_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 145)
    add_test(NAME portal_global_drag_nonempty_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --global-drag --scene nonempty
        --app "${GXDE_TEST_GLOBAL_DRAG_APP}" --source $<TARGET_FILE:portal_drag_source>
        --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${global_drag_artifacts}" ${installed_portal_sdk_args})
    set_tests_properties(portal_global_drag_nonempty_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 145)
    add_test(NAME portal_global_drag_connected_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --global-drag --scene connected
        --app "${GXDE_TEST_GLOBAL_DRAG_APP}" --source $<TARGET_FILE:portal_drag_source>
        --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${global_drag_artifacts}" ${installed_portal_sdk_args})
    set_tests_properties(portal_global_drag_connected_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 165)

    set(surface_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-result-surface")
    file(MAKE_DIRECTORY "${surface_artifacts}")
    foreach(scheme IN ITEMS light dark)
        add_test(NAME portal_result_surface_${scheme}_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --result-surface "${scheme}"
            --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${surface_artifacts}" ${installed_portal_sdk_args})
        set_tests_properties(portal_result_surface_${scheme}_x11 PROPERTIES
            LABELS "integration;private-x11;installation" TIMEOUT 120)
    endforeach()

    set(frame_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-manual-frame")
    set(row_artifacts "${CMAKE_BINARY_DIR}/artifacts/portal-staging-row")
    file(MAKE_DIRECTORY "${frame_artifacts}" "${row_artifacts}")
    foreach(scene IN ITEMS roomy narrow)
        add_test(NAME portal_manual_frame_${scene}_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --manual-frame "${scene}"
            --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${frame_artifacts}" ${installed_portal_sdk_args})
        set_tests_properties(portal_manual_frame_${scene}_x11 PROPERTIES
            LABELS "integration;private-x11;installation" TIMEOUT 140)
        add_test(NAME portal_manual_edge_${scene}_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --manual-edge "${scene}"
            --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${frame_artifacts}" ${installed_portal_sdk_args})
        set_tests_properties(portal_manual_edge_${scene}_x11 PROPERTIES
            LABELS "integration;private-x11;installation" TIMEOUT 140)
        add_test(NAME portal_staging_row_${scene}_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --staging-row "${scene}"
            --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${row_artifacts}" ${installed_portal_sdk_args})
        set_tests_properties(portal_staging_row_${scene}_x11 PROPERTIES
            LABELS "integration;private-x11;installation" TIMEOUT 140)
    endforeach()
    foreach(input IN ITEMS keyboard pointer)
        add_test(NAME portal_row_menu_${input}_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/portal_single_writer/run-isolated.sh" --row-menu "${input}"
            --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" --source $<TARGET_FILE:portal_drag_source>
            --runtime "${GXDE_DSH_RUNTIME_DIR}" --artifacts "${row_artifacts}" ${installed_portal_sdk_args})
        set_tests_properties(portal_row_menu_${input}_x11 PROPERTIES
            LABELS "integration;private-x11;installation" TIMEOUT 140)
    endforeach()
    add_test(NAME workspace_plugin_session_switch_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/plugin_action/window.py" --session-switch
        --app "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop"
        --runtime "${CMAKE_INSTALL_FULL_LIBEXECDIR}/gxde-aios/host"
        --gxtk7-import "${GXDE_GXTK7_QML_ROOT}" "$<TARGET_SONAME_FILE:GxdeBernese::Qt6>"
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/workspace-session-switch")
    set_tests_properties(workspace_plugin_session_switch_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 220)
    function(add_installed_qt_case scenario timeout)
        string(REPLACE "_" "-" output "${scenario}")
        add_test(NAME ${scenario}_installed_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/run-installed-x11.sh" "${scenario}"
            "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" "${CMAKE_INSTALL_FULL_LIBEXECDIR}/gxde-aios/host"
            "${GXDE_GXTK7_QML_ROOT}" "$<TARGET_SONAME_FILE:GxdeBernese::Qt6>"
            "${CMAKE_BINARY_DIR}/artifacts/${output}")
        set_tests_properties(${scenario}_installed_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT ${timeout})
    endfunction()
    add_installed_qt_case(file_checkpoint 160)
    add_installed_qt_case(lifecycle_observers 120)
    add_installed_qt_case(workspace_read 160)
    add_test(NAME chat_queue_keyboard_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/chat_queue/run-isolated.sh"
        "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" "${CMAKE_INSTALL_FULL_LIBEXECDIR}/gxde-aios/host"
        $<TARGET_FILE:portal_drag_source> "${GXDE_GXTK7_QML_ROOT}" "$<TARGET_SONAME_FILE:GxdeBernese::Qt6>"
        "${CMAKE_BINARY_DIR}/artifacts/chat-queue-keyboard")
    set_tests_properties(chat_queue_keyboard_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 120)
    add_test(NAME model_context_window_installed_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/context_window/run-isolated.sh"
        "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" "${CMAKE_INSTALL_FULL_LIBEXECDIR}/gxde-aios/host"
        "${GXDE_GXTK7_QML_ROOT}" "$<TARGET_SONAME_FILE:GxdeBernese::Qt6>"
        "${CMAKE_BINARY_DIR}/artifacts/model-context-window")
    set_tests_properties(model_context_window_installed_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 260)
    add_test(NAME native_balance_panel_focus_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/kit_focus/run-isolated.sh"
        "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" "${CMAKE_INSTALL_FULL_LIBEXECDIR}/gxde-aios/host"
        "${GXDE_GXTK7_QML_ROOT}" "$<TARGET_SONAME_FILE:GxdeBernese::Qt6>"
        "${CMAKE_BINARY_DIR}/artifacts/native-panel-focus")
    set_tests_properties(native_balance_panel_focus_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 110)
    add_test(NAME native_panel_options_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/panel_options/run-isolated.sh"
        "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" "${CMAKE_INSTALL_FULL_LIBEXECDIR}/gxde-aios/host"
        "${GXDE_GXTK7_QML_ROOT}" "$<TARGET_SONAME_FILE:GxdeBernese::Qt6>"
        "${CMAKE_BINARY_DIR}/artifacts/native-panel-options")
    set_tests_properties(native_panel_options_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 150)
    set(GXDE_TEST_READING_USAGE_PLUGIN "" CACHE PATH "Local dsh-go-example-usage package for the installed panel reading test")
    if(GXDE_TEST_READING_USAGE_PLUGIN)
        add_test(NAME native_panel_reading_x11 COMMAND bash
            "${CMAKE_CURRENT_SOURCE_DIR}/panel_reading/run-isolated.sh"
            "${CMAKE_INSTALL_FULL_BINDIR}/gxde-aios-desktop" "${CMAKE_INSTALL_FULL_LIBEXECDIR}/gxde-aios/host"
            "${GXDE_TEST_READING_USAGE_PLUGIN}" "${GXDE_GXTK7_QML_ROOT}" "$<TARGET_SONAME_FILE:GxdeBernese::Qt6>"
            "${CMAKE_BINARY_DIR}/artifacts/native-panel-reading")
        set_tests_properties(native_panel_reading_x11 PROPERTIES LABELS "integration;private-x11;installation" TIMEOUT 270)
    endif()
endif()

# Opt in with a built stock distribution that provides the Workspace native action.
set(GXDE_TEST_PLUGIN_ACTION_RUNTIME "" CACHE PATH "DSH runtime for the Workspace native-action test")
if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND GXDE_TEST_PLUGIN_ACTION_RUNTIME)
    add_test(NAME workspace_plugin_action_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/plugin_action/window.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --runtime "${GXDE_TEST_PLUGIN_ACTION_RUNTIME}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/workspace-plugin-action")
    set_tests_properties(workspace_plugin_action_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 220)
    add_test(NAME workspace_plugin_action_stale_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/plugin_action/window.py" --stale --app $<TARGET_FILE:gxde-aios-desktop>
        --runtime "${GXDE_TEST_PLUGIN_ACTION_RUNTIME}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/workspace-plugin-action-stale")
    set_tests_properties(workspace_plugin_action_stale_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 220)
    add_executable(tst_panel_catalog_gap plugin_action/catalog_gap.cpp)
    target_link_libraries(tst_panel_catalog_gap PRIVATE gxde_app Qt6::Test)
    add_test(NAME workspace_plugin_catalog_gap_x11 COMMAND bash
        "${CMAKE_CURRENT_SOURCE_DIR}/plugin_action/catalog-gap.sh" $<TARGET_FILE:tst_panel_catalog_gap>
        "${GXDE_TEST_PLUGIN_ACTION_RUNTIME}" "${CMAKE_CURRENT_SOURCE_DIR}/plugin_action/host.mjs")
    set_tests_properties(workspace_plugin_catalog_gap_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 65)
endif()

# Optional real-host check: explicitly select the installed pinned runtime. The
# normal suite is offline and never requires an account, LLM or Node installation.
set(GXDE_TEST_DSH_NODE "" CACHE FILEPATH "Node executable compatible with the DSH host")
set(GXDE_TEST_DSH_ENTRY "" CACHE FILEPATH "Installed @deepseek-ai/dsh/lib/bin.js")
set(GXDE_TEST_REMOTE_ENTRY "" CACHE FILEPATH "Installed ds-harness-remote/dist/index.js")
if(GXDE_TEST_DSH_NODE OR GXDE_TEST_DSH_ENTRY OR GXDE_TEST_REMOTE_ENTRY)
    foreach(path GXDE_TEST_DSH_NODE GXDE_TEST_DSH_ENTRY GXDE_TEST_REMOTE_ENTRY)
        if(NOT EXISTS "${${path}}")
            message(FATAL_ERROR "Missing real-host test dependency: ${path}")
        endif()
    endforeach()
    add_executable(tst_live tst_live.cpp)
    target_link_libraries(tst_live PRIVATE gxde_desktop_core Qt6::Test)
    add_test(NAME live_dsh COMMAND tst_live)
    set_tests_properties(live_dsh PROPERTIES TIMEOUT 55 ENVIRONMENT
        "QT_QPA_PLATFORM=offscreen;GXDE_TEST_DSH_NODE=${GXDE_TEST_DSH_NODE};GXDE_TEST_DSH_ENTRY=${GXDE_TEST_DSH_ENTRY};GXDE_TEST_REMOTE_ENTRY=${GXDE_TEST_REMOTE_ENTRY}")
endif()

# Private X11 integration is separate from the offscreen regression tests. No GUI or network fallback.
if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND GXDE_TEST_DSH_NODE)
    add_executable(balance_refresh_fixture balance_refresh_fixture.cpp)
    target_link_libraries(balance_refresh_fixture PRIVATE Qt6::Widgets)
    add_test(NAME balance_native_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/balance_x11.py" --app $<TARGET_FILE:gxde-aios-desktop> --node "${GXDE_TEST_DSH_NODE}"
        --host "${CMAKE_SOURCE_DIR}/../gxde-aios-plugins/test/balance-ui-host.mjs"
        --refresh-fixture $<TARGET_FILE:balance_refresh_fixture>
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/balance")
    set_tests_properties(balance_native_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 200)
    set(GXDE_TEST_FETCH_SOURCE_HOST "${CMAKE_SOURCE_DIR}/../gxde-aios-plugins/test/fetch-display-host.mjs" CACHE FILEPATH "Loopback web_fetch source receipt host")
    add_test(NAME web_fetch_source_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/attachments/fetch_source_window.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --source $<TARGET_FILE:portal_drag_source> --node "${GXDE_TEST_DSH_NODE}" --host "${GXDE_TEST_FETCH_SOURCE_HOST}"
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/web-fetch-source")
    set_tests_properties(web_fetch_source_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 200)
    add_test(NAME workspace_read_approval_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/workspace_read_approval_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --source $<TARGET_FILE:portal_drag_source> --node "${GXDE_TEST_DSH_NODE}"
        --host "${CMAKE_SOURCE_DIR}/../gxde-aios-plugins/packages/workspace/test/read-approval-host.mjs"
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/workspace-read-approval")
    set_tests_properties(workspace_read_approval_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 180)
    if(NOT GXDE_DSH_RUNTIME_DIR)
        add_test(NAME mcp_stdio_settings_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/f115/settings_x11.py"
            --app $<TARGET_FILE:gxde-aios-desktop> --node "${GXDE_TEST_DSH_NODE}" --cli "${GXDE_TEST_DSH_ENTRY}"
            --qml-import "${GXDE_GXTK7_QML_ROOT}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/f115")
        set_tests_properties(mcp_stdio_settings_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 250)
    endif()
    add_test(NAME chat_welcome_transition_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/welcome_transition_x11.py"
        --app $<TARGET_FILE:gxde-aios-desktop> --helper $<TARGET_FILE:portal_drag_source>
        --qml-import "${GXDE_GXTK7_QML_ROOT}" --scope "${GXDE_CONTRACTS_DIR}/checks/session-scope"
        --artifacts "${CMAKE_BINARY_DIR}/artifacts/welcome-transition")
    set_tests_properties(chat_welcome_transition_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 145)
    add_test(NAME chat_plain_paste_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/plain_paste_x11.py"
        --app $<TARGET_FILE:gxde-aios-desktop> --helper $<TARGET_FILE:portal_drag_source>
        --scope "${GXDE_CONTRACTS_DIR}/checks/session-scope" --artifacts "${CMAKE_BINARY_DIR}/artifacts/plain-paste")
    set_tests_properties(chat_plain_paste_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 90)
    set(GXDE_TEST_MARKDOWN_FIXTURE "" CACHE PATH "Retained normal, stopped and error native Markdown receipts for the private F011 check")
    if(GXDE_TEST_MARKDOWN_FIXTURE)
        add_test(NAME chat_markdown_presentation_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/markdown_presentation_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
            --clipboard-reader $<TARGET_FILE:portal_drag_source> --fixture-dir "${GXDE_TEST_MARKDOWN_FIXTURE}"
            --artifacts "${CMAKE_BINARY_DIR}/artifacts/markdown-presentation")
        set_tests_properties(chat_markdown_presentation_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 155)
    endif()
    find_program(GXDE_TEST_DUNST NAMES dunst DOC "Real notification frontend for the isolated F021 test")
    if(gxde_native_notifications AND GXDE_TEST_DUNST)
        foreach(scenario live expired)
            add_test(NAME approval_notification_${scenario}_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/notification_navigation_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
                --dunst "${GXDE_TEST_DUNST}" --scope "${GXDE_CONTRACTS_DIR}/checks/session-scope" --case "${scenario}"
                --artifacts "${CMAKE_BINARY_DIR}/artifacts/approval-notification")
            set_tests_properties(approval_notification_${scenario}_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 150)
        endforeach()
    endif()
    # This source/developer witness deliberately uses legacy Node/CLI overrides.
    # Managed builds instead require their own installed runtime, even in tests.
    if(NOT GXDE_DSH_MANAGED_RUNTIME)
        add_test(NAME owned_engine_restart_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/owned_restart_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
            --node "${GXDE_TEST_DSH_NODE}" --cli "${GXDE_TEST_DSH_ENTRY}"
            --artifacts "${CMAKE_BINARY_DIR}/artifacts/owned-engine-restart")
        set_tests_properties(owned_engine_restart_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 160)
    endif()
    add_test(NAME chat_capacity_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/context_capacity_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --node "${GXDE_TEST_DSH_NODE}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/chat-capacity")
    set_tests_properties(chat_capacity_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 125)
    add_test(NAME model_request_settings_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/model_request_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --node "${GXDE_TEST_DSH_NODE}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/model-request-settings")
    set_tests_properties(model_request_settings_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 140)
    add_test(NAME chat_accounting_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/accounting_x11.py" --app $<TARGET_FILE:gxde-aios-desktop>
        --node "${GXDE_TEST_DSH_NODE}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/chat-accounting")
    set_tests_properties(chat_accounting_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 120)
    set(GXDE_TEST_PORTAL_HOST "${CMAKE_SOURCE_DIR}/../gxde-aios-plugins/test/portal-host-cli.mjs" CACHE FILEPATH "W3 loopback-only native DSH attachment receiver")
    if(GXDE_TEST_PORTAL_HOST)
        find_program(GXDE_ATTACHMENT_PYTHON NAMES python3 HINTS /usr/bin REQUIRED)
        add_test(NAME portal_attachments_x11 COMMAND "${GXDE_ATTACHMENT_PYTHON}" "${CMAKE_CURRENT_SOURCE_DIR}/attachments/verify.py"
            --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
            --node "${GXDE_TEST_DSH_NODE}" --receiver "${GXDE_TEST_PORTAL_HOST}"
            --fixture "${GXDE_CONTRACTS_DIR}/attachments" --artifacts "${CMAKE_BINARY_DIR}/artifacts/attachments")
        set_tests_properties(portal_attachments_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 150)
        add_test(NAME chat_image_paste_x11 COMMAND "${GXDE_ATTACHMENT_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/attachments/verify.py"
            --scenario clipboard --app $<TARGET_FILE:gxde-aios-desktop> --source $<TARGET_FILE:portal_drag_source>
            --node "${GXDE_TEST_DSH_NODE}" --receiver "${GXDE_TEST_PORTAL_HOST}"
            --fixture "${GXDE_CONTRACTS_DIR}/attachments" --artifacts "${CMAKE_BINARY_DIR}/artifacts/image-paste")
        set_tests_properties(chat_image_paste_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 90)
        set(GXDE_TEST_HISTORY_CLI "${CMAKE_SOURCE_DIR}/../gxde-aios-plugins/node_modules/.bin/gxde-chat-history" CACHE FILEPATH "Installed W3 local archive executable")
        set(GXDE_TEST_HISTORY_FIXTURE "${CMAKE_SOURCE_DIR}/../gxde-aios-plugins/packages/workspace/fixtures/chat-recovery-v1.json" CACHE FILEPATH "W3 CC0 legacy chat archive")
        if(EXISTS "${GXDE_TEST_HISTORY_CLI}" AND EXISTS "${GXDE_TEST_HISTORY_FIXTURE}")
            add_executable(tst_legacy_history tst_legacy_history.cpp)
            target_link_libraries(tst_legacy_history PRIVATE gxde_desktop_core Qt6::Test)
            add_test(NAME legacy_history_integrity COMMAND tst_legacy_history)
            set_tests_properties(legacy_history_integrity PROPERTIES TIMEOUT 45 ENVIRONMENT
                "QT_QPA_PLATFORM=offscreen;GXDE_TEST_HISTORY_CLI=${GXDE_TEST_HISTORY_CLI};GXDE_TEST_HISTORY_FIXTURE=${GXDE_TEST_HISTORY_FIXTURE}")
            set(GXDE_TEST_HISTORY_HOST "${CMAKE_SOURCE_DIR}/../gxde-aios-plugins/test/portal-host.mjs" CACHE FILEPATH "W3 host with native session observation")
            add_test(NAME legacy_history_x11 COMMAND "${GXDE_ATTACHMENT_PYTHON}" -B "${CMAKE_CURRENT_SOURCE_DIR}/legacy_history_x11.py"
                --app $<TARGET_FILE:gxde-aios-desktop> --node "${GXDE_TEST_DSH_NODE}" --receiver "${GXDE_TEST_HISTORY_HOST}"
                --clipboard-reader $<TARGET_FILE:portal_drag_source>
                --fixture "${GXDE_TEST_HISTORY_FIXTURE}" --history-cli "${GXDE_TEST_HISTORY_CLI}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/legacy-history")
            set_tests_properties(legacy_history_x11 PROPERTIES LABELS "integration;private-x11" TIMEOUT 180)
        endif()
    endif()
endif()

set(GXDE_TEST_F115_INSTALLED_PREFIX "" CACHE PATH "Installed desktop and stock managed DSH for MCP stdio settings acceptance")
if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND GXDE_TEST_F115_INSTALLED_PREFIX)
    set(f115_install "${GXDE_TEST_F115_INSTALLED_PREFIX}")
    set(f115_host "${f115_install}/${CMAKE_INSTALL_LIBEXECDIR}/gxde-aios/host")
    add_test(NAME mcp_stdio_settings_installed_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/f115/settings_x11.py"
        --app "${f115_install}/${CMAKE_INSTALL_BINDIR}/gxde-aios-desktop"
        --node "${f115_host}/node_modules/node/bin/node" --entry "${f115_host}/scripts/start-host.mjs"
        --cli "${f115_host}/node_modules/@deepseek-ai/dsh/lib/bin.js"
        --qml-import "${GXDE_GXTK7_QML_ROOT}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/f115-installed")
    set_tests_properties(mcp_stdio_settings_installed_x11 PROPERTIES LABELS "integration;private-x11;installed" TIMEOUT 250)
    foreach(failure IN ITEMS exit diagnostic)
        add_test(NAME mcp_stdio_startup_${failure}_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/f115/settings_x11.py" --startup-failure "${failure}"
            --app "${f115_install}/${CMAKE_INSTALL_BINDIR}/gxde-aios-desktop"
            --node "${f115_host}/node_modules/node/bin/node" --entry "${f115_host}/scripts/start-host.mjs"
            --cli "${f115_host}/node_modules/@deepseek-ai/dsh/lib/bin.js"
            --qml-import "${GXDE_GXTK7_QML_ROOT}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/f115-${failure}")
        set_tests_properties(mcp_stdio_startup_${failure}_x11 PROPERTIES LABELS "integration;private-x11;installed" TIMEOUT 250)
    endforeach()
    foreach(change IN ITEMS repair remove chat)
        add_test(NAME mcp_stdio_pair_${change}_x11 COMMAND "${GXDE_PREFERENCE_PYTHON}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/f115/settings_x11.py" --pair "${change}"
            --app "${f115_install}/${CMAKE_INSTALL_BINDIR}/gxde-aios-desktop"
            --node "${f115_host}/node_modules/node/bin/node" --entry "${f115_host}/scripts/start-host.mjs"
            --cli "${f115_host}/node_modules/@deepseek-ai/dsh/lib/bin.js"
            --qml-import "${GXDE_GXTK7_QML_ROOT}" --artifacts "${CMAKE_BINARY_DIR}/artifacts/f115-pair-${change}")
        set_tests_properties(mcp_stdio_pair_${change}_x11 PROPERTIES LABELS "integration;private-x11;installed" TIMEOUT 250)
    endforeach()
endif()
