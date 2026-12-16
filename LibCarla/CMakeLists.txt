project (
  libcarla
  LANGUAGES
    CXX
  VERSION
    ${CARLA_VERSION}
)

set (
  LIBCARLA_SOURCE_PATH
  ${CARLA_WORKSPACE_PATH}/LibCarla/source
)

# Version.h: the release version, the tag at HEAD, or <version>-<commit>.
# Written now so it exists before anything compiles, and again by the
# carla-version target on every build so the commit stays current.
set (CARLA_VERSION_SOURCE ${LIBCARLA_SOURCE_PATH}/carla/Version.h.in)
set (CARLA_VERSION_DESTINATION ${LIBCARLA_SOURCE_PATH}/carla/Version.h)
set (CARLA_VERSION_GIT_DIR ${CARLA_WORKSPACE_PATH})
include (${CARLA_WORKSPACE_PATH}/CMake/CarlaVersion.cmake)
message (STATUS "CARLA version string: ${CARLA_VERSION_STRING}")

carla_add_custom_target (
  carla-version
  "Refresh LibCarla/source/carla/Version.h from git (release version, tag or commit)."
  COMMAND
    ${CMAKE_COMMAND}
    -DCARLA_VERSION=${CARLA_VERSION}
    -DCARLA_RELEASE_VERSION=${CARLA_RELEASE_VERSION}
    -DCARLA_VERSION_GIT_DIR=${CARLA_VERSION_GIT_DIR}
    -DCARLA_VERSION_SOURCE=${CARLA_VERSION_SOURCE}
    -DCARLA_VERSION_DESTINATION=${CARLA_VERSION_DESTINATION}
    -P ${CARLA_WORKSPACE_PATH}/CMake/CarlaVersion.cmake
  BYPRODUCTS
    ${CARLA_VERSION_DESTINATION}
  VERBATIM
)

if (WIN32)

  set (
    WINNT_MACRO_PATH
    ${LIBCARLA_SOURCE_PATH}/util/winnt-macros.txt
  )

  file (
    STRINGS
    ${WINNT_MACRO_PATH}
    WINDOWS_MACRO_LIST
  )

  set (
    GUARD_BEGIN_FILE_TEXT
    ""
  )

  set (
    GUARD_END_FILE_TEXT
    ""
  )

  set (
    MACROS_UNDEF_FILE_TEXT
    ""
  )

  foreach (WINDOWS_MACRO ${WINDOWS_MACRO_LIST})
    string (
      APPEND
      GUARD_BEGIN_FILE_TEXT
      "#pragma push_macro(\"${WINDOWS_MACRO}\")\n"
      "#undef ${WINDOWS_MACRO}\n"
    )
    string (
      APPEND
      GUARD_END_FILE_TEXT
      "#pragma pop_macro(\"${WINDOWS_MACRO}\")\n"
    )
    string (
      APPEND
      MACROS_UNDEF_FILE_TEXT
      "#undef ${WINDOWS_MACRO}\n"
    )
  endforeach ()

  file (
    WRITE
    ${LIBCARLA_SOURCE_PATH}/util/ue-header-guard-begin.h
    ${GUARD_BEGIN_FILE_TEXT}
  )

  file (
    WRITE
    ${LIBCARLA_SOURCE_PATH}/util/ue-header-guard-end.h
    ${GUARD_END_FILE_TEXT}
  )

  file (
    WRITE
    ${LIBCARLA_SOURCE_PATH}/util/windows-macros-undef.h
    ${MACROS_UNDEF_FILE_TEXT}
  )

  set_directory_properties(
    PROPERTIES
    CMAKE_CONFIGURE_DEPENDS
    ${WINNT_MACRO_PATH}
  )

else ()

  file (
    WRITE
    ${LIBCARLA_SOURCE_PATH}/util/ue-header-guard-begin.h
    ""
  )

  file (
    WRITE
    ${LIBCARLA_SOURCE_PATH}/util/ue-header-guard-end.h
    ""
  )

  file (
    WRITE
    ${LIBCARLA_SOURCE_PATH}/util/windows-macros-undef.h
    ""
  )

endif ()



# The OSM to OpenDRIVE converter, shared by the client (the Python API binding)
# and the server (the editor's Digital Twin tool).
file (
  GLOB
  LIBCARLA_SOURCES_OSM2ODR
  ${LIBCARLA_SOURCE_PATH}/osm2odr/*.cpp
)
file (
  GLOB
  LIBCARLA_HEADERS_OSM2ODR
  ${LIBCARLA_SOURCE_PATH}/osm2odr/*.h
)



if (BUILD_CARLA_SERVER)

  file (
    GLOB
    LIBCARLA_SERVER_SOURCES
    ${LIBCARLA_SOURCE_PATH}/carla/Buffer.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/Exception.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/geom/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/gnss/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/opendrive/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/opendrive/parser/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/element/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/general/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/object/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/signal/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/rpc/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/s11n/SensorHeaderSerializer.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/detail/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/detail/tcp/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/multigpu/*.cpp
  )

  if (ENABLE_ROS2)
    file (
      GLOB
      LIBCARLA_SERVER_SOURCES_ROS2
      ${LIBCARLA_SOURCE_PATH}/carla/ros2/*.cpp
    )
    list (
      APPEND
      LIBCARLA_SERVER_SOURCES
      ${LIBCARLA_SERVER_SOURCES_ROS2}
    )
  endif ()

  file (
    GLOB
    LIBCARLA_SERVER_SOURCES_THIRD_PARTY
    ${LIBCARLA_SOURCE_PATH}/third-party/odrSpiral/*.cpp
    ${LIBCARLA_SOURCE_PATH}/third-party/moodycamel/*.cpp
  )

  list (
    APPEND
    LIBCARLA_SERVER_SOURCES_THIRD_PARTY
    ${LIBCARLA_SOURCES_OSM2ODR}
  )

  file (
    GLOB
    LIBCARLA_SERVER_HEADERS
    ${LIBCARLA_SOURCE_PATH}/carla/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/geom/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/gnss/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/opendrive/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/opendrive/parser/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/element/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/general/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/object/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/signal/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/rpc/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/s11n/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/detail/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/low_level/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/multigpu/*.h
    ${LIBCARLA_SOURCE_PATH}/util/*.h
  )
  
  list (
    APPEND
    LIBCARLA_SERVER_HEADERS
    ${LIBCARLA_SOURCE_PATH}/util/winnt-macros.txt
  )

  if (ENABLE_ROS2)
    file (
      GLOB
      LIBCARLA_SERVER_HEADERS_ROS2
      ${LIBCARLA_SOURCE_PATH}/carla/ros2/*.h
    )
    list (
      APPEND
      LIBCARLA_SERVER_HEADERS
      ${LIBCARLA_SERVER_HEADERS_ROS2}
    )
    set (CARLA_ROS2_DEFINITIONS WITH_ROS2)
  endif ()

  if (ENABLE_ROS2_DEMO)
    set (CARLA_ROS2_DEFINITIONS ${CARLA_ROS2_DEFINITIONS} WITH_ROS2_DEMO)
  endif ()

  file (
    GLOB
    LIBCARLA_SERVER_HEADERS_THIRD_PARTY
    ${LIBCARLA_SOURCE_PATH}/third-party/odrSpiral/*.h
    ${LIBCARLA_SOURCE_PATH}/third-party/moodycamel/*.h
  )

  list (
    APPEND
    LIBCARLA_SERVER_HEADERS_THIRD_PARTY
    ${LIBCARLA_HEADERS_OSM2ODR}
  )

  # glibc 2.38+ compat shim (compiled as C11 to avoid __isoc23_strtol redirect)
  set (GLIBC_COMPAT_SOURCE ${LIBCARLA_SOURCE_PATH}/carla/GlibcCompat.c)
  set_source_files_properties (${GLIBC_COMPAT_SOURCE} PROPERTIES LANGUAGE C)

  carla_add_library (
    carla-server
    "Build the CARLA server."
    ${LIBCARLA_SERVER_HEADERS}
    ${LIBCARLA_SERVER_SOURCES}
    ${LIBCARLA_SERVER_HEADERS_THIRD_PARTY}
    ${LIBCARLA_SERVER_SOURCES_THIRD_PARTY}
    ${GLIBC_COMPAT_SOURCE}
  )

  target_link_libraries (
    carla-server PUBLIC
    Boost::asio
    Boost::geometry
    Boost::algorithm
    Boost::assert
    Boost::gil
    RecastNavigation::Recast
    RecastNavigation::Detour
    RecastNavigation::DetourCrowd
    png_static
    zlibstatic
    pugixml::static
    rpc
    rtklib
  )
  
  target_include_directories (
    carla-server PUBLIC
    ${LIBCARLA_SOURCE_PATH}
  )

  target_compile_definitions (
    carla-server PUBLIC
    ${CARLA_COMMON_DEFINITIONS}
    ${CARLA_EXCEPTION_DEFINITIONS}
    ${CARLA_RTTI_DEFINITIONS}
    ${CARLA_ROS2_DEFINITIONS}
  )

  if (ENABLE_ROS2)
    add_dependencies (carla-server carla-ros2-native)
  endif ()

endif ()



if (BUILD_CARLA_CLIENT)

  file (
    GLOB
    LIBCARLA_CLIENT_HEADERS
    ${LIBCARLA_SOURCE_PATH}/carla/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/client/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/client/detail/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/geom/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/gnss/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/image/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/nav/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/opendrive/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/opendrive/parser/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/pointcloud/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/profiler/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/element/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/general/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/object/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/road/signal/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/rpc/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/data/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/s11n/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/detail/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/detail/tcp/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/low_level/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/multigpu/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/trafficmanager/*.h
    ${LIBCARLA_SOURCE_PATH}/carla/agents/navigation/*.h
    ${LIBCARLA_SOURCE_PATH}/util/*.h
  )

  list (
    APPEND
    LIBCARLA_CLIENT_HEADERS
    ${LIBCARLA_SOURCE_PATH}/util/winnt-macros.txt
  )

  if (ENABLE_RSS)
    file (
      GLOB
      LIBCARLA_CLIENT_HEADERS_RSS
      ${LIBCARLA_SOURCE_PATH}/carla/rss/*.h
    )
    list (
      APPEND
      LIBCARLA_CLIENT_HEADERS
      ${LIBCARLA_CLIENT_HEADERS_RSS}
    )
  endif ()

  file (
    GLOB
    LIBCARLA_CLIENT_HEADERS_THIRD_PARTY
    ${LIBCARLA_SOURCE_PATH}/third-party/odrSpiral/*.h
    ${LIBCARLA_SOURCE_PATH}/third-party/moodycamel/*.h
  )

  file (
    GLOB
    LIBCARLA_CLIENT_SOURCES
    ${LIBCARLA_SOURCE_PATH}/carla/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/client/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/client/detail/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/geom/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/gnss/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/image/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/nav/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/opendrive/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/opendrive/parser/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/pointcloud/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/element/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/general/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/object/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/road/signal/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/rpc/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/data/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/sensor/s11n/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/detail/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/detail/tcp/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/streaming/low_level/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/multigpu/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/trafficmanager/*.cpp
    ${LIBCARLA_SOURCE_PATH}/carla/agents/navigation/*.cpp
  )

  if (ENABLE_RSS)
    file (
      GLOB
      LIBCARLA_CLIENT_SOURCES_RSS
      ${LIBCARLA_SOURCE_PATH}/carla/rss/*.cpp
    )
    list (
      APPEND
      LIBCARLA_CLIENT_SOURCES
      ${LIBCARLA_CLIENT_SOURCES_RSS}
    )
  endif ()

  file (
    GLOB
    LIBCARLA_CLIENT_SOURCES_THIRD_PARTY
    ${LIBCARLA_SOURCE_PATH}/third-party/odrSpiral/*.cpp
  )

  list (
    APPEND
    LIBCARLA_CLIENT_SOURCES_THIRD_PARTY
    ${LIBCARLA_SOURCES_OSM2ODR}
  )
  list (
    APPEND
    LIBCARLA_CLIENT_HEADERS_THIRD_PARTY
    ${LIBCARLA_HEADERS_OSM2ODR}
  )

  carla_add_library (
    carla-client
    "Build the CARLA client."
    ${LIBCARLA_CLIENT_HEADERS}
    ${LIBCARLA_CLIENT_SOURCES}
    ${LIBCARLA_CLIENT_HEADERS_THIRD_PARTY}
    ${LIBCARLA_CLIENT_SOURCES_THIRD_PARTY}
  )

  target_link_libraries (
    carla-client PUBLIC
    Boost::asio
    Boost::algorithm
    Boost::geometry
    Boost::assert
    Boost::gil
    RecastNavigation::Recast
    RecastNavigation::Detour
    RecastNavigation::DetourCrowd
    png_static
    zlibstatic
    pugixml::static
    rpc
    rtklib
    ${CARLA_IMAGE_LIBRARY_TARGETS}
  )
  target_include_directories (
    carla-client PUBLIC
    ${LIBCARLA_SOURCE_PATH}
  )

  target_compile_definitions (
    carla-client PUBLIC
    ${CARLA_COMMON_DEFINITIONS}
    ${CARLA_EXCEPTION_DEFINITIONS}
    ${CARLA_RTTI_DEFINITIONS}
  )

  # Install + find_package(Carla) integration — closes #6091.
  #
  # carla-client links a number of vendored static libs (Boost, Recast,
  # png, zlib, rpc) that are not themselves exported. We can't use
  # install(EXPORT ...) for this reason. Instead we install the static
  # archive + public headers + a hand-rolled CarlaConfig.cmake that
  # declares Carla::carla-client as an IMPORTED STATIC target.
  # Downstream consumers also need to provide system equivalents of
  # the vendored deps (Boost, zlib) — see Examples/CppClient/Standalone/
  # README.md for the practical recipe.
  include (GNUInstallDirs)
  include (CMakePackageConfigHelpers)

  install (
    TARGETS carla-client
    ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR}
    LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
  )

  install (
    TARGETS ${CARLA_PUGIXML_TARGET}
    ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR}
    LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
  )

  # The GNSS code links RTKLIB; its header stays private to LibCarla's
  # sources, so only the archive is installed.
  install (
    TARGETS rtklib
    ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR}
    LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
  )

  install (
    FILES
      ${pugixml_SOURCE_DIR}/src/pugiconfig.hpp
      ${pugixml_SOURCE_DIR}/src/pugixml.hpp
    DESTINATION ${CMAKE_INSTALL_INCLUDEDIR}
  )

  install (
    DIRECTORY   ${LIBCARLA_SOURCE_PATH}/carla
    DESTINATION ${CMAKE_INSTALL_INCLUDEDIR}
    FILES_MATCHING
      PATTERN "*.h"
      PATTERN "*.hpp"
      PATTERN "*.inl"
  )

  write_basic_package_version_file (
    ${CMAKE_CURRENT_BINARY_DIR}/CarlaConfigVersion.cmake
    VERSION       ${CARLA_VERSION}
    COMPATIBILITY SameMajorVersion
  )

  string (REPLACE ";" " " CARLA_EXPORTED_DEFINITIONS
    "${CARLA_COMMON_DEFINITIONS};${CARLA_EXCEPTION_DEFINITIONS};${CARLA_RTTI_DEFINITIONS}")

  if (PUGIXML_NO_EXCEPTIONS)
    set (CARLA_PUGIXML_EXPORTED_DEFINITIONS PUGIXML_NO_EXCEPTIONS)
  else ()
    set (CARLA_PUGIXML_EXPORTED_DEFINITIONS)
  endif ()

  configure_package_config_file (
    ${CARLA_WORKSPACE_PATH}/CMake/CarlaConfig.cmake.in
    ${CMAKE_CURRENT_BINARY_DIR}/CarlaConfig.cmake
    INSTALL_DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/Carla
    PATH_VARS CMAKE_INSTALL_INCLUDEDIR CMAKE_INSTALL_LIBDIR
  )

  install (
    FILES
      ${CMAKE_CURRENT_BINARY_DIR}/CarlaConfig.cmake
      ${CMAKE_CURRENT_BINARY_DIR}/CarlaConfigVersion.cmake
    DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/Carla
  )

endif ()



if (BUILD_LIBCARLA_TESTS)

  set (
    LIBCARLA_TEST_HARNESS_SOURCES
    ${LIBCARLA_SOURCE_PATH}/test/test.cpp
    ${LIBCARLA_SOURCE_PATH}/test/test.h
    ${LIBCARLA_SOURCE_PATH}/test/Buffer.cpp
    ${LIBCARLA_SOURCE_PATH}/test/Buffer.h
    ${LIBCARLA_SOURCE_PATH}/test/Random.h
  )

  file (
    GLOB
    LIBCARLA_TEST_COMMON_SOURCES
    ${LIBCARLA_SOURCE_PATH}/test/common/*.cpp
  )

  if (NOT BUILD_LIBCARLA_MULTIGPU_TESTS)
    list (FILTER LIBCARLA_TEST_COMMON_SOURCES EXCLUDE REGEX "/test_multigpu_[^/]*\\.cpp$")
  endif ()

  if (BUILD_CARLA_SERVER)

    file (
      GLOB
      LIBCARLA_TEST_SERVER_SOURCES
      ${LIBCARLA_SOURCE_PATH}/test/server/*.cpp
    )

    if (NOT BUILD_LIBCARLA_MULTIGPU_TESTS)
      list (FILTER LIBCARLA_TEST_SERVER_SOURCES EXCLUDE REGEX "/test_multigpu_[^/]*\\.cpp$")
    endif ()

    if (NOT ENABLE_ROS2)
      list (
        REMOVE_ITEM
        LIBCARLA_TEST_SERVER_SOURCES
        ${LIBCARLA_SOURCE_PATH}/test/server/test_ros2_middleware.cpp
        ${LIBCARLA_SOURCE_PATH}/test/server/test_ros2_serialization.cpp
      )
    endif ()

    carla_add_executable (
      libcarla_test_server
      "Build the LibCarla server-side gtest suite."
      ${LIBCARLA_TEST_HARNESS_SOURCES}
      ${LIBCARLA_TEST_COMMON_SOURCES}
      ${LIBCARLA_TEST_SERVER_SOURCES}
    )

    target_link_libraries (
      libcarla_test_server PRIVATE
      carla-server
      GTest::gtest
      GTest::gtest_main
    )

    target_include_directories (
      libcarla_test_server PRIVATE
      ${LIBCARLA_SOURCE_PATH}
      ${LIBCARLA_SOURCE_PATH}/test
      ${LIBCARLA_SOURCE_PATH}/third-party
    )

    target_compile_definitions (
      libcarla_test_server PRIVATE
      LIBCARLA_WITH_GTEST
      LIBCARLA_TEST_CONTENT_FOLDER="${CARLA_WORKSPACE_PATH}/Build/test-content"
    )

    if (ENABLE_ROS2)
      # The ROS2 middleware tests need the Fast-CDR and Fast-DDS headers and
      # shared libs that the Ros2Native ExternalProject chain installs at build
      # time (Fast-DDS for GenericCdrPubSubType's TopicDataType base and
      # SerializedPayload_t). The path mirrors PROJECT_INSTALL_PATH in
      # Ros2Native/CMakeLists.txt.
      set (CARLA_ROS2_NATIVE_INSTALL_PATH ${CMAKE_BINARY_DIR}/Ros2Native/install)
      target_include_directories (
        libcarla_test_server SYSTEM PRIVATE
        ${CARLA_ROS2_NATIVE_INSTALL_PATH}/include
      )
      target_link_libraries (
        libcarla_test_server PRIVATE
        ${CARLA_ROS2_NATIVE_INSTALL_PATH}/lib/libfastcdr.so
        ${CARLA_ROS2_NATIVE_INSTALL_PATH}/lib/libfastrtps.so
      )
      # libfastrtps.so privately depends on the foonathan_memory shared lib,
      # whose file name is version- and config-dependent (e.g.
      # libfoonathan_memory-0.7.4-dbg.so in Debug). -rpath-link lets the linker
      # resolve those transitive symbols, and --disable-new-dtags emits DT_RPATH
      # (instead of DT_RUNPATH) so the dynamic loader also searches this
      # directory for libfastrtps.so's own dependencies at run time.
      target_link_options (
        libcarla_test_server PRIVATE
        "LINKER:-rpath-link,${CARLA_ROS2_NATIVE_INSTALL_PATH}/lib"
        "LINKER:-rpath,${CARLA_ROS2_NATIVE_INSTALL_PATH}/lib"
        "LINKER:--disable-new-dtags"
      )
      add_dependencies (libcarla_test_server fastdds)
    endif ()

  endif ()

  if (BUILD_CARLA_CLIENT)

    file (
      GLOB
      LIBCARLA_TEST_CLIENT_SOURCES
      ${LIBCARLA_SOURCE_PATH}/test/client/*.cpp
    )

    carla_add_executable (
      libcarla_test_client
      "Build the LibCarla client-side gtest suite."
      ${LIBCARLA_TEST_HARNESS_SOURCES}
      ${LIBCARLA_TEST_COMMON_SOURCES}
      ${LIBCARLA_TEST_CLIENT_SOURCES}
    )

    target_link_libraries (
      libcarla_test_client PRIVATE
      carla-client
      GTest::gtest
      GTest::gtest_main
    )

    target_include_directories (
      libcarla_test_client PRIVATE
      ${LIBCARLA_SOURCE_PATH}
      ${LIBCARLA_SOURCE_PATH}/test
      ${LIBCARLA_SOURCE_PATH}/third-party
    )

    target_compile_definitions (
      libcarla_test_client PRIVATE
      LIBCARLA_WITH_GTEST
      LIBCARLA_TEST_CONTENT_FOLDER="${CARLA_WORKSPACE_PATH}/Build/test-content"
    )

  endif ()

endif ()



foreach (TARGET_NAME carla-server carla-client)
  if (TARGET ${TARGET_NAME})
    add_dependencies (${TARGET_NAME} carla-version)
  endif ()
endforeach ()
