// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/trafficmanager/TrafficManagerGeometry.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>

#include "carla/trafficmanager/Constants.h"

namespace carla {
namespace traffic_manager {

using constants::Collision::EPSILON;
using constants::MotionPlan::PI;

float GetThreePointCircleRadius(
    cg::Location first_location,
    cg::Location middle_location,
    cg::Location last_location) {

  // Work in a frame local to the middle point. The previous circumcenter
  // formulation differenced products of squared world coordinates
  // (x1*x1 - x3*x3, ...): at |coords| ~200 m those products are ~4e4 with
  // float32's ~7 significant digits, so curvature-scale differences cancel
  // catastrophically and the returned radius is noise. Translating to a
  // local frame removes the large common offset before any squaring.
  const float ax{first_location.x - middle_location.x};
  const float ay{first_location.y - middle_location.y};
  const float bx{last_location.x - middle_location.x};
  const float by{last_location.y - middle_location.y};

  // Circumradius R = (|AB| * |CB| * |AC|) / (4 * area), with
  // 2 * area = |ax * by - ay * bx|.
  const float cross{ax * by - ay * bx};
  if (std::abs(cross) <= EPSILON) {
    return std::numeric_limits<float>::max();  // collinear points
  }
  const float side_a{std::sqrt(ax * ax + ay * ay)};
  const float side_b{std::sqrt(bx * bx + by * by)};
  const float side_c{std::sqrt((ax - bx) * (ax - bx) + (ay - by) * (ay - by))};
  return (side_a * side_b * side_c) / (2.0f * std::abs(cross));
}

std::pair<cg::Location, uint64_t> InterpolateBufferAt(
    const std::vector<cg::Location> &waypoint_locations,
    float target_distance,
    cg::Location vehicle_location) {

  if (waypoint_locations.empty()) {
    return std::make_pair(vehicle_location, 0u);
  }

  if (waypoint_locations.size() == 1u) {
    return std::make_pair(waypoint_locations.front(), 0u);
  }

  const float target_square_distance{target_distance * target_distance};

  // Walk every waypoint and find the first one whose distance is greater than
  // or equal to target_distance. That waypoint is the upper bracket; the one
  // before it is the lower bracket.
  size_t closest_index{0u};
  size_t farthest_index{0u};
  bool found_bracket{false};
  for (size_t i = 0u; i < waypoint_locations.size(); ++i) {
    const float close_dist_square{vehicle_location.DistanceSquared(waypoint_locations.at(i))};

    if (close_dist_square < target_square_distance) {
      closest_index = i;
    } else {
      farthest_index = i;
      found_bracket = true;
      break;
    }
  }

  // Target distance is beyond every waypoint in the buffer: clamp to the
  // last waypoint instead of extrapolating off the front segment.
  if (!found_bracket) {
    const size_t last_index{waypoint_locations.size() - 1u};
    return std::make_pair(waypoint_locations.at(last_index), last_index);
  }

  // Target distance is shorter than the distance to the first waypoint:
  // bracket with the first segment so the interpolation produces a point
  // ahead of the vehicle along the planned path.
  if (closest_index == 0u && farthest_index == 0u) {
    farthest_index = 1u;
  }

  const cg::Location target_close_location{waypoint_locations.at(closest_index)};
  const cg::Location target_far_location{waypoint_locations.at(farthest_index)};
  const float target_close_distance{vehicle_location.Distance(target_close_location)};
  const float target_far_distance{vehicle_location.Distance(target_far_location)};

  // Guard against the bracketing pair coinciding (zero denominator).
  const float span{target_far_distance - target_close_distance};
  if (std::abs(span) <= EPSILON) {
    return std::make_pair(target_close_location, closest_index);
  }

  const float t{(target_distance - target_close_distance) / span};
  const cg::Location target_location{
      target_close_location.x + (target_far_location.x - target_close_location.x) * t,
      target_close_location.y + (target_far_location.y - target_close_location.y) * t,
      target_close_location.z + (target_far_location.z - target_close_location.z) * t};

  return std::make_pair(target_location, closest_index);
}

std::pair<cg::Location, uint64_t> GetTargetData(
    const Buffer &waypoint_buffer,
    float target_distance,
    cg::Location vehicle_location) {

  std::vector<cg::Location> locations;
  locations.reserve(waypoint_buffer.size());
  for (const SimpleWaypointPtr &waypoint : waypoint_buffer) {
    locations.emplace_back(waypoint->GetLocation());
  }
  return InterpolateBufferAt(locations, target_distance, vehicle_location);
}

float GetPathSpeedLimit(
    const std::vector<cg::Location> &path,
    const float path_start_offset,
    const float sample_spacing,
    const float lateral_acceleration,
    const float braking_deceleration,
    const float max_speed) {

  if (path.size() < 3u || sample_spacing <= 0.0f) {
    return max_speed;
  }

  float speed_limit = max_speed;
  std::array<cg::Location, 3> samples{path.front(), path.front(), path.front()};
  uint32_t sample_count = 1u;
  cg::Location previous_location = path.front();
  float travelled = 0.0f;
  float next_sample_at = sample_spacing;

  for (const cg::Location &location : path) {
    const float segment = location.Distance(previous_location);
    const float segment_start = travelled;
    travelled += segment;

    while (segment > EPSILON && travelled >= next_sample_at) {
      const float fraction = (next_sample_at - segment_start) / segment;
      samples = {samples[1], samples[2],
                 cg::Location{previous_location.x + (location.x - previous_location.x) * fraction,
                              previous_location.y + (location.y - previous_location.y) * fraction,
                              previous_location.z + (location.z - previous_location.z) * fraction}};
      // Braking distance is measured to the first of the three samples.
      const float distance_to_arc =
          path_start_offset + next_sample_at - 2.0f * sample_spacing;
      next_sample_at += sample_spacing;

      if (++sample_count < 3u) {
        continue;
      }
      const float radius = GetThreePointCircleRadius(samples[0], samples[1], samples[2]);
      speed_limit = std::min(
          speed_limit,
          std::sqrt(radius * lateral_acceleration +
                    2.0f * braking_deceleration * std::max(distance_to_arc, 0.0f)));
    }
    previous_location = location;
  }

  return speed_limit;
}

float LargeVehicleJunctionOffsetProfile(
    float t,
    float max_offset,
    float max_offset_point,
    float inboard_scale) {

  t = std::clamp(t, 0.0f, 1.0f);

  // From +offset (inboard, near the exit) to -offset (outboard, near the
  // entry); entry and exit stay at 0 for a smooth transition. The vehicle
  // opens up at the entry to perform a wider turn, then returns along a
  // straighter trajectory.
  float offset{0.0f};
  if (t < max_offset_point) {
    const float a{t / max_offset_point};
    offset = max_offset * 0.5f * (1.0f - std::cos(PI * a));
  } else if (t < 1.0f - max_offset_point) {
    const float a{(t - max_offset_point) / (1.0f - 2.0f * max_offset_point)};
    offset = max_offset * std::cos(PI * a);
  } else {
    const float a{(t - (1.0f - max_offset_point)) / max_offset_point};
    offset = -max_offset * 0.5f * (1.0f + std::cos(PI * a));
  }

  // Attenuate the inboard (positive) excursion — the exit "cut-in" that drives
  // a long vehicle's rear into the inside shoulder — while preserving the
  // outboard (negative) swing that opens the turn up.
  if (offset > 0.0f) {
    offset *= inboard_scale;
  }
  return offset;
}

float LargeVehicleOffsetMagnitude(
    float vehicle_length,
    float reference_length,
    float gain,
    float offset_cap) {

  const float scaled{gain * (vehicle_length - reference_length)};
  return std::clamp(scaled, 0.0f, offset_cap);
}

bool IsOffsetSideOccupied(
    cg::Location ego_location,
    cg::Vector3D ego_forward,
    cg::Vector3D offset_direction,
    float offset_magnitude,
    float lateral_clearance,
    float longitudinal_window,
    const std::vector<std::pair<cg::Location, float>> &neighbours) {

  for (const auto &[location, radius] : neighbours) {
    const cg::Vector3D relative{
        location.x - ego_location.x,
        location.y - ego_location.y,
        0.0f};
    const float lateral{relative.x * offset_direction.x + relative.y * offset_direction.y};
    const float longitudinal{relative.x * ego_forward.x + relative.y * ego_forward.y};

    const bool on_offset_side{
        lateral > -radius
        && lateral <= offset_magnitude + lateral_clearance + radius};
    const bool alongside{std::abs(longitudinal) <= longitudinal_window + radius};

    if (on_offset_side && alongside) {
      return true;
    }
  }
  return false;
}

bool IsSpaceBlocked(
    cg::Location ego_location,
    cg::Vector3D direction,
    float bumper_offset,
    float half_width,
    float clearance,
    float vertical_range,
    const std::vector<std::pair<cg::Location, float>> &neighbours) {

  const float norm{std::sqrt(direction.x * direction.x + direction.y * direction.y)};
  if (norm < EPSILON) {
    return false;
  }
  const float direction_x{direction.x / norm};
  const float direction_y{direction.y / norm};

  for (const auto &[location, radius] : neighbours) {
    if (std::abs(location.z - ego_location.z) > vertical_range) {
      continue;
    }
    const float dx{location.x - ego_location.x};
    const float dy{location.y - ego_location.y};
    const float longitudinal{dx * direction_x + dy * direction_y};
    const float lateral{dy * direction_x - dx * direction_y};

    // Nearest point of the box to the neighbour's centre.
    const float box_longitudinal{std::clamp(longitudinal, bumper_offset, bumper_offset + clearance)};
    const float box_lateral{std::clamp(lateral, -half_width, half_width)};
    const float gap_longitudinal{longitudinal - box_longitudinal};
    const float gap_lateral{lateral - box_lateral};

    if (gap_longitudinal * gap_longitudinal + gap_lateral * gap_lateral <= radius * radius) {
      return true;
    }
  }
  return false;
}

}  // namespace traffic_manager
}  // namespace carla
