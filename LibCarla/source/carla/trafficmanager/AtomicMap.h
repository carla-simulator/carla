// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <mutex>
#include <optional>
#include <unordered_map>

namespace carla {
namespace traffic_manager {

  template <typename Key, typename Value>
  class AtomicMap {

    private:

    mutable std::mutex map_mutex;
    std::unordered_map<Key, Value> map;

    public:

    AtomicMap() {}

    void AddEntry(const std::pair<Key, Value> &entry) {

      std::scoped_lock<std::mutex> lock(map_mutex);
      const Key& key = entry.first;
      if (map.find(key) != map.end()) {
        map.at(key) = entry.second;
      } else {
        map.insert(entry);
      }
    }

    bool Contains(const Key &key) const {

      std::scoped_lock<std::mutex> lock(map_mutex);
      return map.find(key) != map.end();
    }

    /// Copy of the value stored for @a key, or std::nullopt if there is none.
    /// The lookup and the copy happen under one lock, so a concurrent
    /// AddEntry or RemoveEntry cannot invalidate the value while it is read.
    std::optional<Value> TryGet(const Key &key) const {

      std::scoped_lock<std::mutex> lock(map_mutex);
      const auto it = map.find(key);
      if (it == map.end()) {
        return std::nullopt;
      }
      return it->second;
    }

    /// Removes the entry for @a key and returns its value, or std::nullopt if
    /// there is none, under one lock.
    std::optional<Value> Take(const Key &key) {

      std::scoped_lock<std::mutex> lock(map_mutex);
      const auto it = map.find(key);
      if (it == map.end()) {
        return std::nullopt;
      }
      std::optional<Value> value{std::move(it->second)};
      map.erase(it);
      return value;
    }

    void RemoveEntry(const Key &key) {

      std::scoped_lock<std::mutex> lock(map_mutex);
      map.erase(key);
    }

  };

} // namespace traffic_manager
} // namespace carla
