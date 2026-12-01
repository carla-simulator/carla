// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/Buffer.h"
#include "carla/BufferView.h"
#include "carla/sensor/s11n/EpisodeStateSerializer.h"

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <utility>

namespace carla {
namespace sensor {
namespace s11n {

  /// Makes each whole snapshot a delta against the previous one when it can; derives privately only for the wire format's names.
  class DeltaSnapshotBuilder : private EpisodeStateSerializer {
  public:

    /// Writes to @a delta what changed since @a previous; false if episode, ids or order differ or nothing is saved.
    static bool Make(const BufferView &previous, const BufferView &current, Buffer &delta) {
      using Light = data::TrafficLightDynamicState;
      using Actor = data::ActorDynamicState;
      const size_t size = current.size();
      const unsigned char *old = previous.data();
      const unsigned char *now = current.data();
      Header header;
      if ((previous.size() != size) || (size < sizeof(header))) {
        return false;
      }
      std::memcpy(&header, now, sizeof(header));
      const size_t actors = sizeof(header) + size_t(header.traffic_light_count) * sizeof(Light);
      if ((std::memcmp(old, now, sizeof(header.episode_id)) != 0) ||
          (reinterpret_cast<const Header *>(old)->traffic_light_count != header.traffic_light_count) ||
          (actors > size) || ((size - actors) % sizeof(Actor) != 0u)) {
        return false;
      }
      // A light whose elapsed time only advanced by delta_seconds is one bit of this map instead of a record.
      const uint32_t light_count = header.traffic_light_count;
      const size_t map_size = sizeof(light_count) + (size_t(light_count) + 7u) / 8u;
      // Room for the map, every light as a record, and every actor whole plus its mask byte.
      delta.reset(static_cast<Buffer::size_type>(size + map_size + (size - actors) / sizeof(Actor)));
      unsigned char *const map = delta.data() + sizeof(header) + sizeof(light_count);
      std::memset(delta.data() + sizeof(header), 0, map_size);
      unsigned char *const lights = delta.data() + sizeof(header) + map_size;
      unsigned char *out = lights;
      header.traffic_light_count = 0u;
      bool advanced = false;
      size_t i = sizeof(header);
      // One loop per record size: only a memcmp of constant length is inlined, and a big map has a thousand lights.
      for (size_t light = 0u; i < actors; i += sizeof(Light), ++light) {
        if (std::memcmp(old + i, now + i, sizeof(Light)) == 0) {
          continue;
        }
        if (std::memcmp(old + i, now + i, sizeof(ActorId)) != 0) {
          return false;
        }
        Light expected;
        std::memcpy(&expected, old + i, sizeof(Light));
        expected.elapsed_time = AdvanceElapsed(expected.elapsed_time, header.delta_seconds);
        if (std::memcmp(&expected, now + i, sizeof(Light)) == 0) {
          map[light / 8u] = static_cast<unsigned char>(map[light / 8u] | (1u << (light % 8u)));
          advanced = true;
          continue;
        }
        std::memcpy(out, now + i, sizeof(Light));
        out += sizeof(Light);
        ++header.traffic_light_count;
      }
      if (advanced) {
        std::memcpy(delta.data() + sizeof(header), &light_count, sizeof(light_count));
        header.simulation_state = static_cast<SimulationState>(header.simulation_state | LightsAdvanced);
      } else {
        std::memmove(delta.data() + sizeof(header), lights, static_cast<size_t>(out - lights));
        out -= map_size;
      }
      for (; i < size; i += sizeof(Actor)) {
        if (std::memcmp(old + i, now + i, sizeof(Actor)) == 0) {
          continue;
        }
        if (std::memcmp(old + i, now + i, sizeof(ActorId)) != 0) {
          return false;
        }
        std::memcpy(out, now + i, sizeof(ActorId));
        unsigned char &mask = out[sizeof(ActorId)];
        mask = 0u;
        out += sizeof(ActorId) + 1u;
        for (size_t range = 0u; range < 8u; ++range) {
          const size_t begin = delta_ranges[range];
          const size_t bytes = delta_ranges[range + 1u] - begin;
          if (std::memcmp(old + i + begin, now + i + begin, bytes) != 0) {
            mask = static_cast<unsigned char>(mask | (1u << range));
            std::memcpy(out, now + i + begin, bytes);
            out += bytes;
          }
        }
      }
      const size_t delta_size = static_cast<size_t>(out - delta.data());
      if (delta_size >= size) {
        return false;
      }
      header.simulation_state = static_cast<SimulationState>(header.simulation_state | Delta);
      std::memcpy(delta.data(), &header, sizeof(header));
      delta.resize(delta_size);
      return true;
    }

    /// The delta of @a full against the previous whole message, or @a full itself; @a pop gives the delta's buffer and runs only when one is tried.
    template <typename PopBuffer>
    SharedBufferView Build(const SharedBufferView &full, uint64_t frame, bool listening, PopBuffer &&pop) {
      SharedBufferView result = full;
      // A delta applies on the frame before it: none after a frame that was not sent (a paused world skips them).
      if (_last_full && (frame == _last_frame + 1u) && listening) {
        Buffer buffer = pop();
        if (Make(*_last_full, *full, buffer)) {
          result = BufferView::CreateFrom(std::move(buffer));
        }
      }
      _last_full = full;
      _last_frame = frame;
      return result;
    }

  private:

    /// The last whole message and its frame: the next message is sent as its difference with this one.
    SharedBufferView _last_full;

    uint64_t _last_frame = 0u;
  };

} // namespace s11n
} // namespace sensor
} // namespace carla
