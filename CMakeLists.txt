# =============================================================================
# SYNWAVE - CMakeLists.txt
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
cmake_minimum_required(VERSION 3.22)
project(synwave_rf_analyzer VERSION 0.0.5 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(MSVC)
  add_compile_options(/W4 /WX)
else()
  add_compile_options(-Wall -Wextra -Wpedantic -Werror)
endif()

enable_testing()
add_executable(test_levels tests/test_levels.cpp)
target_include_directories(test_levels PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
add_test(NAME test_levels COMMAND test_levels)

add_executable(test_measure tests/test_measure.cpp)
target_include_directories(test_measure PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
add_test(NAME test_measure COMMAND test_measure)

add_executable(test_measure_limits tests/test_measure_limits.cpp)
target_include_directories(test_measure_limits PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
add_test(NAME test_measure_limits COMMAND test_measure_limits)

# Measures tests/parity_cases.txt; tests/test_parity.py compares its numbers with the Python model.
add_executable(measure_cli tests/measure_cli.cpp)
target_include_directories(measure_cli PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
add_test(NAME measure_cli COMMAND measure_cli "${CMAKE_CURRENT_SOURCE_DIR}/tests/parity_cases.txt")

# DAB demodulator: complex samples in, ETI(NI) out. Optimised in every build type, it works on whole recordings.
add_executable(synwave-iq2eti tools/iq2eti.cpp)
add_executable(test_iq2eti tests/test_iq2eti.cpp)
foreach(target synwave-iq2eti test_iq2eti)
  target_include_directories(${target} PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
  if(NOT MSVC)
    target_compile_options(${target} PRIVATE -O3)
  endif()
endforeach()
add_test(NAME test_iq2eti COMMAND test_iq2eti)
