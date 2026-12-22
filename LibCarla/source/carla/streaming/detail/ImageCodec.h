// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/Buffer.h"

#include <cstddef>
#include <cstdint>
#include <functional>

namespace carla {
namespace streaming {
namespace detail {

  enum class ImageCompressionType : uint8_t {
    None = 0u,
    /// Every byte comes back as it was (alpha as 255).
    Lossless = 1u,
    /// JPEG at ImageCompression::quality: much smaller, not exact.
    Jpeg = 2u
  };

  /// How the BGRA8 image inside a message may be compressed on its way to the
  /// client. The client restores the message before anything else sees it.
  struct ImageCompression {
    ImageCompressionType type = ImageCompressionType::None;
    /// Bytes of the message before the first pixel; they are sent as they are.
    uint32_t pixels_offset = 0u;
    uint32_t width = 0u;
    uint32_t height = 0u;
    /// JPEG quality, 1 to 100.
    uint8_t quality = 90u;
  };

  /// Compression of the BGRA8 images in sensor messages, for their way from
  /// the server to the client. Alpha carries nothing: it comes back as 255,
  /// which is what the image deserializers set it to anyway.
  ///
  /// Lossless predicts each channel from the pixel above (and B and R from G
  /// too, when that helps) and bit-packs the residuals in blocks of 16. JPEG
  /// takes the encoder the server registers and the decoder of a client built
  /// with libjpeg.
  class ImageCodec {
  public:

    /// Compresses BGRA8 @a pixels to a JPEG at @a quality into @a out, after
    /// its first @a offset bytes, which are left for the caller: @a out ends
    /// up @a offset bytes plus the JPEG long.
    using JpegEncoder = std::function<bool(
        const uint8_t *pixels, uint32_t width, uint32_t height, uint8_t quality,
        size_t offset, Buffer &out)>;

    /// The JPEG encoder of this process; without one, JPEG is never sent.
    static void SetJpegEncoder(JpegEncoder encoder);

    /// The compression types this process can restore, a bit for each (1 << type).
    static uint32_t DecodableTypes();

    /// Compress the message made of @a head followed by @a body.
    ///
    /// @return false, with @a out unspecified, if it is not an image that
    /// @a options describes or if it does not get smaller.
    static bool Encode(
        const ImageCompression &options,
        const uint8_t *head, size_t head_size,
        const uint8_t *body, size_t body_size,
        Buffer &out);

    /// Restore a message made by Encode().
    ///
    /// @return false if @a data is not a valid compressed message.
    static bool Decode(const uint8_t *data, size_t size, Buffer &out);
  };

} // namespace detail
} // namespace streaming
} // namespace carla
