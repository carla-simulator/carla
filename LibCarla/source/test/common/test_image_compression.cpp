// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "test.h"
#include "io_context_running.h"

#include <carla/BufferView.h>
#include <carla/streaming/detail/ImageCodec.h>
#include <carla/streaming/detail/tcp/Client.h>
#include <carla/streaming/detail/tcp/Server.h>
#include <carla/streaming/low_level/Client.h>
#include <carla/streaming/low_level/Server.h>

#include <boost/asio/connect.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/write.hpp>

#include <chrono>
#include <cstring>
#include <random>
#include <thread>
#include <vector>

#if defined(LIBCARLA_STREAMING_WITH_JPEG)
#  include <cstdio>
#  include <jpeglib.h>
#endif

using namespace carla::streaming::detail;
using namespace std::chrono_literals;

namespace {

  constexpr uint32_t PREFIX = 12u;

  /// PREFIX bytes and an image: smooth, with a little noise, and opaque.
  std::vector<uint8_t> MakeImage(uint32_t width, uint32_t height, int noise, uint32_t seed = 1u) {
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> dist(-noise, noise);
    std::vector<uint8_t> data(PREFIX + size_t(width) * height * 4u);
    for (uint32_t i = 0u; i < PREFIX; ++i) {
      data[i] = static_cast<uint8_t>(200u + i);
    }
    for (uint32_t y = 0u; y < height; ++y) {
      for (uint32_t x = 0u; x < width; ++x) {
        uint8_t *pixel = data.data() + PREFIX + (size_t(y) * width + x) * 4u;
        for (uint32_t c = 0u; c < 3u; ++c) {
          pixel[c] = static_cast<uint8_t>(static_cast<int>(x + 2u * y + 40u * c) + dist(rng));
        }
        pixel[3u] = 255u;
      }
    }
    return data;
  }

  ImageCompression Lossless(uint32_t width, uint32_t height) {
    return {ImageCompressionType::Lossless, PREFIX, width, height};
  }

  bool Encode(const std::vector<uint8_t> &data, const ImageCompression &options, carla::Buffer &out) {
    // The first 5 bytes play the part of the sensor header, which is a buffer of its own.
    return ImageCodec::Encode(options, data.data(), 5u, data.data() + 5u, data.size() - 5u, out);
  }

  void ExpectSame(const carla::Buffer &buffer, const std::vector<uint8_t> &data) {
    ASSERT_EQ(buffer.size(), data.size());
    ASSERT_EQ(std::memcmp(buffer.data(), data.data(), data.size()), 0);
  }

  carla::SharedBufferView View(const uint8_t *data, size_t size) {
    return carla::BufferView::CreateFrom(carla::Buffer(data, uint64_t(size)));
  }

} // namespace

#if defined(LIBCARLA_STREAMING_WITH_JPEG)
namespace {

  /// What the server registers, here with libjpeg.
  bool TestJpegEncoder(
      const uint8_t *pixels, uint32_t width, uint32_t height, uint8_t quality,
      size_t offset, carla::Buffer &out) {
    jpeg_compress_struct info;
    jpeg_error_mgr error;
    info.err = jpeg_std_error(&error);
    jpeg_create_compress(&info);
    unsigned char *buffer = nullptr;
    unsigned long size = 0u;
    jpeg_mem_dest(&info, &buffer, &size);
    info.image_width = width;
    info.image_height = height;
    info.input_components = 4;
    info.in_color_space = JCS_EXT_BGRA;
    jpeg_set_defaults(&info);
    jpeg_set_quality(&info, quality, TRUE);
    jpeg_start_compress(&info, TRUE);
    while (info.next_scanline < info.image_height) {
      JSAMPROW row = const_cast<uint8_t *>(pixels) + size_t(info.next_scanline) * width * 4u;
      jpeg_write_scanlines(&info, &row, 1u);
    }
    jpeg_finish_compress(&info);
    out.reset(uint64_t(offset + size));
    std::memcpy(out.data() + offset, buffer, size);
    jpeg_destroy_compress(&info);
    std::free(buffer);
    return true;
  }

  /// A plain libjpeg decode of @a jpeg, to BGRA.
  std::vector<uint8_t> ReferenceDecode(const carla::Buffer &jpeg) {
    jpeg_decompress_struct info;
    jpeg_error_mgr error;
    info.err = jpeg_std_error(&error);
    jpeg_create_decompress(&info);
    jpeg_mem_src(&info, jpeg.data(), static_cast<unsigned long>(jpeg.size()));
    jpeg_read_header(&info, TRUE);
    info.out_color_space = JCS_EXT_BGRA;
    jpeg_start_decompress(&info);
    std::vector<uint8_t> pixels(size_t(info.output_width) * info.output_height * 4u);
    while (info.output_scanline < info.output_height) {
      JSAMPROW row = pixels.data() + size_t(info.output_scanline) * info.output_width * 4u;
      jpeg_read_scanlines(&info, &row, 1u);
    }
    jpeg_finish_decompress(&info);
    jpeg_destroy_decompress(&info);
    return pixels;
  }

  double MeanError(const carla::Buffer &a, const std::vector<uint8_t> &b) {
    double sum = 0.0;
    for (size_t i = PREFIX; i < b.size(); ++i) {
      sum += std::abs(int(a.data()[i]) - int(b[i]));
    }
    return sum / double(b.size() - PREFIX);
  }

} // namespace
#endif // LIBCARLA_STREAMING_WITH_JPEG

TEST(image_compression, jpeg_comes_back_close_and_much_smaller) {
#if !defined(LIBCARLA_STREAMING_WITH_JPEG)
  GTEST_SKIP() << "built without JPEG";
#else
  ImageCodec::SetJpegEncoder(TestJpegEncoder);
  constexpr uint32_t W = 320u, H = 200u;
  const auto data = MakeImage(W, H, 2);
  for (const uint8_t quality : {50u, 90u, 100u}) {
    ImageCompression options{ImageCompressionType::Jpeg, PREFIX, W, H, quality};
    carla::Buffer compressed;
    ASSERT_TRUE(Encode(data, options, compressed));
    ASSERT_LT(compressed.size(), data.size() / 4u);
    carla::Buffer restored;
    ASSERT_TRUE(ImageCodec::Decode(compressed.data(), compressed.size(), restored));
    ASSERT_EQ(restored.size(), data.size());
    ASSERT_EQ(std::memcmp(restored.data(), data.data(), PREFIX), 0);
    // The pixels are those of the JPEG the encoder made, alpha 255 and all...
    carla::Buffer jpeg;
    ASSERT_TRUE(TestJpegEncoder(data.data() + PREFIX, W, H, quality, 0u, jpeg));
    const auto reference = ReferenceDecode(jpeg);
    ASSERT_EQ(reference.size(), data.size() - PREFIX);
    ASSERT_EQ(std::memcmp(restored.data() + PREFIX, reference.data(), reference.size()), 0);
    // ...and near the image (this one is all edges and noise, a hard case for JPEG).
    ASSERT_LT(MeanError(restored, data), quality >= 90u ? 4.0 : 8.0);
    // Damaged ones are refused, not crashed on.
    for (uint32_t size = 0u; size < compressed.size(); size += 1u + size / 20u) {
      carla::Buffer out;
      ImageCodec::Decode(compressed.data(), size, out);
    }
  }
  // No quality, or no encoder: not compressed.
  carla::Buffer out;
  ImageCompression bad{ImageCompressionType::Jpeg, PREFIX, W, H, 0u};
  ASSERT_FALSE(Encode(data, bad, out));
  ImageCodec::SetJpegEncoder(nullptr);
  bad.quality = 90u;
  ASSERT_FALSE(Encode(data, bad, out));
#endif
}

TEST(image_compression, restores_every_byte) {
  for (const uint32_t width : {16u, 17u, 31u, 33u, 64u, 799u}) {
    for (const uint32_t height : {24u, 61u}) {
      for (const int noise : {0, 1, 5, 20}) {
        const auto data = MakeImage(width, height, noise);
        carla::Buffer compressed;
        if (!Encode(data, Lossless(width, height), compressed)) {
          // Only a small, noisy image may fail to get smaller; it is then sent as it is.
          ASSERT_TRUE(width < 32u && noise >= 20) << width << 'x' << height << " noise " << noise;
          continue;
        }
        ASSERT_LT(compressed.size(), data.size());
        carla::Buffer restored;
        ASSERT_TRUE(ImageCodec::Decode(compressed.data(), compressed.size(), restored));
        ExpectSame(restored, data);
      }
    }
  }
}

TEST(image_compression, wraps_around_and_restores_random_pixels) {
  // Noise does not get smaller but for its alpha, which is what makes it fit.
  std::mt19937 rng(7u);
  auto data = MakeImage(640u, 48u, 0);
  for (size_t i = PREFIX; i < data.size(); ++i) {
    data[i] = (i - PREFIX) % 4u == 3u ? uint8_t(255u) : static_cast<uint8_t>(rng());
  }
  carla::Buffer compressed;
  ASSERT_TRUE(Encode(data, Lossless(640u, 48u), compressed));
  carla::Buffer restored;
  ASSERT_TRUE(ImageCodec::Decode(compressed.data(), compressed.size(), restored));
  ExpectSame(restored, data);
}

TEST(image_compression, refuses_what_is_not_the_image_described) {
  const auto data = MakeImage(64u, 32u, 1);
  carla::Buffer out;
  ASSERT_FALSE(Encode(data, Lossless(64u, 31u), out));
  ASSERT_FALSE(Encode(data, Lossless(0u, 32u), out));
  auto options = Lossless(64u, 32u);
  options.type = ImageCompressionType::None;
  ASSERT_FALSE(Encode(data, options, out));
  // Too small to be worth it.
  ASSERT_FALSE(Encode(MakeImage(1u, 1u, 0), Lossless(1u, 1u), out));
}

TEST(image_compression, survives_damaged_messages) {
  const auto data = MakeImage(97u, 40u, 6);
  carla::Buffer compressed;
  ASSERT_TRUE(Encode(data, Lossless(97u, 40u), compressed));
  carla::Buffer out;
  for (uint32_t size = 0u; size < compressed.size(); size += 1u + size / 50u) {
    const std::vector<uint8_t> cut(compressed.data(), compressed.data() + size);
    ASSERT_FALSE(ImageCodec::Decode(cut.data(), cut.size(), out)) << size;
  }
  std::mt19937 rng(3u);
  for (int i = 0; i < 3000; ++i) {
    std::vector<uint8_t> bad(compressed.data(), compressed.data() + compressed.size());
    for (int k = 0; k < 4; ++k) {
      bad[rng() % (k == 0 ? 24u : bad.size())] = static_cast<uint8_t>(rng());
    }
    ImageCodec::Decode(bad.data(), bad.size(), out); // Must not read or write out of bounds.
  }
}

TEST(image_compression, client_gets_the_same_message) {
  constexpr uint32_t W = 320u, H = 200u;
  const auto data = MakeImage(W, H, 2);
  io_context_running io;
  carla::streaming::low_level::Server<tcp::Server> server(io.service, TESTING_PORT);
  server.SetTimeout(5s);
  auto stream = server.MakeStream();
  std::atomic_size_t count{0u};
  std::atomic_size_t wrong{0u};
  carla::streaming::low_level::Client<tcp::Client> client;
  client.Subscribe(io.service, stream.token(), [&](carla::Buffer message) {
    if (message.size() != data.size() || std::memcmp(message.data(), data.data(), data.size()) != 0) {
      ++wrong;
    }
    ++count;
  });
  const auto head = View(data.data(), 5u);
  const auto body = View(data.data() + 5u, data.size() - 5u);
  for (int i = 0; i < 60; ++i) {
    std::this_thread::sleep_for(5ms);
    // Plain messages may come in between.
    if (i % 3 == 0) {
      stream.Write(head, body);
    } else {
      stream.WriteImage(head, body, Lossless(W, H));
    }
  }
  std::this_thread::sleep_for(50ms);
  // The io threads stop before the server goes, or a closing session finds it gone.
  io.stop();
  ASSERT_GE(count, 50u);
  ASSERT_EQ(wrong, 0u);
}

/// Talk to the server by hand: what is sent when subscribing, and the size word that comes back.
static uint32_t SizeWordFor(const std::vector<uint32_t> &extra, size_t &plain_size,
    ImageCompressionType type = ImageCompressionType::Lossless) {
  constexpr uint32_t W = 320u, H = 200u;
  const auto data = MakeImage(W, H, 2);
  plain_size = data.size();
  io_context_running io;
  carla::streaming::low_level::Server<tcp::Server> server(io.service, TESTING_PORT);
  server.SetTimeout(5s);
  auto stream = server.MakeStream();
  boost::asio::ip::tcp::socket socket(io.service);
  const token_type token(stream.token());
  socket.connect({boost::asio::ip::make_address("127.0.0.1"), token.to_tcp_endpoint().port()});
  std::vector<uint32_t> request{token.get_stream_id()};
  request.insert(request.end(), extra.begin(), extra.end());
  boost::asio::write(socket, boost::asio::buffer(request));
  std::this_thread::sleep_for(100ms);
  auto compression = Lossless(W, H);
  compression.type = type;
  stream.WriteImage(View(data.data(), 5u), View(data.data() + 5u, data.size() - 5u), compression);
  uint32_t size = 0u;
  boost::asio::read(socket, boost::asio::buffer(&size, sizeof(size)));
  // The io threads stop before the server goes, or a closing session finds it gone.
  io.stop();
  return size;
}

TEST(image_compression, older_client_gets_plain_messages) {
  size_t plain_size = 0u;
  ASSERT_EQ(SizeWordFor({}, plain_size), plain_size);
  ASSERT_EQ(SizeWordFor({0x12345678u}, plain_size), plain_size);
}

TEST(image_compression, newer_client_gets_a_smaller_message) {
  size_t plain_size = 0u;
  const uint32_t lossless = 1u << uint32_t(ImageCompressionType::Lossless);
  const uint32_t size = SizeWordFor({CLIENT_FEATURES_MAGIC | lossless}, plain_size);
  ASSERT_NE(size & COMPRESSED_MESSAGE_FLAG, 0u);
  ASSERT_LT(size & ~COMPRESSED_MESSAGE_FLAG, plain_size / 2u);
}

TEST(image_compression, client_gets_only_what_it_restores) {
  size_t plain_size = 0u;
  const uint32_t lossless = 1u << uint32_t(ImageCompressionType::Lossless);
  // JPEG asked for, but this client restores lossless only.
  ASSERT_EQ(SizeWordFor({CLIENT_FEATURES_MAGIC | lossless}, plain_size, ImageCompressionType::Jpeg), plain_size);
  // A word without the magic is not features.
  ASSERT_EQ(SizeWordFor({lossless}, plain_size), plain_size);
}
