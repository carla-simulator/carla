// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/streaming/detail/ImageCodec.h"

#include <algorithm>
#include <csetjmp>
#include <cstdio>
#include <mutex>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <vector>

#if defined(LIBCARLA_STREAMING_WITH_JPEG)
#  include <jpeglib.h>
#endif

namespace carla {
namespace streaming {
namespace detail {

namespace {

  constexpr uint32_t MAGIC = 0x31434943u; // "CIC1"
  constexpr size_t BLOCK = 16u;
  constexpr uint32_t MAX_SIDE = 1u << 16u;

#pragma pack(push, 1)
  struct CodecHeader {
    uint32_t magic;
    uint32_t pixels_offset;
    uint32_t width;
    uint32_t height;
    uint8_t type;
    uint8_t use_green;
    uint16_t reserved;
  };
#pragma pack(pop)

  uint64_t Load64(const uint8_t *data) {
    uint64_t value;
    std::memcpy(&value, data, sizeof(value));
    return value;
  }

  /// Pack the low @a bits of each of 8 bytes into @a bits bytes. 8 are written.
  void Pack8(const uint8_t *in, unsigned bits, uint8_t *out) {
    uint64_t x = Load64(in);
    const unsigned gap = 8u - bits;
    x = (x & 0x00FF00FF00FF00FFull) | ((x & 0xFF00FF00FF00FF00ull) >> gap);
    x = (x & 0x0000FFFF0000FFFFull) | ((x & 0xFFFF0000FFFF0000ull) >> (2u * gap));
    x = (x & 0x00000000FFFFFFFFull) | ((x & 0xFFFFFFFF00000000ull) >> (4u * gap));
    std::memcpy(out, &x, sizeof(x));
  }

  /// The inverse of Pack8(), for @a bits in [1, 8]. 8 bytes are read.
  void Unpack8(const uint8_t *in, unsigned bits, uint8_t *out) {
    uint64_t x = Load64(in);
    if (bits < 8u) {
      const unsigned gap = 8u - bits;
      const uint64_t half = (1ull << (4u * bits)) - 1u;
      x &= (1ull << (8u * bits)) - 1u;
      x = (x & half) | ((x & ~half) << (4u * gap));
      const uint64_t quarter = ((1ull << (2u * bits)) - 1u) * 0x0000000100000001ull;
      x = (x & quarter) | ((x & ~quarter) << (2u * gap));
      const uint64_t one = ((1ull << bits) - 1u) * 0x0001000100010001ull;
      x = (x & one) | ((x & ~one) << gap);
    }
    std::memcpy(out, &x, sizeof(x));
  }

  unsigned BitWidth(unsigned value) {
    unsigned bits = 0u;
    while (value != 0u) {
      ++bits;
      value >>= 1u;
    }
    return bits;
  }

  /// One channel of the current and the previous row, padded to whole blocks.
  struct Rows {
    explicit Rows(size_t padded_width)
      : padded(padded_width),
        storage(7u * padded_width, 0u) {
      for (size_t i = 0u; i < 3u; ++i) {
        now[i] = storage.data() + i * padded;
        above[i] = storage.data() + (3u + i) * padded;
      }
      residual = storage.data() + 6u * padded;
    }

    void Swap() {
      for (size_t i = 0u; i < 3u; ++i) {
        std::swap(now[i], above[i]);
      }
    }

    size_t padded;
    std::vector<uint8_t> storage;
    uint8_t *now[3u];
    uint8_t *above[3u];
    uint8_t *residual;
  };

  /// The residuals of the row in rows.now[channel], zigzag encoded.
  void Predict(Rows &rows, size_t channel, bool use_green) {
    const uint8_t *now = rows.now[channel];
    const uint8_t *up = rows.above[channel];
    const uint8_t *green = rows.now[1u];
    const uint8_t *green_up = rows.above[1u];
    uint8_t *out = rows.residual;
    if (use_green) {
      for (size_t i = 0u; i < rows.padded; ++i) {
        const auto diff = static_cast<int8_t>(now[i] - up[i] - green[i] + green_up[i]);
        out[i] = static_cast<uint8_t>((diff << 1) ^ (diff >> 7));
      }
    } else {
      for (size_t i = 0u; i < rows.padded; ++i) {
        const auto diff = static_cast<int8_t>(now[i] - up[i]);
        out[i] = static_cast<uint8_t>((diff << 1) ^ (diff >> 7));
      }
    }
  }

  /// The inverse of Predict().
  void Reconstruct(Rows &rows, size_t channel, bool use_green) {
    const uint8_t *in = rows.residual;
    const uint8_t *up = rows.above[channel];
    const uint8_t *green = rows.now[1u];
    const uint8_t *green_up = rows.above[1u];
    uint8_t *now = rows.now[channel];
    if (use_green) {
      for (size_t i = 0u; i < rows.padded; ++i) {
        const auto diff = static_cast<uint8_t>((in[i] >> 1) ^ -(in[i] & 1));
        now[i] = static_cast<uint8_t>(up[i] + green[i] - green_up[i] + diff);
      }
    } else {
      for (size_t i = 0u; i < rows.padded; ++i) {
        const auto diff = static_cast<uint8_t>((in[i] >> 1) ^ -(in[i] & 1));
        now[i] = static_cast<uint8_t>(up[i] + diff);
      }
    }
  }

  /// Whether predicting B and R from G makes the residuals smaller, on a sample of the rows.
  bool GreenHelps(const uint8_t *pixels, uint32_t width, uint32_t height) {
    uint64_t plain = 0u;
    uint64_t with_green = 0u;
    for (uint32_t y = 1u; y < height; y += 1u + height / 32u) {
      const uint8_t *row = pixels + size_t(y) * width * 4u;
      const uint8_t *up = row - size_t(width) * 4u;
      for (size_t x = 0u; x < size_t(width) * 4u; x += 4u) {
        const int green = row[x + 1u] - up[x + 1u];
        for (size_t c = 0u; c < 3u; c += 2u) {
          const int diff = row[x + c] - up[x + c];
          plain += static_cast<uint64_t>(std::abs(static_cast<int>(static_cast<int8_t>(diff))));
          with_green += static_cast<uint64_t>(std::abs(static_cast<int>(static_cast<int8_t>(diff - green))));
        }
      }
    }
    return with_green < plain;
  }

  constexpr size_t CHANNEL_ORDER[3u] = {1u, 0u, 2u};

  std::mutex &JpegEncoderMutex() {
    static std::mutex mutex;
    return mutex;
  }

  ImageCodec::JpegEncoder &RegisteredJpegEncoder() {
    static ImageCodec::JpegEncoder encoder;
    return encoder;
  }

  /// Write @a header and the bytes before the pixels (@a head, then the
  /// first @a body_prefix bytes of @a body) to @a out; returns their end.
  uint8_t *WritePrefix(
      uint8_t *out, const CodecHeader &header,
      const uint8_t *head, size_t head_size,
      const uint8_t *body, size_t body_prefix) {
    std::memcpy(out, &header, sizeof(header));
    out += sizeof(header);
    std::memcpy(out, head, head_size);
    out += head_size;
    std::memcpy(out, body, body_prefix);
    return out + body_prefix;
  }

  bool EncodeJpeg(
      const ImageCompression &options, uint64_t raw_size,
      const uint8_t *head, size_t head_size,
      const uint8_t *body, size_t body_prefix,
      Buffer &out) {
    ImageCodec::JpegEncoder encoder;
    {
      std::scoped_lock<std::mutex> lock(JpegEncoderMutex());
      encoder = RegisteredJpegEncoder();
    }
    const size_t prefix = sizeof(CodecHeader) + options.pixels_offset;
    if (!encoder || options.quality == 0u || options.quality > 100u ||
        !encoder(body + body_prefix, options.width, options.height, options.quality, prefix, out) ||
        out.size() <= prefix || out.size() >= raw_size) {
      return false;
    }
    const CodecHeader header{MAGIC, options.pixels_offset, options.width, options.height,
        static_cast<uint8_t>(ImageCompressionType::Jpeg), 0u, 0u};
    WritePrefix(out.data(), header, head, head_size, body, body_prefix);
    return true;
  }

#if defined(LIBCARLA_STREAMING_WITH_JPEG)
  struct JpegError {
    jpeg_error_mgr manager;
    std::jmp_buf jump;
  };

  /// Decode a JPEG of exactly @a width x @a height into BGRA8 @a pixels.
  /// Nothing with a destructor may live in here: libjpeg's errors longjmp.
  bool DecodeJpeg(const uint8_t *data, size_t size, uint32_t width, uint32_t height, uint8_t *pixels) {
    jpeg_decompress_struct info;
    JpegError error;
    info.err = jpeg_std_error(&error.manager);
    error.manager.error_exit = [](j_common_ptr common) {
      std::longjmp(reinterpret_cast<JpegError *>(common->err)->jump, 1);
    };
    error.manager.output_message = [](j_common_ptr) {};
    if (setjmp(error.jump)) {
      jpeg_destroy_decompress(&info);
      return false;
    }
    jpeg_create_decompress(&info);
    jpeg_mem_src(&info, data, static_cast<unsigned long>(size));
    if (jpeg_read_header(&info, TRUE) != JPEG_HEADER_OK ||
        info.image_width != width || info.image_height != height) {
      jpeg_destroy_decompress(&info);
      return false;
    }
    info.out_color_space = JCS_EXT_BGRA;
    jpeg_start_decompress(&info);
    while (info.output_scanline < info.output_height) {
      JSAMPROW row = pixels + size_t(info.output_scanline) * width * 4u;
      jpeg_read_scanlines(&info, &row, 1u);
    }
    jpeg_finish_decompress(&info);
    jpeg_destroy_decompress(&info);
    return true;
  }
#endif // LIBCARLA_STREAMING_WITH_JPEG

} // namespace

  void ImageCodec::SetJpegEncoder(JpegEncoder encoder) {
    std::scoped_lock<std::mutex> lock(JpegEncoderMutex());
    RegisteredJpegEncoder() = std::move(encoder);
  }

  uint32_t ImageCodec::DecodableTypes() {
    uint32_t types = 1u << static_cast<uint32_t>(ImageCompressionType::Lossless);
#if defined(LIBCARLA_STREAMING_WITH_JPEG)
    types |= 1u << static_cast<uint32_t>(ImageCompressionType::Jpeg);
#endif
    return types;
  }

  bool ImageCodec::Encode(
      const ImageCompression &options,
      const uint8_t *head, const size_t head_size,
      const uint8_t *body, const size_t body_size,
      Buffer &out) {
    const uint32_t width = options.width;
    const uint32_t height = options.height;
    if ((options.type != ImageCompressionType::Lossless && options.type != ImageCompressionType::Jpeg) ||
        width == 0u || height == 0u || width > MAX_SIDE || height > MAX_SIDE ||
        options.pixels_offset < head_size) {
      return false;
    }
    const uint64_t raw_size = uint64_t(head_size) + body_size;
    if (raw_size != options.pixels_offset + uint64_t(width) * height * 4u ||
        raw_size > std::numeric_limits<uint32_t>::max() / 2u) {
      return false;
    }
    const size_t body_prefix = options.pixels_offset - head_size;
    if (options.type == ImageCompressionType::Jpeg) {
      return EncodeJpeg(options, raw_size, head, head_size, body, body_prefix, out);
    }
    const uint8_t *pixels = body + body_prefix;
    const size_t blocks = (width + BLOCK - 1u) / BLOCK;
    Rows rows(blocks * BLOCK);

    // Encoded into a buffer of this thread, as long as the image, and copied
    // out at its final size, so a queued message does not hold the full size.
    thread_local Buffer scratch;
    scratch.reset(raw_size);
    uint8_t *const begin = scratch.data();
    const CodecHeader header{MAGIC, options.pixels_offset, width, height,
        static_cast<uint8_t>(options.type),
        static_cast<uint8_t>(GreenHelps(pixels, width, height)), 0u};
    // A row at its worst: the widths of its blocks, their bytes, and what Pack8() writes past the end.
    const size_t worst_row = 3u * ((blocks + 1u) / 2u + blocks * BLOCK) + 8u;
    if (sizeof(header) + options.pixels_offset + worst_row > raw_size) {
      return false;
    }
    uint8_t *cursor = WritePrefix(begin, header, head, head_size, body, body_prefix);

    for (uint32_t y = 0u; y < height; ++y) {
      if (static_cast<size_t>(cursor - begin) + worst_row > raw_size) {
        return false;
      }
      const uint8_t *row = pixels + size_t(y) * width * 4u;
      for (const size_t channel : CHANNEL_ORDER) {
        uint8_t *now = rows.now[channel];
        for (size_t x = 0u; x < width; ++x) {
          now[x] = row[4u * x + channel];
        }
        std::memset(now + width, now[width - 1u], rows.padded - width);
        Predict(rows, channel, header.use_green && channel != 1u);
        uint8_t *widths = cursor;
        std::memset(widths, 0, (blocks + 1u) / 2u);
        cursor += (blocks + 1u) / 2u;
        for (size_t b = 0u; b < blocks; ++b) {
          const uint8_t *in = rows.residual + b * BLOCK;
          uint64_t any = Load64(in) | Load64(in + 8u);
          any |= any >> 32u;
          any |= any >> 16u;
          any |= any >> 8u;
          const unsigned bits = BitWidth(static_cast<unsigned>(any & 0xFFu));
          widths[b / 2u] = static_cast<uint8_t>(widths[b / 2u] | (bits << (4u * (b % 2u))));
          if (bits != 0u) {
            Pack8(in, bits, cursor);
            Pack8(in + 8u, bits, cursor + bits);
            cursor += 2u * bits;
          }
        }
      }
      rows.Swap();
    }
    out.copy_from(begin, static_cast<Buffer::size_type>(cursor - begin));
    return true;
  }

  bool ImageCodec::Decode(const uint8_t *data, const size_t size, Buffer &out) {
    CodecHeader header;
    if (size < sizeof(header)) {
      return false;
    }
    std::memcpy(&header, data, sizeof(header));
    const bool jpeg = header.type == static_cast<uint8_t>(ImageCompressionType::Jpeg);
    if (header.magic != MAGIC || header.use_green > 1u ||
        (header.type != static_cast<uint8_t>(ImageCompressionType::Lossless) && !jpeg) ||
        header.width == 0u || header.height == 0u || header.width > MAX_SIDE || header.height > MAX_SIDE ||
        header.pixels_offset > size - sizeof(header)) {
      return false;
    }
    const uint32_t width = header.width;
    const uint32_t height = header.height;
    const uint64_t raw_size = header.pixels_offset + uint64_t(width) * height * 4u;
    if (raw_size > std::numeric_limits<uint32_t>::max() / 2u) {
      return false;
    }
    const size_t blocks = (width + BLOCK - 1u) / BLOCK;
    const size_t widths_size = (blocks + 1u) / 2u;
    if (jpeg) {
#if defined(LIBCARLA_STREAMING_WITH_JPEG)
      const size_t jpeg_size = size - sizeof(header) - header.pixels_offset;
      // A JPEG takes a byte per 64 pixels at least, so a short message cannot ask for a huge image.
      if (jpeg_size < uint64_t(width) * height / 64u) {
        return false;
      }
      out.reset(raw_size);
      std::memcpy(out.data(), data + sizeof(header), header.pixels_offset);
      return DecodeJpeg(data + sizeof(header) + header.pixels_offset, jpeg_size,
          width, height, out.data() + header.pixels_offset);
#else
      return false;
#endif
    }
    // Every row takes its widths at least, so a short message cannot ask for a huge image.
    if (uint64_t(height) * 3u * widths_size > size - sizeof(header) - header.pixels_offset) {
      return false;
    }
    Rows rows(blocks * BLOCK);
    out.reset(raw_size);
    const uint8_t *cursor = data + sizeof(header);
    const uint8_t *const end = data + size;
    std::memcpy(out.data(), cursor, header.pixels_offset);
    cursor += header.pixels_offset;
    uint8_t *pixels = out.data() + header.pixels_offset;

    for (uint32_t y = 0u; y < height; ++y) {
      for (const size_t channel : CHANNEL_ORDER) {
        if (static_cast<size_t>(end - cursor) < widths_size) {
          return false;
        }
        const uint8_t *widths = cursor;
        cursor += widths_size;
        for (size_t b = 0u; b < blocks; ++b) {
          const unsigned bits = (widths[b / 2u] >> (4u * (b % 2u))) & 0xFu;
          uint8_t *residual = rows.residual + b * BLOCK;
          const size_t left = static_cast<size_t>(end - cursor);
          if (bits == 0u) {
            std::memset(residual, 0, BLOCK);
          } else if (bits > 8u || left < 2u * bits) {
            return false;
          } else if (left >= bits + 8u) {
            Unpack8(cursor, bits, residual);
            Unpack8(cursor + bits, bits, residual + 8u);
          } else {
            uint8_t tail[24u] = {};
            std::memcpy(tail, cursor, 2u * bits);
            Unpack8(tail, bits, residual);
            Unpack8(tail + bits, bits, residual + 8u);
          }
          cursor += 2u * bits;
        }
        Reconstruct(rows, channel, header.use_green && channel != 1u);
      }
      const uint8_t *blue = rows.now[0u];
      const uint8_t *green = rows.now[1u];
      const uint8_t *red = rows.now[2u];
      uint8_t *row = pixels + size_t(y) * width * 4u;
      for (size_t x = 0u; x < width; ++x) {
        row[4u * x] = blue[x];
        row[4u * x + 1u] = green[x];
        row[4u * x + 2u] = red[x];
        row[4u * x + 3u] = 255u;
      }
      rows.Swap();
    }
    return cursor == end;
  }

} // namespace detail
} // namespace streaming
} // namespace carla
