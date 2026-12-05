# Build/install-time check, not a Debian maintainer script. Verify *before*
# staging anything; a source may have changed after the configure step.
function(_sparky_pin root relative expected)
    set(path "${root}/${relative}")
    file(REAL_PATH "${path}" resolved)
    if(NOT EXISTS "${path}" OR IS_DIRECTORY "${path}" OR NOT resolved STREQUAL path)
        message(FATAL_ERROR "spark.sparky: missing or non-local release file: ${relative}")
    endif()
    file(SHA256 "${path}" actual)
    if(NOT actual STREQUAL expected)
        message(FATAL_ERROR "spark.sparky: release SHA-256 mismatch: ${relative}")
    endif()
endfunction()

function(_sparky_check_release)
    file(REAL_PATH "${CMAKE_CURRENT_FUNCTION_LIST_DIR}" base)
    # Do not let post-configure edits to both the notice and its local approval
    # silently re-authorize the result. This is W2's reviewed pack input, not
    # the shared distribution lock and not a checksum generated from the build.
    _sparky_pin("${base}" spark.sparky.approval.json
        ca12eeb0a3f1ea94e24b84b025242f66b190412dccb6c2a96ee05fc87124472c)
    file(READ "${base}/spark.sparky.approval.json" approval)
    set(runtime_files art/figure.png art/figure-dark.png licenses/ATTRIBUTION.txt)
    string(JSON pin GET "${approval}" manifestSha256)
    _sparky_pin("${base}/spark.sparky" mascot.json "${pin}")
    foreach(relative IN LISTS runtime_files)
        string(JSON pin GET "${approval}" files "${relative}")
        _sparky_pin("${base}/spark.sparky" "${relative}" "${pin}")
    endforeach()
    # The loader's approved files must not include these large non-runtime originals.
    # Their separately approved source digests also appear in the pinned attribution notice.
    _sparky_pin("${base}/spark.sparky" originals/figure.png
        f9e18921576754621257375dad0b76b8b3a035d5a14ab091dde8df0163376b4b)
    _sparky_pin("${base}/spark.sparky" originals/figure-dark.png
        f1fbbc1ea73e76ee4b488f9cf7236b7010a8b90932a351dba5ac0acd23bcd04d)
endfunction()

_sparky_check_release()
