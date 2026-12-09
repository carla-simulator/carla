// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/FileSystem.h"
#include "carla/Logging.h"
#include "carla/StringUtil.h"
#include "carla/image/BoostGil.h"

#ifndef LIBCARLA_IMAGE_SUPPORT_PNG
  #define LIBCARLA_IMAGE_SUPPORT_PNG false
#endif

#ifndef LIBCARLA_IMAGE_SUPPORT_JPEG
  #define LIBCARLA_IMAGE_SUPPORT_JPEG false
#endif

#ifndef LIBCARLA_IMAGE_SUPPORT_TIFF
  #define LIBCARLA_IMAGE_SUPPORT_TIFF false
#endif

#ifndef LIBCARLA_IMAGE_SUPPORT_BMP
  #define LIBCARLA_IMAGE_SUPPORT_BMP false
#endif

#ifndef LIBCARLA_IMAGE_SUPPORT_TGA
  #define LIBCARLA_IMAGE_SUPPORT_TGA false
#endif

#ifndef LIBCARLA_IMAGE_SUPPORT_PNM
  #define LIBCARLA_IMAGE_SUPPORT_PNM false
#endif

#if defined(__clang__)
#  pragma clang diagnostic push
#  pragma clang diagnostic ignored "-Wunused-parameter"
#endif

#if LIBCARLA_IMAGE_SUPPORT_PNG
#  ifndef png_infopp_NULL
#    define png_infopp_NULL (png_infopp)NULL
#  endif // png_infopp_NULL
#  ifndef int_p_NULL
#    define int_p_NULL (int*)NULL
#  endif // int_p_NULL
#  if defined(__clang__)
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wignored-qualifiers"
#    pragma clang diagnostic ignored "-Wparentheses"
#  endif
#    include <boost/gil/extension/io/png.hpp>
#  if defined(__clang__)
#    pragma clang diagnostic pop
#  endif
#endif

#if LIBCARLA_IMAGE_SUPPORT_JPEG
#  include <boost/gil/extension/io/jpeg.hpp>
#endif

#if LIBCARLA_IMAGE_SUPPORT_TIFF
#  include <boost/gil/extension/io/tiff.hpp>
#endif

#if LIBCARLA_IMAGE_SUPPORT_BMP
#  include <boost/gil/extension/io/bmp.hpp>
#endif

#if LIBCARLA_IMAGE_SUPPORT_TGA
#  include <boost/gil/extension/io/targa.hpp>
#endif

#if LIBCARLA_IMAGE_SUPPORT_PNM
#  include <boost/gil/extension/io/pnm.hpp>
#endif

#if defined(__clang__)
#  pragma clang diagnostic pop
#endif

#include <initializer_list>

namespace carla {
namespace image {
namespace io {

  constexpr bool has_png_support() {
    return LIBCARLA_IMAGE_SUPPORT_PNG;
  }

  constexpr bool has_jpeg_support() {
    return LIBCARLA_IMAGE_SUPPORT_JPEG;
  }

  constexpr bool has_tiff_support() {
    return LIBCARLA_IMAGE_SUPPORT_TIFF;
  }

  constexpr bool has_bmp_support() {
    return LIBCARLA_IMAGE_SUPPORT_BMP;
  }

  constexpr bool has_tga_support() {
    return LIBCARLA_IMAGE_SUPPORT_TGA;
  }

  constexpr bool has_pnm_support() {
    return LIBCARLA_IMAGE_SUPPORT_PNM;
  }

  static_assert(
    has_png_support() || has_jpeg_support() || has_tiff_support() ||
    has_bmp_support() || has_tga_support() || has_pnm_support(),
    "No image format supported, please compile with at least one of "
    "LIBCARLA_IMAGE_SUPPORT_PNG, "
    "LIBCARLA_IMAGE_SUPPORT_JPEG, "
    "LIBCARLA_IMAGE_SUPPORT_TIFF, "
    "LIBCARLA_IMAGE_SUPPORT_BMP, "
    "LIBCARLA_IMAGE_SUPPORT_TGA "
    "or LIBCARLA_IMAGE_SUPPORT_PNM");

namespace detail {

  template <typename ViewT, typename IOTag>
  struct is_write_supported {
    static constexpr bool value = boost::gil::is_write_supported<typename boost::gil::get_pixel_type<ViewT>::type, IOTag>::value;
  };

  // True if the file name ends with ".<ext>" for one of the given extensions, ignoring case.
  template <typename Str>
  static bool match_any_extension(const Str &str, std::initializer_list<const char *> extensions) {
    for (const char *ext : extensions) {
      if (StringUtil::EndsWith(str, std::string(".") + ext)) {
        return true;
      }
    }
    return false;
  }

  // Writes the view as is when the format supports its pixel type, otherwise as 8-bit RGB.
  template <typename IOTag, typename Str, typename ViewT>
  static void write_view_or_rgb8(Str &&out_filename, const ViewT &view) {
    if constexpr (is_write_supported<ViewT, IOTag>::value) {
      boost::gil::write_view(std::forward<Str>(out_filename), view, IOTag());
    } else {
      boost::gil::write_view(
          std::forward<Str>(out_filename),
          boost::gil::color_converted_view<boost::gil::rgb8_pixel_t>(view),
          IOTag());
    }
  }

  struct io_png {

    static constexpr bool is_supported = has_png_support();

#if LIBCARLA_IMAGE_SUPPORT_PNG

    static constexpr const char *get_default_extension() {
      return "png";
    }

    template <typename Str>
    static bool match_extension(const Str &str) {
      return match_any_extension(str, {"png"});
    }

    template <typename Str, typename ImageT>
    static void read_image(Str &&in_filename, ImageT &image) {
      boost::gil::read_and_convert_image(std::forward<Str>(in_filename), image, boost::gil::png_tag());
    }

    template <typename Str, typename ViewT>
    static void write_view(Str &&out_filename, const ViewT &view) {
      boost::gil::write_view(std::forward<Str>(out_filename), view, boost::gil::png_tag());
    }

#endif // LIBCARLA_IMAGE_SUPPORT_PNG
  };

  struct io_jpeg {

    static constexpr bool is_supported = has_jpeg_support();

#if LIBCARLA_IMAGE_SUPPORT_JPEG

    static constexpr const char *get_default_extension() {
      return "jpg";
    }

    template <typename Str>
    static bool match_extension(const Str &str) {
      return match_any_extension(str, {"jpg", "jpeg"});
    }

    template <typename Str, typename ImageT>
    static void read_image(Str &&in_filename, ImageT &image) {
      boost::gil::read_and_convert_image(std::forward<Str>(in_filename), image, boost::gil::jpeg_tag());
    }

    template <typename Str, typename ViewT>
    static void write_view(Str &&out_filename, const ViewT &view) {
      write_view_or_rgb8<boost::gil::jpeg_tag>(std::forward<Str>(out_filename), view);
    }

#endif // LIBCARLA_IMAGE_SUPPORT_JPEG
  };

  struct io_tiff {

    static constexpr bool is_supported = has_tiff_support();

#if LIBCARLA_IMAGE_SUPPORT_TIFF

    static constexpr const char *get_default_extension() {
      return "tiff";
    }

    template <typename Str>
    static bool match_extension(const Str &str) {
      return match_any_extension(str, {"tiff", "tif"});
    }

    template <typename Str, typename ImageT>
    static void read_image(Str &&in_filename, ImageT &image) {
      boost::gil::read_and_convert_image(std::forward<Str>(in_filename), image, boost::gil::tiff_tag());
    }

    template <typename Str, typename ViewT>
    static void write_view(Str &&out_filename, const ViewT &view) {
      write_view_or_rgb8<boost::gil::tiff_tag>(std::forward<Str>(out_filename), view);
    }

#endif // LIBCARLA_IMAGE_SUPPORT_TIFF
  };

  struct io_bmp {

    static constexpr bool is_supported = has_bmp_support();

#if LIBCARLA_IMAGE_SUPPORT_BMP

    static constexpr const char *get_default_extension() {
      return "bmp";
    }

    template <typename Str>
    static bool match_extension(const Str &str) {
      return match_any_extension(str, {"bmp"});
    }

    template <typename Str, typename ImageT>
    static void read_image(Str &&in_filename, ImageT &image) {
      boost::gil::read_and_convert_image(std::forward<Str>(in_filename), image, boost::gil::bmp_tag());
    }

    template <typename Str, typename ViewT>
    static void write_view(Str &&out_filename, const ViewT &view) {
      write_view_or_rgb8<boost::gil::bmp_tag>(std::forward<Str>(out_filename), view);
    }

#endif // LIBCARLA_IMAGE_SUPPORT_BMP
  };

  struct io_tga {

    static constexpr bool is_supported = has_tga_support();

#if LIBCARLA_IMAGE_SUPPORT_TGA

    static constexpr const char *get_default_extension() {
      return "tga";
    }

    template <typename Str>
    static bool match_extension(const Str &str) {
      return match_any_extension(str, {"tga"});
    }

    template <typename Str, typename ImageT>
    static void read_image(Str &&in_filename, ImageT &image) {
      boost::gil::read_and_convert_image(std::forward<Str>(in_filename), image, boost::gil::targa_tag());
    }

    template <typename Str, typename ViewT>
    static void write_view(Str &&out_filename, const ViewT &view) {
      write_view_or_rgb8<boost::gil::targa_tag>(std::forward<Str>(out_filename), view);
    }

#endif // LIBCARLA_IMAGE_SUPPORT_TGA
  };

  struct io_pnm {

    static constexpr bool is_supported = has_pnm_support();

#if LIBCARLA_IMAGE_SUPPORT_PNM

    static constexpr const char *get_default_extension() {
      return "ppm";
    }

    template <typename Str>
    static bool match_extension(const Str &str) {
      return match_any_extension(str, {"ppm", "pnm"});
    }

    template <typename Str, typename ImageT>
    static void read_image(Str &&in_filename, ImageT &image) {
      boost::gil::read_and_convert_image(std::forward<Str>(in_filename), image, boost::gil::pnm_tag());
    }

    // Always RGB, so that a ".ppm" file never holds a grayscale (PGM) image.
    template <typename Str, typename ViewT>
    static void write_view(Str &&out_filename, const ViewT &view) {
      boost::gil::write_view(
          std::forward<Str>(out_filename),
          boost::gil::color_converted_view<boost::gil::rgb8_pixel_t>(view),
          boost::gil::pnm_tag());
    }

#endif // LIBCARLA_IMAGE_SUPPORT_PNM
  };

  struct io_resolver {

    template <typename IO, typename Str>
    static typename std::enable_if<IO::is_supported, bool>::type match_extension(const Str &str) {
      return IO::match_extension(str);
    }

    template <typename IO, typename Str>
    static typename std::enable_if<!IO::is_supported, bool>::type match_extension(const Str &) {
      return false;
    }

    template <typename IO, typename Str, typename... Args>
    static typename std::enable_if<IO::is_supported>::type read_image(const Str &path, Args &&... args) {
      log_debug("reading", path, "as", IO::get_default_extension());
      IO::read_image(path, std::forward<Args>(args)...);
    }

    template <typename IO, typename... Args>
    static typename std::enable_if<!IO::is_supported>::type read_image(Args &&...) {
      DEBUG_ASSERT(false);
    }

    template <typename IO, typename... Args>
    static typename std::enable_if<IO::is_supported>::type write_view(std::string &path, Args &&... args) {
      FileSystem::ValidateFilePath(path, IO::match_extension(path) ? "" : IO::get_default_extension());
      log_debug("writing", path, "as", IO::get_default_extension());
      IO::write_view(path, std::forward<Args>(args)...);
    }

    template <typename IO, typename... Args>
    static typename std::enable_if<!IO::is_supported>::type write_view(Args &&...) {
      DEBUG_ASSERT(false);
    }
  };

  template <typename... IOs>
  struct io_impl;

  template <typename IO>
  struct io_impl<IO> {
    constexpr static bool is_supported = IO::is_supported;

    template <typename... Args>
    static void read_image(Args &&... args) {
      io_resolver::read_image<IO>(std::forward<Args>(args)...);
    }

    template <typename... Args>
    static void write_view(Args &&... args) {
      io_resolver::write_view<IO>(std::forward<Args>(args)...);
    }

    template <typename Str, typename... Args>
    static bool try_read_image(const Str &filename, Args &&... args) {
      if (io_resolver::match_extension<IO>(filename)) {
        io_resolver::read_image<IO>(filename, std::forward<Args>(args)...);
        return true;
      }
      return false;
    }

    template <typename Str, typename... Args>
    static bool try_write_view(Str &filename, Args &&... args) {
      if (io_resolver::match_extension<IO>(filename)) {
        io_resolver::write_view<IO>(filename, std::forward<Args>(args)...);
        return true;
      }
      return false;
    }
  };

  template <typename IO, typename... IOs>
  struct io_impl<IO, IOs...> {
  private:
    using self = io_impl<IO>;
    using recursive = io_impl<IOs...>;
  public:

    constexpr static bool is_supported = self::is_supported || recursive::is_supported;

    template <typename... Args>
    static void read_image(Args &... args) {
      if (!recursive::try_read_image(args...)) {
        self::read_image(args...);
      }
    }

    template <typename... Args>
    static bool try_read_image(Args &... args) {
      return recursive::try_read_image(args...) || self::try_read_image(args...);
    }

    template <typename... Args>
    static void write_view(Args &... args) {
      if (!recursive::try_write_view(args...)) {
        self::write_view(args...);
      }
    }

    template <typename... Args>
    static bool try_write_view(Args &... args) {
      return recursive::try_write_view(args...) || self::try_write_view(args...);
    }
  };

  template <typename DefaultIO, typename... IOs>
  struct io_any : detail::io_impl<DefaultIO, IOs...> {
    static_assert(DefaultIO::is_supported, "Default IO needs to be supported.");
  };

} // namespace detail

  struct png : detail::io_impl<detail::io_png> {};

  struct jpeg : detail::io_impl<detail::io_jpeg> {};

  struct tiff : detail::io_impl<detail::io_tiff> {};

  struct bmp : detail::io_impl<detail::io_bmp> {};

  struct tga : detail::io_impl<detail::io_tga> {};

  struct pnm : detail::io_impl<detail::io_pnm> {};

  // The first format is the fallback for file names whose extension matches no other.
#define LIBCARLA_IMAGE_OTHER_IOS detail::io_jpeg, detail::io_tiff, detail::io_bmp, detail::io_tga, detail::io_pnm

#if LIBCARLA_IMAGE_SUPPORT_PNG

  struct any : detail::io_any<detail::io_png, LIBCARLA_IMAGE_OTHER_IOS> {};

#elif LIBCARLA_IMAGE_SUPPORT_JPEG

  struct any : detail::io_any<detail::io_jpeg, LIBCARLA_IMAGE_OTHER_IOS> {};

#elif LIBCARLA_IMAGE_SUPPORT_TIFF

  struct any : detail::io_any<detail::io_tiff, LIBCARLA_IMAGE_OTHER_IOS> {};

#elif LIBCARLA_IMAGE_SUPPORT_BMP

  struct any : detail::io_any<detail::io_bmp, LIBCARLA_IMAGE_OTHER_IOS> {};

#elif LIBCARLA_IMAGE_SUPPORT_TGA

  struct any : detail::io_any<detail::io_tga, LIBCARLA_IMAGE_OTHER_IOS> {};

#else // Then for sure this one is available.

  struct any : detail::io_any<detail::io_pnm, LIBCARLA_IMAGE_OTHER_IOS> {};

#endif

#undef LIBCARLA_IMAGE_OTHER_IOS

} // namespace io
} // namespace image
} // namespace carla
