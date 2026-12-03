// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

// The Traffic Manager's Parameters keep the per-vehicle settings in
// AtomicMaps. The Traffic Manager's step reads them while API and RPC threads
// add and remove entries, so a read must look the key up and copy the value
// under one lock: a Contains() followed by a separate lookup can find the
// entry gone in between, and a reference returned after the lock is released
// can be overwritten or erased by another thread while it is read.

#include "test.h"

#include <carla/trafficmanager/AtomicMap.h>

#include <atomic>
#include <thread>
#include <vector>

using carla::traffic_manager::AtomicMap;

TEST(AtomicMap, try_get_returns_a_copy_of_the_stored_value) {
  AtomicMap<int, std::vector<int>> map;
  EXPECT_FALSE(map.TryGet(1).has_value());

  map.AddEntry({1, {1, 2, 3}});
  const auto value = map.TryGet(1);
  ASSERT_TRUE(value.has_value());
  EXPECT_EQ(*value, (std::vector<int>{1, 2, 3}));

  // The copy outlives the entry, and overwriting the entry does not change it.
  map.AddEntry({1, {4}});
  map.RemoveEntry(1);
  EXPECT_EQ(*value, (std::vector<int>{1, 2, 3}));
  EXPECT_FALSE(map.TryGet(1).has_value());
}

TEST(AtomicMap, take_returns_the_value_once_and_removes_it) {
  AtomicMap<int, float> map;
  EXPECT_FALSE(map.Take(7).has_value());

  map.AddEntry({7, 0.5f});
  const auto taken = map.Take(7);
  ASSERT_TRUE(taken.has_value());
  EXPECT_EQ(*taken, 0.5f);
  EXPECT_FALSE(map.Contains(7));
  EXPECT_FALSE(map.Take(7).has_value());
}

TEST(AtomicMap, try_get_is_safe_against_concurrent_add_and_remove) {
  // A writer keeps adding and removing entries while a reader looks one key
  // up: every read is either empty or the value that key is always stored
  // with, and nothing throws.
  constexpr int kKey = 3;
  constexpr int kIterations = 20000;
  AtomicMap<int, std::vector<int>> map;
  std::atomic<bool> done{false};

  std::thread writer([&]() {
    for (int i = 0; i < kIterations; ++i) {
      map.AddEntry({kKey, {kKey, kKey}});
      for (int k = 100; k < 132; ++k) {
        map.AddEntry({k, {k}});
      }
      map.RemoveEntry(kKey);
      for (int k = 100; k < 132; ++k) {
        map.RemoveEntry(k);
      }
    }
    done = true;
  });

  bool all_reads_valid = true;
  while (!done) {
    const auto value = map.TryGet(kKey);
    if (value.has_value() && *value != std::vector<int>{kKey, kKey}) {
      all_reads_valid = false;
    }
  }
  writer.join();

  EXPECT_TRUE(all_reads_valid);
}
