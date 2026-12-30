cmake_minimum_required(VERSION 3.22.1)
project(p2uvc C)

add_library(p2uvc SHARED p2uvc.c)
target_compile_options(p2uvc PRIVATE -O2 -Wall -Wextra)
target_link_options(p2uvc PRIVATE "-Wl,-z,max-page-size=16384")
find_library(log-lib log)
target_link_libraries(p2uvc ${log-lib})
