# The installed and test hooks differ only in the executable they launch.
# Quote an absolute path for the template's single-quoted shell string.
string(REPLACE "'" "'\\''" GXDE_K9_EXECUTABLE "${desktop_executable}")
configure_file("${CMAKE_CURRENT_LIST_DIR}/../data/gxde-k9/slimy/gxde-aios-desktop.slimy.in" "${desktop_hook}" @ONLY)
