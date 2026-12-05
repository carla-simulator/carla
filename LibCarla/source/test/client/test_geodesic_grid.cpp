// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

// Road segment grid ids and junction grid ids must never collide in TrackTraffic.

#include "test.h"

#include <carla/Memory.h>
#include <carla/client/Map.h>
#include <carla/trafficmanager/InMemoryMap.h>
#include <carla/trafficmanager/SimpleWaypoint.h>

#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

namespace ctm = carla::traffic_manager;

namespace {

// A 100 m road into junction 1 (same id as an early road grid), going straight or turning right.
std::string RoadIntoJunctionOne() {
  const auto lanes = [](const std::string &lane_link) {
    return R"(
    <elevationProfile><elevation s="0" a="0" b="0" c="0" d="0"/></elevationProfile>
    <lateralProfile/>
    <lanes>
      <laneSection s="0">
        <center><lane id="0" type="none" level="false"/></center>
        <right>
          <lane id="-1" type="driving" level="false">)" + lane_link + R"(
            <width sOffset="0" a="3.5" b="0" c="0" d="0"/>
          </lane>
        </right>
      </laneSection>
    </lanes>
  </road>)";
  };
  const std::string road_lanes = lanes("");
  const std::string path_lanes = lanes(R"(
            <link><predecessor id="-1"/><successor id="-1"/></link>)");
  const std::string type = R"(
    <type s="0" type="town"><speed max="50" unit="km/h"/></type>)";
  return R"(<?xml version="1.0" encoding="UTF-8"?>
<OpenDRIVE>
  <header revMajor="1" revMinor="4" name="" version="1"
          north="100" south="-200" east="300" west="-100"/>
  <road name="In" length="100" id="10" junction="-1">
    <link><successor elementType="junction" elementId="1"/></link>)" + type + R"(
    <planView>
      <geometry s="0" x="0" y="0" hdg="0" length="100"><line/></geometry>
    </planView>)" + road_lanes + R"(
  <road name="Ahead" length="100" id="11" junction="-1">
    <link><predecessor elementType="junction" elementId="1"/></link>)" + type + R"(
    <planView>
      <geometry s="0" x="120" y="0" hdg="0" length="100"><line/></geometry>
    </planView>)" + road_lanes + R"(
  <road name="Right" length="100" id="12" junction="-1">
    <link><predecessor elementType="junction" elementId="1"/></link>)" + type + R"(
    <planView>
      <geometry s="0" x="110" y="-10" hdg="-1.5707963267948966" length="100"><line/></geometry>
    </planView>)" + road_lanes + R"(
  <road name="Straight" length="20" id="13" junction="1">
    <link>
      <predecessor elementType="road" elementId="10" contactPoint="end"/>
      <successor elementType="road" elementId="11" contactPoint="start"/>
    </link>)" + type + R"(
    <planView>
      <geometry s="0" x="100" y="0" hdg="0" length="20"><line/></geometry>
    </planView>)" + path_lanes + R"(
  <road name="Turn" length="15.707963267948966" id="14" junction="1">
    <link>
      <predecessor elementType="road" elementId="10" contactPoint="end"/>
      <successor elementType="road" elementId="12" contactPoint="start"/>
    </link>)" + type + R"(
    <planView>
      <geometry s="0" x="100" y="0" hdg="0" length="15.707963267948966">
        <arc curvature="-0.1"/>
      </geometry>
    </planView>)" + path_lanes + R"(
  <junction id="1" name="J">
    <connection id="0" incomingRoad="10" connectingRoad="13" contactPoint="start">
      <laneLink from="-1" to="-1"/>
    </connection>
    <connection id="1" incomingRoad="10" connectingRoad="14" contactPoint="start">
      <laneLink from="-1" to="-1"/>
    </connection>
  </junction>
</OpenDRIVE>
)";
}

} // namespace

TEST(GeodesicGrid, junction_and_road_grid_ids_are_disjoint) {
  auto world_map = carla::MakeShared<carla::client::Map>("junction_one", RoadIntoJunctionOne());
  ctm::InMemoryMap local_map(world_map);
  local_map.SetUp();

  std::set<ctm::GeoGridId> road_grids;
  std::set<ctm::GeoGridId> junction_grids;
  std::set<ctm::GeoGridId> road_segment_ids;
  for (const auto &waypoint : local_map.GetDenseTopology()) {
    if (waypoint->GetWaypoint()->IsJunction()) {
      junction_grids.insert(waypoint->GetGeodesicGridId());
    } else {
      road_grids.insert(waypoint->GetGeodesicGridId());
      road_segment_ids.insert(waypoint->GetSegmentGeodesicGridId());
    }
  }

  // The map does have a road grid numbered like the junction...
  ASSERT_EQ(road_segment_ids.count(1), 1u);
  // ... the junction is one grid, and no road grid shares its id.
  ASSERT_EQ(junction_grids.size(), 1u);
  EXPECT_EQ(*junction_grids.begin(), ctm::JunctionGeodesicGridId(1));
  EXPECT_EQ(road_grids.count(*junction_grids.begin()), 0u);
}

TEST(GeodesicGrid, grid_ids_survive_the_map_cache) {
  auto world_map = carla::MakeShared<carla::client::Map>("junction_one", RoadIntoJunctionOne());
  ctm::InMemoryMap built(world_map);
  built.SetUp();

  const auto path = std::filesystem::temp_directory_path() /
      ("carla_test_geodesic_grid_" + std::to_string(::testing::UnitTest::GetInstance()->random_seed()) + ".bin");
  ctm::InMemoryMap::Cook(world_map, path.string());
  std::vector<uint8_t> content;
  {
    std::ifstream file(path, std::ios::binary);
    content.assign(std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>());
  }
  std::filesystem::remove(path);
  ASSERT_FALSE(content.empty());

  // The cache stores plain 32-bit ids; the junction flag is added on resolve.
  ctm::InMemoryMap loaded(world_map);
  ASSERT_TRUE(loaded.Load(content));

  // Match waypoints by road, lane and s, since the cache stores s as a float and ids can change.
  const auto key = [](const ctm::SimpleWaypoint &waypoint) {
    const auto &w = *waypoint.GetWaypoint();
    return std::make_tuple(w.GetRoadId(), w.GetLaneId(), std::llround(w.GetDistance() * 1000.0));
  };
  std::map<decltype(key(std::declval<ctm::SimpleWaypoint &>())), ctm::GeoGridId> built_grids;
  for (const auto &waypoint : built.GetDenseTopology()) {
    built_grids[key(*waypoint)] = waypoint->GetGeodesicGridId();
  }
  const auto loaded_topology = loaded.GetDenseTopology();
  ASSERT_EQ(loaded_topology.size(), built_grids.size());
  for (const auto &waypoint : loaded_topology) {
    const auto it = built_grids.find(key(*waypoint));
    ASSERT_NE(it, built_grids.end());
    EXPECT_EQ(waypoint->GetGeodesicGridId(), it->second);
  }
}
