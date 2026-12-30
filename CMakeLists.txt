cmake_minimum_required(VERSION 3.16)
project(mixsim LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(mixsim src/main.cpp)
target_include_directories(mixsim PRIVATE src)

enable_testing()
add_executable(core_test tests/core_test.cpp)
target_include_directories(core_test PRIVATE src)
add_test(NAME core_test COMMAND core_test)
