// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

// The Traffic Manager's InMemoryMap must free its waypoint graph when it is
// destroyed. Its SimpleWaypoints link to each other (next, previous, left and
// right) through shared pointers, so the graph is freed only if the map breaks
// those cycles: before, every Traffic Manager shut down and every map rebuild
// leaked the whole graph.

#include "test.h"

#include <carla/Memory.h>
#include <carla/client/Map.h>
#include <carla/trafficmanager/CachedSimpleWaypoint.h>
#include <carla/trafficmanager/InMemoryMap.h>
#include <carla/trafficmanager/SimpleWaypoint.h>

#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <memory>
#include <string>
#include <vector>

using carla::traffic_manager::CachedSimpleWaypoint;
using carla::traffic_manager::InMemoryMap;
using carla::traffic_manager::SimpleWaypoint;

namespace {

// A straight 200 m road with two driving lanes in the same direction: its
// waypoints have next/previous links and left/right lane change links.
std::string TwoLaneRoad() {
  return R"(<?xml version="1.0" encoding="UTF-8"?>
<OpenDRIVE>
  <header revMajor="1" revMinor="4" name="" version="1"
          north="100" south="-100" east="300" west="-100"/>
  <road name="R0" length="200" id="0" junction="-1">
    <type s="0" type="town"><speed max="50" unit="km/h"/></type>
    <planView>
      <geometry s="0" x="0" y="0" hdg="0" length="200"><line/></geometry>
    </planView>
    <elevationProfile><elevation s="0" a="0" b="0" c="0" d="0"/></elevationProfile>
    <lateralProfile/>
    <lanes>
      <laneSection s="0">
        <center><lane id="0" type="none" level="false"/></center>
        <right>
          <lane id="-1" type="driving" level="false">
            <width sOffset="0" a="3.5" b="0" c="0" d="0"/>
          </lane>
          <lane id="-2" type="driving" level="false">
            <width sOffset="0" a="3.5" b="0" c="0" d="0"/>
          </lane>
        </right>
      </laneSection>
    </lanes>
  </road>
</OpenDRIVE>
)";
}

} // namespace

TEST(InMemoryMap, frees_its_waypoints_when_destroyed) {
  const auto world_map = carla::MakeShared<carla::client::Map>("two_lanes", TwoLaneRoad());

  std::vector<std::weak_ptr<SimpleWaypoint>> waypoints;
  bool linked_along = false;
  bool linked_across = false;
  {
    auto local_map = std::make_shared<InMemoryMap>(world_map);
    local_map->SetUp();
    for (const auto &waypoint : local_map->GetDenseTopology()) {
      linked_along = linked_along || !waypoint->GetNextWaypoint().empty();
      linked_across = linked_across ||
          waypoint->GetLeftWaypoint() != nullptr ||
          waypoint->GetRightWaypoint() != nullptr;
      waypoints.emplace_back(waypoint);
    }
  }

  // The graph had the links that make cycles...
  ASSERT_FALSE(waypoints.empty());
  ASSERT_TRUE(linked_along);
  ASSERT_TRUE(linked_across);
  // ... and none of its waypoints outlived the map.
  size_t alive = 0u;
  for (const auto &waypoint : waypoints) {
    alive += waypoint.expired() ? 0u : 1u;
  }
  EXPECT_EQ(alive, 0u) << alive << " of " << waypoints.size()
                       << " waypoints outlived their InMemoryMap";
}

TEST(InMemoryMap, frees_the_waypoints_of_a_rejected_cache) {
  auto world_map = carla::MakeShared<carla::client::Map>("two_lanes", TwoLaneRoad());

  // Cook the cache of the map, then make the last record that has a previous
  // waypoint link to a waypoint the cache does not have. Load() reads and
  // links the records before it, then rejects the cache at that link.
  const auto path = std::filesystem::temp_directory_path() /
      ("carla_test_rejected_cache_" + std::to_string(::testing::UnitTest::GetInstance()->random_seed()) + ".bin");
  InMemoryMap::Cook(world_map, path.string());
  std::vector<uint8_t> content;
  {
    std::ifstream file(path, std::ios::binary);
    content.assign(std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>());
  }
  std::filesystem::remove(path);
  ASSERT_GE(content.size(), sizeof(uint32_t));

  uint32_t total = 0u;
  std::memcpy(&total, content.data(), sizeof(total));
  unsigned long pos = sizeof(total);
  unsigned long dangling_link = 0u;
  for (uint32_t i = 0u; i < total; ++i) {
    const unsigned long start = pos;
    CachedSimpleWaypoint record;
    record.Read(content, pos);
    ASSERT_LE(pos, content.size());
    if (!record.previous_waypoints.empty()) {
      // id, road, section, lane and s; the next list; the previous list.
      dangling_link = start + 24u + 2u + 8u * record.next_waypoints.size() +
          2u + 8u * (record.previous_waypoints.size() - 1u);
    }
  }
  ASSERT_GT(dangling_link, 0u);
  const uint64_t missing_id = 0xDEADBEEFDEADBEEFull;
  std::memcpy(&content[dangling_link], &missing_id, sizeof(missing_id));

  std::weak_ptr<const carla::client::Map> map_alive = world_map;
  {
    InMemoryMap local_map(world_map);
    ASSERT_FALSE(local_map.Load(content));
    EXPECT_TRUE(local_map.GetDenseTopology().empty());
  }

  // Every waypoint holds the map: it is freed only if no waypoint outlived
  // the rejected load.
  world_map.reset();
  EXPECT_TRUE(map_alive.expired())
      << "waypoints of the rejected cache outlived their InMemoryMap";
}
