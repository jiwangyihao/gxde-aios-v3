cmake_minimum_required(VERSION 3.22)
project(account_receipt_fault_checks LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
find_package(Qt6 6.8.2 REQUIRED COMPONENTS Core Gui Network WebSockets Test)

# Only the production account controller and its transport dependencies; no whole desktop build.
set(desktop_src "${CMAKE_CURRENT_LIST_DIR}/../../src")
add_executable(account_receipt_fault
    tst_receipt_fault.cpp
    "${desktop_src}/preferences/AccountSettings.cpp" "${desktop_src}/preferences/AccountSettings.h"
    "${desktop_src}/net/DshTransport.cpp" "${desktop_src}/net/DshTransport.h"
    "${desktop_src}/input/SelectedFilePolicy.cpp" "${desktop_src}/input/SelectedFilePolicy.h")
target_include_directories(account_receipt_fault PRIVATE "${desktop_src}" "${CMAKE_CURRENT_LIST_DIR}/..")
target_link_libraries(account_receipt_fault PRIVATE Qt6::Core Qt6::Gui Qt6::Network Qt6::WebSockets Qt6::Test)
enable_testing()
add_test(NAME account_receipt_fault COMMAND account_receipt_fault)
set_tests_properties(account_receipt_fault PROPERTIES LABELS "unit;fault-injection;not-native-host" TIMEOUT 10)
