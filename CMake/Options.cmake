#[[

  Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
  de Barcelona (UAB).
  
  This work is licensed under the terms of the MIT license.
  For a copy, see <https://opensource.org/licenses/MIT>.

]]



# ================================
#   Common Options
# ================================

carla_option (
  BUILD_CARLA_CLIENT
  "Build the CARLA client."
  ON
)

carla_option (
  BUILD_CARLA_SERVER
  "Build the CARLA server."
  ON
)

carla_option (
  BUILD_EXAMPLES
  "Build CARLA examples."
  ON
)


carla_option (
  BUILD_LIBCARLA_TESTS
  "Build LibCarla tests."
  ON
)

carla_option (
  BUILD_LIBCARLA_MULTIGPU_TESTS
  "Build the Multi-GPU LibCarla tests (test_multigpu_*). Off for now while the Multi-GPU work stabilises."
  OFF
)

carla_option (
  ENABLE_PYTORCH
  "Enable PyTorch for CARLA."
  OFF
)

carla_option (
  BUILD_PYTHON_API
  "Build the CARLA Python API."
  ON
)

carla_string_option (
  CARLA_PYTHON_VERSIONS
  "Semicolon-separated list of Python versions (X.Y) to build the Python API wheel for, e.g. 3.10;3.11;3.12. The interpreter of each one is python<X.Y> in PATH or CARLA_PYTHON_<XY>_EXECUTABLE. Empty builds only for the Python CMake finds."
  ""
)

carla_option (
  ENABLE_ROS2
  "Enable ROS2."
  OFF
)

carla_option (
  ENABLE_ROS2_DEMO
  "Enable ROS2 demo."
  OFF
)

carla_option (
  ENABLE_CHRONO
  "Enable Project Chrono vehicle dynamics (https://projectchrono.org/)."
  OFF
)

carla_option (
  ENABLE_RSS
  "Enable RSS components (ad-rss-lib)"
  OFF
)

carla_option (
  INSTALL_LIBCARLA
  "Install LibCarla and all of its dependencies."
  ON
)

carla_option (
  BUILD_OSM_WORLD_RENDERER
  "Build OSM World Renderer."
  OFF
)

carla_option (
  ENABLE_RTTI
  "Enable C++ RTTI."
  ON
)

carla_option (
  ENABLE_EXCEPTIONS
  "Enable C++ Exceptions."
  ON
)

carla_option (
  PREFER_CLONE
  "Whether to clone dependencies instead of directly downloading a compressed archive."
  OFF
)

carla_option (
  ENABLE_PEP517
  "Whether to use PEP 517."
  ON
)

carla_option (
  ENABLE_ALL_WARNINGS
  "Whether to emit extra build warnings."
  ON
)

carla_option (
  ENABLE_WARNINGS_TO_ERRORS
  "Whether to convert build warnings to errors."
  OFF
)

carla_string_option (
  LIBCARLA_IMAGE_SUPPORTED_FORMATS
  "Semicolon-separated list of supported image formats by LibCarla. Available formats: png, jpeg, tiff, bmp, tga, pnm."
  "png;jpeg;tiff;bmp;tga;pnm"
)

carla_option (
  VERBOSE_CONFIGURE
  "Whether to emit extra messages during CMake configure."
  OFF
)



# ================================
#   Unreal Engine-related Options
# ================================

carla_option (
  CARLA_UNREAL_CONTENT_PREFER_CLONE
  "Whether to perform a git clone instead of a direct archive download of the CARLA Unreal assets (EXTREMELY DISCOURAGED)."
  OFF
)

cmake_path (
  CONVERT
  "$ENV{CARLA_UNREAL_ENGINE_PATH}"
  TO_CMAKE_PATH_LIST
  CARLA_UNREAL_ENGINE_PATH_INFERRED
  NORMALIZE
)

carla_string_option (
  CARLA_UNREAL_ENGINE_PATH
  "Path to the CARLA fork of Unreal Engine."
  "${CARLA_UNREAL_ENGINE_PATH_INFERRED}"
)

# A value passed with -D can hold Windows backslashes, which break the generated CMake files.
cmake_path (
  CONVERT
  "${CARLA_UNREAL_ENGINE_PATH}"
  TO_CMAKE_PATH_LIST
  CARLA_UNREAL_ENGINE_PATH
  NORMALIZE
)

carla_message ("Using ${CARLA_UNREAL_ENGINE_PATH} as Unreal Engine root path.")

if (EXISTS ${CARLA_UNREAL_ENGINE_PATH})
  set (CARLA_HAS_UNREAL_ENGINE_PATH ON)
else ()
  set (CARLA_HAS_UNREAL_ENGINE_PATH OFF)
endif ()

carla_option (
  BUILD_CARLA_UNREAL
  "Build the Carla Unreal Engine project."
  ${CARLA_HAS_UNREAL_ENGINE_PATH}
)

if (WIN32)
  set (CARLA_UNREAL_RHI_DEFAULT d3d12)
elseif (LINUX)
  set (CARLA_UNREAL_RHI_DEFAULT vulkan)
endif ()

carla_string_option (
  CARLA_UNREAL_RHI
  "Target CARLA Unreal Engine RHI."
  "${CARLA_UNREAL_RHI_DEFAULT}"
)

if (BUILD_CARLA_UNREAL)
  if (NOT ${CARLA_HAS_UNREAL_ENGINE_PATH})
    carla_error (
      "Could not add UE project to build since the carla_option CARLA_UNREAL_ENGINE_PATH "
      "is not set to a valid path (\"${CARLA_UNREAL_ENGINE_PATH}\")."
      "Please set it to point to the root path of your CARLA Unreal Engine installation."
    )
  endif ()
endif ()

carla_option (
  CARLA_UNREAL_LOG_WINDOW
  "Whether to open a terminal window along the Unreal editor."
  ON
)

set (CARLA_LAUNCH_ARGS_DEFAULT)
if (CARLA_UNREAL_LOG_WINDOW)
  list (APPEND CARLA_LAUNCH_ARGS_DEFAULT -log)
endif ()

carla_string_option (
  CARLA_LAUNCH_ARGS
  "CMake-style semicolon-separated list of arguments to pass when launching the Unreal Editor with CARLA."
  "${CARLA_LAUNCH_ARGS_DEFAULT}"
)

carla_string_option (
  CARLA_UNREAL_BUILD_TYPE
  "Set the default CARLA Unreal Editor build configuration."
  "Development"
)

# The engine's DLSSRRDenoiser plugin (DLSS Ray Reconstruction denoiser for
# rt_lens + DLSS Super Resolution scene-capture upscaler) needs the NVIDIA
# DLSS SDK both at build time (UnrealBuildTool reads the DLSS_SDK environment
# variable and fails without it) and at runtime (NGX loads the model snippets
# from $DLSS_SDK/lib/<platform>/rel). The SDK is NVIDIA-licensed and never
# vendored; CMake/DLSS.cmake resolves this option into a validated path (or
# fetches the SDK from NVIDIA's public repository) and injects DLSS_SDK into
# every Unreal build, package, and launch command, so `cmake --build` works
# from any shell without CarlaSetup.sh's exports.
cmake_path (
  CONVERT
  "$ENV{DLSS_SDK}"
  TO_CMAKE_PATH_LIST
  CARLA_DLSS_SDK_PATH_INFERRED
  NORMALIZE
)

carla_string_option (
  CARLA_DLSS_SDK_PATH
  "Path to a checkout of the NVIDIA DLSS SDK (github.com/NVIDIA/DLSS). \"disabled\" builds without DLSS support; empty resolves the DLSS_SDK environment variable and falls back to fetching into ~/SDKs/DLSS."
  "${CARLA_DLSS_SDK_PATH_INFERRED}"
)

# Docs for UE5 build configurations:
# https://docs.unrealengine.com/4.27/en-US/ProductionPipelines/DevelopmentSetup/BuildConfigurations/

if (${CMAKE_BUILD_TYPE} STREQUAL "Debug")
  set (CARLA_UNREAL_PACKAGE_BUILD_TYPE_DEFAULT Debug)
elseif (${CMAKE_BUILD_TYPE} STREQUAL "RelWithDebInfo")
  set (CARLA_UNREAL_PACKAGE_BUILD_TYPE_DEFAULT Development)
elseif (${CMAKE_BUILD_TYPE} STREQUAL "Release")
  set (CARLA_UNREAL_PACKAGE_BUILD_TYPE_DEFAULT Shipping)
else ()
  carla_warning("Unexpected CMAKE_BUILD_TYPE \"${CMAKE_BUILD_TYPE}\". Unreal packages will default to Development. Manually override DEFAULT_PACKAGE_CONFIGURATION if this behavior is not desired.")
  set (CARLA_UNREAL_PACKAGE_BUILD_TYPE_DEFAULT Development)
endif ()

carla_string_option (
  CARLA_UNREAL_PACKAGE_BUILD_TYPE
  "Set the default CARLA package build configuration."
  "${CARLA_UNREAL_PACKAGE_BUILD_TYPE_DEFAULT}"
)

if ("${CARLA_UNREAL_PACKAGE_BUILD_TYPE}" STREQUAL "Shipping")
  set (CARLA_UNREAL_PACKAGE_NO_COMPRESSION_DEFAULT OFF)
else ()
  set (CARLA_UNREAL_PACKAGE_NO_COMPRESSION_DEFAULT ON)
endif ()

carla_option (
  CARLA_UNREAL_PACKAGE_NO_COMPRESSION
  "Whether to skip the package compression step."
  ${CARLA_UNREAL_PACKAGE_NO_COMPRESSION_DEFAULT}
)

# Cook errors (package load errors, handled ensures) make the cook commandlet
# exit non-zero and UAT aborts BuildCookRun with Error_UnknownCookFailure (rc 25)
# before anything is staged. This valve forwards -IgnoreCookErrors so a package
# is still produced from a partially broken cook. Diagnostic use only: the
# package ships whatever the cooker managed to save, never release one built
# with it.
carla_option (
  CARLA_IGNORE_COOK_ERRORS
  "Whether to pass -IgnoreCookErrors to UAT BuildCookRun so cook errors do not abort the package target (diagnostic safety valve, never for release builds)."
  OFF
)

set (
  CARLA_MAPS_TO_COOK
  ""
  CACHE STRING
  "Override the cooked map list ('+'-separated full package paths, e.g. \
\"/Game/Carla/Maps/Town10HD_Opt+/Game/Carla/Maps/Town15/Town15\"). \
Empty means use the +MapsToCook list from DefaultGame.ini (the maps of the default package)."
)

set (
  CARLA_BASE_RELEASE
  ""
  CACHE STRING
  "Name of the release version the package target creates with UAT's \
-createreleaseversion (the base a content pack's DLC cook is 'based on'). \
Empty means carla-<CARLA_VERSION>-<UE_SYSTEM_NAME>, e.g. carla-1.0-Linux."
)

set (
  CARLA_RELEASE_VERSION
  ""
  CACHE STRING
  "Version string carla::version() reports (client and server), e.g. 1.0. \
Set by the release CI. Empty means the git tag at HEAD if there is one, \
otherwise <CARLA_VERSION>-<short commit hash>, with -dirty for local changes."
)



# ================================
#   Dependency-specific Options
# ================================

# ==== BOOST ====

carla_string_option (
  CARLA_BOOST_VERSION
  "Target boost version."
  1.90.0
)

carla_string_option (
  CARLA_BOOST_TAG
  "Target boost git tag."
  boost-${CARLA_BOOST_VERSION}
)

# ==== EIGEN ====

carla_string_option (
  CARLA_EIGEN_VERSION
  "Target Eigen version."
  3.4.0
)

carla_string_option (
  CARLA_EIGEN_TAG
  "Target Eigen git tag."
  ${CARLA_EIGEN_VERSION}
)

# ==== PROJECT CHRONO ====

carla_string_option (
  CARLA_CHRONO_VERSION
  "Target Project Chrono version."
  10.0.0
)

carla_string_option (
  CARLA_CHRONO_TAG
  "Target Project Chrono git tag."
  ${CARLA_CHRONO_VERSION}
)

carla_string_option (
  CARLA_CHRONO_SOURCE_PATH
  "Path to a local Project Chrono checkout. When empty, CARLA_CHRONO_TAG is fetched instead."
  ""
)

# ==== GOOGLE TEST ====

carla_string_option (
  CARLA_GTEST_VERSION
  "Target googletest version."
  1.14.0
)

carla_string_option (
  CARLA_GTEST_TAG
  "Target googletest git tag."
  v${CARLA_GTEST_VERSION}
)

# ==== LIBPNG ====

carla_string_option (
  CARLA_LIBPNG_VERSION
  "Target libpng version."
  1.6.58
)

carla_string_option (
  CARLA_LIBPNG_TAG
  "Target libpng git tag."
  v${CARLA_LIBPNG_VERSION}
)

# ==== LIBJPEG-TURBO ====

carla_string_option (
  CARLA_LIBJPEG_TURBO_VERSION
  "Target libjpeg-turbo version."
  3.1.2
)

carla_string_option (
  CARLA_LIBJPEG_TURBO_TAG
  "Target libjpeg-turbo git tag."
  ${CARLA_LIBJPEG_TURBO_VERSION}
)

# ==== LIBTIFF ====

carla_string_option (
  CARLA_LIBTIFF_VERSION
  "Target libtiff version."
  4.7.1
)

carla_string_option (
  CARLA_LIBTIFF_TAG
  "Target libtiff git tag."
  v${CARLA_LIBTIFF_VERSION}
)

# ==== PROJ ====

carla_string_option (
  CARLA_PROJ_VERSION
  "Target PROJ version."
  9.7.0
)

carla_string_option (
  CARLA_PROJ_TAG
  "Target PROJ git tag."
  ${CARLA_PROJ_VERSION}
)

# ==== RECAST ====

carla_string_option (
  CARLA_RECAST_TAG
  "Target recastnavigation git tag."
  carla
)

# ==== RPCLIB ====

carla_string_option (
  CARLA_RPCLIB_TAG
  "Target rpclib git tag."
  carla
)

# ==== SQLITE3 ====

carla_string_option (
  CARLA_SQLITE_VERSION
  "Target SQLite version (major[1].minor[2].patch[2].revision[2])."
  3.53.04.00
)

carla_string_option (
  CARLA_SQLITE_RELEASE_YEAR
  "Year corresponding to the target SQLite release."
  2026
)

# ==== XERCESC ====

carla_string_option (
  CARLA_XERCESC_VERSION
  "Target xerces-c version."
  3.3.0
)

carla_string_option (
  CARLA_XERCESC_TAG
  "Target xerces-c git tag."
  v${CARLA_XERCESC_VERSION}
)

# ==== ZLIB ====

carla_string_option (
  CARLA_ZLIB_VERSION
  "Target zlib git tag."
  1.3.2
)

carla_string_option (
  CARLA_ZLIB_TAG
  "Target zlib git tag."
  v${CARLA_ZLIB_VERSION}
)
  
# ==== LUNASVG ====

carla_string_option (
  CARLA_LUNASVG_VERSION
  "Target lunasvg version."
  master
)

carla_string_option (
  CARLA_LUNASVG_TAG
  "Target lunasvg git tag."
  ${CARLA_LUNASVG_VERSION}
)

# ==== LIBOSMSCOUT ====

carla_string_option (
  CARLA_LIBOSMSCOUT_VERSION
  "Target libosmscout version."
  master
)

carla_string_option (
  CARLA_LIBOSMSCOUT_TAG
  "Target libosmscout git tag."
  ${CARLA_LIBOSMSCOUT_VERSION}
)

# ==== FASTDDS ====

carla_string_option (
  CARLA_FASTDDS_VERSION
  "Target Fast-DDS version."
  2.14.7
)

carla_string_option (
  CARLA_FASTDDS_TAG
  "Target Fast-DDS git tag."
  v${CARLA_FASTDDS_VERSION}
)

# ==== CYCLONEDDS ====

carla_string_option (
  CARLA_CYCLONEDDS_VERSION
  "Target CycloneDDS version."
  0.10.5
)

carla_string_option (
  CARLA_CYCLONEDDS_TAG
  "Target CycloneDDS git tag."
  ${CARLA_CYCLONEDDS_VERSION}
)

# ==== ZENOH-C ====

carla_string_option (
  CARLA_ZENOH_C_VERSION
  "Target zenoh-c version."
  1.8.0
)

carla_string_option (
  CARLA_ZENOH_C_TAG
  "Target zenoh-c release tag."
  ${CARLA_ZENOH_C_VERSION}
)

# ==== FASTCDR ====

carla_string_option (
  CARLA_FASTCDR_VERSION
  "Target Fast-CDR version."
  2.2.x
)

carla_string_option (
  CARLA_FASTCDR_TAG
  "Target Fast-CDR git tag."
  ${CARLA_FASTCDR_VERSION}
)

# ==== FOONATHAN MEMORY VENDOR ====

carla_string_option (
  CARLA_FOONATHAN_MEMORY_VENDOR_VERSION
  "Target foonathan_memory_vendor version."
  master
)

carla_string_option (
  CARLA_FOONATHAN_MEMORY_VENDOR_TAG
  "Target foonathan_memory_vendor git tag."
  ${CARLA_FOONATHAN_MEMORY_VENDOR_VERSION}
)
