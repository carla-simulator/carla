// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/Buffer.h"

#include <cstdint>
#include <type_traits>

namespace carla {
namespace streaming {
namespace detail {

  using stream_id_type = uint32_t;

  using message_size_type = uint32_t;

  /// Set in the size of a message whose body is compressed (ImageCodec). Only
  /// sent to a client that said it takes it.
  constexpr message_size_type COMPRESSED_MESSAGE_FLAG = 1u << 31u;

  /// What a client sends after the stream id: these bits over the compression
  /// types it restores (1 << ImageCompressionType). A server that does not know
  /// it never reads it, and one that does not get it sends plain messages, so
  /// either side may be older.
  constexpr uint32_t CLIENT_FEATURES_MAGIC = 0x5A490000u;
  constexpr uint32_t CLIENT_FEATURES_MASK = 0xFFFF0000u;

  static_assert(
      std::is_same<message_size_type, Buffer::size_type>::value,
      "uint type mismatch!");

} // namespace detail
} // namespace streaming
} // namespace carla
