#[[

  Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
  de Barcelona (UAB).
  
  This work is licensed under the terms of the MIT license.
  For a copy, see <https://opensource.org/licenses/MIT>.

]]

include (FetchContent)

set (CARLA_DEPENDENCIES_PENDING)

macro (carla_git_dependency_add NAME TAG ARCHIVE_URL GIT_URL)
  carla_message ("Cloning ${NAME}...")
  FetchContent_Declare (
    ${NAME}
    GIT_REPOSITORY ${GIT_URL}
    GIT_TAG ${TAG}
    GIT_SUBMODULES_RECURSE ON
    GIT_SHALLOW ON
    GIT_PROGRESS ON
    EXCLUDE_FROM_ALL SYSTEM OVERRIDE_FIND_PACKAGE
    ${ARGN}
  )
  list (APPEND CARLA_DEPENDENCIES_PENDING ${NAME})
endmacro ()

macro (carla_download_dependency_add NAME TAG ARCHIVE_URL GIT_URL)
  carla_message ("Downloading ${NAME}...")
  FetchContent_Declare (
    ${NAME}
    URL ${ARCHIVE_URL}
    EXCLUDE_FROM_ALL SYSTEM OVERRIDE_FIND_PACKAGE
    ${ARGN}
  )
  list (APPEND CARLA_DEPENDENCIES_PENDING ${NAME})
endmacro ()

macro (carla_dependency_add NAME TAG ARCHIVE_URL GIT_URL)
  if (PREFER_CLONE)
    carla_git_dependency_add (${NAME} ${TAG} ${ARCHIVE_URL} ${GIT_URL} ${ARGN})
  else ()
    carla_download_dependency_add (${NAME} ${TAG} ${ARCHIVE_URL} ${GIT_URL} ${ARGN})
  endif ()
endmacro ()

macro (carla_dependencies_make_available)
  FetchContent_MakeAvailable (
    ${CARLA_DEPENDENCIES_PENDING})
  set (CARLA_DEPENDENCIES_PENDING)
endmacro ()

macro (carla_dependency_option NAME VALUE)
  set (${NAME} ${VALUE} CACHE INTERNAL "")
endmacro ()



# ==== SQLITE3 ====

set (THREADS_PREFER_PTHREAD_FLAG ON)
find_package (Threads REQUIRED)

string (REPLACE "." "" CARLA_SQLITE_TAG ${CARLA_SQLITE_VERSION})

carla_message ("Downloading sqlite3...")
FetchContent_Declare (
  sqlite3
  URL https://www.sqlite.org/${CARLA_SQLITE_RELEASE_YEAR}/sqlite-amalgamation-${CARLA_SQLITE_TAG}.zip
  SYSTEM OVERRIDE_FIND_PACKAGE EXCLUDE_FROM_ALL
)
FetchContent_MakeAvailable (sqlite3)

add_library (
  libsqlite3 STATIC
  ${sqlite3_SOURCE_DIR}/sqlite3.h
  ${sqlite3_SOURCE_DIR}/sqlite3.c
)

add_executable (
  sqlite3
  ${sqlite3_SOURCE_DIR}/shell.c
)

if (LINUX)
  target_link_libraries (libsqlite3 PRIVATE ${CMAKE_DL_LIBS})
  target_link_libraries (libsqlite3 PRIVATE Threads::Threads)
  find_library (STD_MATH_LIB m)
  target_link_libraries (libsqlite3 PRIVATE ${STD_MATH_LIB})
endif ()

target_link_libraries (
  sqlite3 PRIVATE
  libsqlite3
)


# ==== ZLIB ====
carla_dependency_option (ZLIB_BUILD_TESTING OFF)
carla_dependency_option (ZLIB_BUILD_SHARED OFF)
carla_dependency_add (
  zlib
  ${CARLA_ZLIB_TAG}
  https://github.com/madler/zlib/archive/refs/tags/${CARLA_ZLIB_TAG}.zip
  https://github.com/madler/zlib.git
  PATCH_COMMAND
    ${CMAKE_COMMAND}
      -DZLIB_SOURCE_DIR=<SOURCE_DIR>
      -P${CMAKE_CURRENT_LIST_DIR}/DisableZlibCPack.cmake
)
carla_dependencies_make_available ()
if (NOT TARGET ZLIB::ZLIB)
  add_library (ZLIB::ZLIB ALIAS zlibstatic)
endif ()
include_directories (
  ${zlib_SOURCE_DIR}
  ${zlib_BINARY_DIR}
) # @TODO HACK

if (WIN32)
  carla_dependency_option (ZLIB_LIBRARY ${zlib_BINARY_DIR}/zs${CARLA_DEBUG_AFFIX}.lib)
else ()
  carla_dependency_option (ZLIB_LIBRARY ${zlib_BINARY_DIR}/libz.a)
endif ()
carla_dependency_option (ZLIB_INCLUDE_DIRS "${zlib_SOURCE_DIR};${zlib_BINARY_DIR}")
carla_dependency_option (ZLIB_LIBRARIES ${ZLIB_LIBRARY})



# ==== LIBPNG ====
carla_dependency_option (PNG_SHARED OFF)
carla_dependency_option (PNG_STATIC ON)
if (APPLE)
  carla_dependency_option (PNG_FRAMEWORK OFF)
endif ()
carla_dependency_option (PNG_TESTS OFF)
carla_dependency_option (PNG_TOOLS OFF)
carla_dependency_option (PNG_DEBUG OFF)
carla_dependency_option (PNG_HARDWARE_OPTIMIZATIONS ON)
carla_dependency_add (
  libpng
  ${CARLA_LIBPNG_TAG}
  https://github.com/pnggroup/libpng/archive/refs/tags/${CARLA_LIBPNG_TAG}.zip
  https://github.com/pnggroup/libpng.git
)
carla_dependencies_make_available ()
include_directories (
  ${libpng_SOURCE_DIR}
  ${libpng_BINARY_DIR}
) # @TODO HACK



# ==== LIBJPEG-TURBO / LIBTIFF ====
# Both build through ExternalProject: libjpeg-turbo refuses add_subdirectory().
# Each one becomes an INTERFACE target that carries its include dir, libraries and build order.

include (ExternalProject)

set (CARLA_IMAGE_LIBRARY_TARGETS)
set (CARLA_IMAGE_INCLUDE_DIRS)
set (CARLA_IMAGE_LIBRARIES)

set (
  CARLA_IMAGE_EXTERNAL_PROJECT_CMAKE_ARGS
  -DCMAKE_BUILD_TYPE=${CMAKE_BUILD_TYPE}
  -DCMAKE_C_COMPILER=${CMAKE_C_COMPILER}
  -DCMAKE_CXX_COMPILER=${CMAKE_CXX_COMPILER}
  -DCMAKE_TOOLCHAIN_FILE=${CMAKE_TOOLCHAIN_FILE}
  -DCARLA_UNREAL_ENGINE_PATH=${CARLA_UNREAL_ENGINE_PATH}
  -DCMAKE_POSITION_INDEPENDENT_CODE=ON
  -DCMAKE_MSVC_RUNTIME_LIBRARY=${CMAKE_MSVC_RUNTIME_LIBRARY}
  -DCMAKE_POLICY_DEFAULT_CMP0091=NEW
  -DCMAKE_INSTALL_PREFIX=<INSTALL_DIR>
  -DCMAKE_INSTALL_LIBDIR=lib
  -DBUILD_SHARED_LIBS=OFF
)

macro (carla_image_library NAME EXTERNAL_TARGET INSTALL_DIR)
  file (MAKE_DIRECTORY ${INSTALL_DIR}/include)
  add_library (${NAME} INTERFACE)
  target_include_directories (${NAME} SYSTEM INTERFACE ${INSTALL_DIR}/include)
  target_link_libraries (${NAME} INTERFACE ${ARGN})
  add_dependencies (${NAME} ${EXTERNAL_TARGET})
  list (APPEND CARLA_IMAGE_LIBRARY_TARGETS ${NAME})
  list (APPEND CARLA_IMAGE_INCLUDE_DIRS ${INSTALL_DIR}/include)
  list (APPEND CARLA_IMAGE_LIBRARIES ${ARGN})
endmacro ()

if (jpeg IN_LIST LIBCARLA_IMAGE_SUPPORTED_FORMATS)
  set (CARLA_LIBJPEG_TURBO_INSTALL_DIR ${CMAKE_BINARY_DIR}/_deps/libjpeg-turbo-install)
  if (WIN32)
    set (CARLA_LIBJPEG_TURBO_LIBRARY ${CARLA_LIBJPEG_TURBO_INSTALL_DIR}/lib/jpeg-static.lib)
  else ()
    set (CARLA_LIBJPEG_TURBO_LIBRARY ${CARLA_LIBJPEG_TURBO_INSTALL_DIR}/lib/libjpeg.a)
  endif ()
  if (PREFER_CLONE)
    set (CARLA_LIBJPEG_TURBO_SOURCE
      GIT_REPOSITORY https://github.com/libjpeg-turbo/libjpeg-turbo.git
      GIT_TAG ${CARLA_LIBJPEG_TURBO_TAG}
      GIT_SHALLOW ON)
  else ()
    set (CARLA_LIBJPEG_TURBO_SOURCE
      URL https://github.com/libjpeg-turbo/libjpeg-turbo/archive/refs/tags/${CARLA_LIBJPEG_TURBO_TAG}.zip)
  endif ()
  carla_message ("Adding libjpeg-turbo...")
  ExternalProject_Add (
    libjpeg-turbo-external
    ${CARLA_LIBJPEG_TURBO_SOURCE}
    PREFIX ${CMAKE_BINARY_DIR}/_deps/libjpeg-turbo
    INSTALL_DIR ${CARLA_LIBJPEG_TURBO_INSTALL_DIR}
    CMAKE_ARGS
      ${CARLA_IMAGE_EXTERNAL_PROJECT_CMAKE_ARGS}
      -DENABLE_SHARED=OFF
      -DENABLE_STATIC=ON
      -DWITH_TURBOJPEG=OFF
      -DWITH_TOOLS=OFF
      -DWITH_TESTS=OFF
    BUILD_BYPRODUCTS ${CARLA_LIBJPEG_TURBO_LIBRARY}
    EXCLUDE_FROM_ALL ON
  )
  carla_image_library (
    carla-libjpeg
    libjpeg-turbo-external
    ${CARLA_LIBJPEG_TURBO_INSTALL_DIR}
    ${CARLA_LIBJPEG_TURBO_LIBRARY}
  )
endif ()

if (tiff IN_LIST LIBCARLA_IMAGE_SUPPORTED_FORMATS)
  set (CARLA_LIBTIFF_INSTALL_DIR ${CMAKE_BINARY_DIR}/_deps/libtiff-install)
  if (WIN32)
    set (CARLA_LIBTIFF_LIBRARIES
      ${CARLA_LIBTIFF_INSTALL_DIR}/lib/tiffxx.lib
      ${CARLA_LIBTIFF_INSTALL_DIR}/lib/tiff.lib)
  else ()
    set (CARLA_LIBTIFF_LIBRARIES
      ${CARLA_LIBTIFF_INSTALL_DIR}/lib/libtiffxx.a
      ${CARLA_LIBTIFF_INSTALL_DIR}/lib/libtiff.a)
  endif ()
  if (PREFER_CLONE)
    set (CARLA_LIBTIFF_SOURCE
      GIT_REPOSITORY https://gitlab.com/libtiff/libtiff.git
      GIT_TAG ${CARLA_LIBTIFF_TAG}
      GIT_SHALLOW ON)
  else ()
    set (CARLA_LIBTIFF_SOURCE
      URL https://download.osgeo.org/libtiff/tiff-${CARLA_LIBTIFF_VERSION}.tar.gz)
  endif ()
  carla_message ("Adding libtiff...")
  # Every optional codec is off, so the build never picks up a system library.
  ExternalProject_Add (
    libtiff-external
    ${CARLA_LIBTIFF_SOURCE}
    PREFIX ${CMAKE_BINARY_DIR}/_deps/libtiff
    INSTALL_DIR ${CARLA_LIBTIFF_INSTALL_DIR}
    CMAKE_ARGS
      ${CARLA_IMAGE_EXTERNAL_PROJECT_CMAKE_ARGS}
      -Dtiff-tools=OFF
      -Dtiff-tests=OFF
      -Dtiff-contrib=OFF
      -Dtiff-docs=OFF
      -Dtiff-cxx=ON
      -Dtiff-opengl=OFF
      -Dsphinx=OFF
      -Dld-version-script=OFF
      -Dzlib=OFF
      -Dlibdeflate=OFF
      -Dpixarlog=OFF
      -Djpeg=OFF
      -Dold-jpeg=OFF
      -Djbig=OFF
      -Dlerc=OFF
      -Dlzma=OFF
      -Dzstd=OFF
      -Dwebp=OFF
    BUILD_BYPRODUCTS ${CARLA_LIBTIFF_LIBRARIES}
    EXCLUDE_FROM_ALL ON
  )
  carla_image_library (
    carla-libtiff
    libtiff-external
    ${CARLA_LIBTIFF_INSTALL_DIR}
    ${CARLA_LIBTIFF_LIBRARIES}
  )
endif ()



# ==== RTKLIB ====
# The GNSS sensor's satellite model reads RINEX navigation files, computes
# satellite positions and solves the receiver position (single point
# positioning) with RTKLIB (BSD 2-clause). Only the sources readrnx() and
# pntpos() need are built; RTKLIB's own CMake project (a shared library and
# its applications) is not used.

carla_message ("Downloading rtklib...")
FetchContent_Declare (
  rtklib
  URL https://github.com/rtklibexplorer/RTKLIB/archive/refs/tags/${CARLA_RTKLIB_TAG}.zip
  SOURCE_SUBDIR carla-unused
  PATCH_COMMAND
    ${CMAKE_COMMAND}
      -DRTKLIB_SOURCE_DIR=<SOURCE_DIR>
      -P${CMAKE_CURRENT_LIST_DIR}/PatchRtklib.cmake
  SYSTEM OVERRIDE_FIND_PACKAGE EXCLUDE_FROM_ALL
)
FetchContent_MakeAvailable (rtklib)

add_library (
  rtklib STATIC
  ${rtklib_SOURCE_DIR}/src/rtklib.h
  ${rtklib_SOURCE_DIR}/src/rtkcmn.c
  ${rtklib_SOURCE_DIR}/src/pntpos.c
  ${rtklib_SOURCE_DIR}/src/rinex.c
  ${rtklib_SOURCE_DIR}/src/ephemeris.c
  ${rtklib_SOURCE_DIR}/src/preceph.c
  ${rtklib_SOURCE_DIR}/src/sbas.c
  ${rtklib_SOURCE_DIR}/src/ionex.c
  ${rtklib_SOURCE_DIR}/src/trace.c
)
set_target_properties (rtklib PROPERTIES C_STANDARD 99 POSITION_INDEPENDENT_CODE ON)
target_include_directories (rtklib SYSTEM PUBLIC ${rtklib_SOURCE_DIR}/src)
# The constellations are compiled in: the definitions change MAXSAT and the
# layout of RTKLIB's structures, so every user of rtklib.h needs them.
# GLONASS is not simulated (its records are skipped when reading), but
# without ENAGLO rinex.c declares zero-length arrays, which MSVC rejects.
target_compile_definitions (rtklib PUBLIC ENAGLO ENAGAL ENAQZS ENACMP)
if (WIN32)
  # Static library: without WIN_STATIC rtklib.h declares dllimport.
  target_compile_definitions (rtklib PUBLIC WIN32 WIN_STATIC)
  target_compile_definitions (rtklib PRIVATE _CRT_SECURE_NO_WARNINGS)
  if (MSVC)
    target_compile_options (rtklib PRIVATE /w)
  endif ()
  target_link_libraries (rtklib PUBLIC ws2_32 winmm)
else ()
  target_compile_options (rtklib PRIVATE -w)
  find_library (RTKLIB_MATH_LIB m)
  target_link_libraries (rtklib PUBLIC ${RTKLIB_MATH_LIB} Threads::Threads)
endif ()

# ==== PUGIXML ====
# Keep this verified release archive in sync with the parser regression tests. Linking
# the upstream target avoids compiling a separate embedded copy per LibCarla
# variant while preserving its public include usage requirements.
set (PUGIXML_BUILD_TESTS OFF CACHE INTERNAL "" FORCE)
set (PUGIXML_BUILD_SAMPLES OFF CACHE INTERNAL "" FORCE)
# CARLA's flattened Unreal, Python, and installed-client link paths require a
# concrete archive even when the global build requests shared libraries.
set (PUGIXML_BUILD_SHARED_AND_STATIC_LIBS ON CACHE INTERNAL "" FORCE)
set (PUGIXML_INSTALL OFF CACHE INTERNAL "" FORCE)
if (ENABLE_EXCEPTIONS)
  set (PUGIXML_NO_EXCEPTIONS OFF CACHE INTERNAL "" FORCE)
else ()
  set (PUGIXML_NO_EXCEPTIONS ON CACHE INTERNAL "" FORCE)
endif ()
carla_dependency_add (
  pugixml
  v1.16
  https://github.com/zeux/pugixml/archive/refs/tags/v1.16.tar.gz
  https://github.com/zeux/pugixml.git
  URL_HASH SHA256=357bcab8877dc9943f355d3a72daba1b053238ba955f50fa81586afb65090219
)
carla_dependencies_make_available ()
# Unreal's bundled Clang toolchain does not ship clang-scan-deps.  CARLA
# targets already avoid CMake module scanning; fetched pugixml needs the same
# setting because it is an independent CMake target.
set (CARLA_PUGIXML_TARGET pugixml-static)
set_property (TARGET ${CARLA_PUGIXML_TARGET} PROPERTY CXX_SCAN_FOR_MODULES OFF)



# ==== BOOST ====
set (
  BOOST_INCLUDED_PROJECTS
  asio
  iterator
  python
  date_time
  geometry
  container
  variant2
  gil
)
set (
  BOOST_EXCLUDED_PROJECTS
  # filesystem # <- Boost.GIL links with Boost.filesystem, so we can't remove the dependency yet.
)
carla_dependency_option (BOOST_INCLUDE_LIBRARIES "${BOOST_INCLUDED_PROJECTS}")
carla_dependency_option (BOOST_EXCLUDE_LIBRARIES "${BOOST_EXCLUDED_PROJECTS}")
carla_dependency_option (BOOST_ENABLE_PYTHON ${BUILD_PYTHON_API})
carla_dependency_option (BOOST_ENABLE_MPI OFF)
carla_dependency_option (BOOST_LOCALE_WITH_ICU OFF)
carla_dependency_option (BOOST_LOCALE_WITH_ICONV OFF)
carla_dependency_option (BOOST_GIL_BUILD_EXAMPLES OFF)
carla_dependency_option (BOOST_GIL_BUILD_HEADER_TESTS OFF)
carla_dependency_add(
  boost
  ${CARLA_BOOST_TAG}
  https://github.com/boostorg/boost/releases/download/${CARLA_BOOST_TAG}/${CARLA_BOOST_TAG}-cmake.zip
  https://github.com/boostorg/boost.git
)



# ==== EIGEN ====
carla_dependency_option (EIGEN_BUILD_PKGCONFIG OFF)
carla_dependency_option (BUILD_TESTING OFF)
carla_dependency_option (EIGEN_BUILD_DOC OFF)
carla_dependency_add (
  eigen
  ${CARLA_EIGEN_TAG}
  https://gitlab.com/libeigen/eigen/-/archive/${CARLA_EIGEN_TAG}/eigen-${CARLA_EIGEN_TAG}.tar.gz
  https://gitlab.com/libeigen/eigen.git
)



# ==== RPCLIB ====
carla_dependency_option (RPCLIB_BUILD_TESTS OFF)
carla_dependency_option (RPCLIB_GENERATE_COMPDB OFF)
carla_dependency_option (RPCLIB_BUILD_EXAMPLES OFF)
carla_dependency_option (RPCLIB_ENABLE_LOGGING OFF)
carla_dependency_option (RPCLIB_ENABLE_COVERAGE OFF)
carla_dependency_add (
  rpclib
  ${CARLA_RPCLIB_TAG}
  https://github.com/carla-simulator/rpclib/archive/refs/heads/${CARLA_RPCLIB_TAG}.zip
  https://github.com/carla-simulator/rpclib.git
)



# ==== RECAST ====
carla_dependency_option (RECASTNAVIGATION_BUILDER ON)
carla_dependency_add (
  recastnavigation
  ${CARLA_RECAST_TAG}
  https://github.com/carla-simulator/recastnavigation/archive/refs/heads/${CARLA_RECAST_TAG}.zip
  https://github.com/carla-simulator/recastnavigation.git
)



if (BUILD_OSM_WORLD_RENDERER)
  # ==== LUNASVG ====
  carla_dependency_add (
    lunasvg
    ${CARLA_LUNASVG_TAG}
    https://github.com/sammycage/lunasvg/archive/refs/tags/${CARLA_LUNASVG_TAG}.zip
    https://github.com/sammycage/lunasvg.git
  )

  # ==== LIBOSMSCOUT ====
  carla_dependency_add (
    libosmscout
    ${CARLA_LIBOSMSCOUT_TAG}
    https://github.com/Framstag/libosmscout/archive/refs/tags/${CARLA_LIBOSMSCOUT_TAG}.zip
    https://github.com/Framstag/libosmscout.git
  )
endif ()



if (BUILD_LIBCARLA_TESTS)
  # ==== GOOGLETEST ====
  carla_dependency_option (BUILD_GMOCK OFF)
  carla_dependency_option (INSTALL_GTEST OFF)
  carla_dependency_add (
    googletest
    ${CARLA_GTEST_TAG}
    https://github.com/google/googletest/archive/refs/tags/${CARLA_GTEST_TAG}.zip
    https://github.com/google/googletest.git
  )
endif ()

carla_dependencies_make_available ()
