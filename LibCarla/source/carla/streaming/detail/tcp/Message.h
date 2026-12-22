// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/ListView.h"
#include "carla/Buffer.h"
#include "carla/BufferView.h"
#include "carla/Debug.h"
#include "carla/NonCopyable.h"
#include "carla/streaming/detail/ImageCodec.h"
#include "carla/streaming/detail/Types.h"

#include <boost/asio/buffer.hpp>

#include <array>
#include <exception>
#include <limits>
#include <memory>
#include <mutex>
#include <string>

namespace carla {
namespace streaming {
namespace detail {
namespace tcp {

  /// Serialization of a set of buffers to be sent over a TCP socket as a single
  /// message. Template paramenter @a MaxNumberOfBuffers imposes a compile-time
  /// limit on the maximum number of buffers that can be included in a single
  /// message.
  template <size_t MaxNumberOfBuffers>
  class MessageTmpl
    : public std::enable_shared_from_this<MessageTmpl<MaxNumberOfBuffers>>,
      private NonCopyable {
  public:

    static constexpr size_t max_size() {
      return MaxNumberOfBuffers;
    }

  private:

    MessageTmpl(size_t) {}

    template <typename... Buffers>
    MessageTmpl(size_t size, SharedBufferView buffer, Buffers... buffers)
      : MessageTmpl(size, buffers...) {
      ++_number_of_buffers;
      _total_size += buffer->size();
      _buffer_views[1u + size - _number_of_buffers] = buffer->cbuffer();
      _buffers[size - _number_of_buffers] = buffer;
    }

  public:

    template <typename... Buffers>
    MessageTmpl(SharedBufferView buf, Buffers... buffers)
      : MessageTmpl(sizeof...(Buffers) + 1u, buf, buffers...) {
      static_assert(sizeof...(Buffers) < max_size(), "Too many buffers!");
      _buffer_views[0u] = boost::asio::buffer(&_total_size, sizeof(_total_size));
    }

    /// Let the sessions whose client takes it send this message compressed.
    void SetCompression(const ImageCompression &compression) {
      _compression = compression;
    }

    /// This message compressed, or null if it was not asked for, the client
    /// cannot restore it (@a decodable, a bit per ImageCompressionType) or it
    /// does not get smaller. It is compressed once, by the first session that asks.
    std::shared_ptr<const MessageTmpl> GetCompressed(uint32_t decodable) const {
      if ((decodable & (1u << static_cast<uint32_t>(_compression.type))) == 0u) {
        return nullptr;
      }
      DEBUG_ASSERT_EQ(_number_of_buffers, 2u);
      std::call_once(_compress_once, [this]() {
        Buffer buffer;
        if (ImageCodec::Encode(
            _compression,
            _buffers[0u]->data(), _buffers[0u]->size(),
            _buffers[1u]->data(), _buffers[1u]->size(),
            buffer)) {
          auto message = std::make_shared<MessageTmpl>(BufferView::CreateFrom(std::move(buffer)));
          message->_wire_size = message->_total_size | COMPRESSED_MESSAGE_FLAG;
          message->_buffer_views[0u] = boost::asio::buffer(&message->_wire_size, sizeof(message->_wire_size));
          _compressed = std::move(message);
        }
      });
      return _compressed;
    }

    /// Size in bytes of the message excluding the header.
    auto size() const noexcept {
      return _total_size;
    }

    bool empty() const noexcept {
      return size() == 0u;
    }

    auto GetBufferSequence() const {
      auto begin = _buffer_views.begin();
      return MakeListView(begin, begin + _number_of_buffers + 1u);
    }

  private:

    message_size_type _number_of_buffers = 0u;

    message_size_type _total_size = 0u;

    /// The size as sent, flag included, if this message is compressed.
    message_size_type _wire_size = 0u;

    ImageCompression _compression;

    mutable std::once_flag _compress_once;

    mutable std::shared_ptr<const MessageTmpl> _compressed;

    std::array<SharedBufferView, MaxNumberOfBuffers> _buffers;

    std::array<boost::asio::const_buffer, MaxNumberOfBuffers + 1u> _buffer_views;
  };

  /// A TCP message containing a maximum of 2 buffers. This is optimized for a
  /// header and body sort of messages.
  using Message = MessageTmpl<2u>;

} // namespace tcp
} // namespace detail
} // namespace streaming
} // namespace carla
