// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/trafficmanager/Parameters.h"
#include "carla/trafficmanager/Constants.h"

namespace carla {
namespace traffic_manager {

Parameters::Parameters() {

  /// Set default synchronous mode time out.
  synchronous_time_out = std::chrono::duration<int, std::milli>(10);
}

Parameters::~Parameters() {}

//////////////////////////////////// SETTERS //////////////////////////////////

void Parameters::SetHybridPhysicsMode(const bool mode_switch) {

  hybrid_physics_mode.store(mode_switch);
}

void Parameters::SetPercentageSpeedDifference(const ActorPtr &actor, const float percentage) {

  float new_percentage = std::min(100.0f, percentage);
  percentage_difference_from_speed_limit.AddEntry({actor->GetId(), new_percentage});
  if (exact_desired_speed.Contains(actor->GetId())) {
    exact_desired_speed.RemoveEntry(actor->GetId());
  }
}

void Parameters::SetLaneOffset(const ActorPtr &actor, const float offset) {
  const auto entry = std::make_pair(actor->GetId(), offset);
  lane_offset.AddEntry(entry);
}

void Parameters::SetDesiredSpeed(const ActorPtr &actor, const float value) {

  float new_value = std::max(0.0f, value);
  exact_desired_speed.AddEntry({actor->GetId(), new_value});
  if (percentage_difference_from_speed_limit.Contains(actor->GetId())) {
    percentage_difference_from_speed_limit.RemoveEntry(actor->GetId());
  }
}

void Parameters::SetGlobalPercentageSpeedDifference(const float percentage) {
  float new_percentage = std::min(100.0f, percentage);
  global_percentage_difference_from_limit = new_percentage;
}

void Parameters::SetGlobalLaneOffset(const float offset) {
  global_lane_offset = offset;
}

void Parameters::SetLargeVehicleWideTurn(const ActorPtr &actor, const bool enable) {
  const auto entry = std::make_pair(actor->GetId(), enable);
  large_vehicle_wide_turn.AddEntry(entry);
}

void Parameters::SetGlobalLargeVehicleWideTurn(const bool enable) {
  global_large_vehicle_wide_turn = enable;
}

void Parameters::SetCollisionDetection(const ActorPtr &reference_actor, const ActorPtr &other_actor, const bool detect_collision) {
  const ActorId reference_id = reference_actor->GetId();
  const ActorId other_id = other_actor->GetId();

  const auto ignored = ignore_collision.TryGet(reference_id);
  if (detect_collision) {
    if (ignored.has_value()) {
      const std::shared_ptr<AtomicActorSet> &actor_set = *ignored;
      if (actor_set->Contains(other_id)) {
        actor_set->Remove({other_id});
      }
    }
  } else {
    if (ignored.has_value()) {
      const std::shared_ptr<AtomicActorSet> &actor_set = *ignored;
      if (!actor_set->Contains(other_id)) {
        actor_set->Insert({other_actor});
      }
    } else {
      std::shared_ptr<AtomicActorSet> actor_set = std::make_shared<AtomicActorSet>();
      actor_set->Insert({other_actor});
      auto entry = std::make_pair(reference_id, actor_set);
      ignore_collision.AddEntry(entry);
    }
  }
}

void Parameters::SetForceLaneChange(const ActorPtr &actor, const bool direction) {

  const ChangeLaneInfo lane_change_info = {true, direction};
  const auto entry = std::make_pair(actor->GetId(), lane_change_info);
  force_lane_change.AddEntry(entry);
}

void Parameters::SetKeepSlowLanePercentage(const ActorPtr &actor, const float percentage) {

  const auto entry = std::make_pair(actor->GetId(), percentage);
  perc_keep_slow_lane.AddEntry(entry);
}


void Parameters::SetRandomLeftLaneChangePercentage(const ActorPtr &actor, const float percentage) {

  const auto entry = std::make_pair(actor->GetId(), percentage);
  perc_random_left.AddEntry(entry);
}

void Parameters::SetRandomRightLaneChangePercentage(const ActorPtr &actor, const float percentage) {

  const auto entry = std::make_pair(actor->GetId(), percentage);
  perc_random_right.AddEntry(entry);

}

void Parameters::SetUpdateVehicleLights(const ActorPtr &actor, const bool do_update) {

  const auto entry = std::make_pair(actor->GetId(), do_update);
  auto_update_vehicle_lights.AddEntry(entry);
}

void Parameters::SetAutoLaneChange(const ActorPtr &actor, const bool enable) {

  const auto entry = std::make_pair(actor->GetId(), enable);
  auto_lane_change.AddEntry(entry);
}

void Parameters::SetDistanceToLeadingVehicle(const ActorPtr &actor, const float distance) {

  float new_distance = std::max(0.0f, distance);
  const auto entry = std::make_pair(actor->GetId(), new_distance);
  distance_to_leading_vehicle.AddEntry(entry);
}

void Parameters::SetSynchronousMode(const bool mode_switch) {
  synchronous_mode.store(mode_switch);
}

void Parameters::SetSynchronousModeTimeOutInMiliSecond(const double time) {
  synchronous_time_out = std::chrono::duration<double, std::milli>(time);
}

void Parameters::SetGlobalDistanceToLeadingVehicle(const float dist) {

  distance_margin.store(dist);
}

void Parameters::SetPercentageRunningLight(const ActorPtr &actor, const float perc) {

  float new_perc = cg::Math::Clamp(perc, 0.0f, 100.0f);
  const auto entry = std::make_pair(actor->GetId(), new_perc);
  perc_run_traffic_light.AddEntry(entry);
}

void Parameters::SetPercentageRunningSign(const ActorPtr &actor, const float perc) {

  float new_perc = cg::Math::Clamp(perc, 0.0f, 100.0f);
  const auto entry = std::make_pair(actor->GetId(), new_perc);
  perc_run_traffic_sign.AddEntry(entry);
}

void Parameters::SetPercentageIgnoreVehicles(const ActorPtr &actor, const float perc) {

  float new_perc = cg::Math::Clamp(perc, 0.0f, 100.0f);
  const auto entry = std::make_pair(actor->GetId(), new_perc);
  perc_ignore_vehicles.AddEntry(entry);
}

void Parameters::SetPercentageIgnoreWalkers(const ActorPtr &actor, const float perc) {

  float new_perc = cg::Math::Clamp(perc,0.0f,100.0f);
  const auto entry = std::make_pair(actor->GetId(), new_perc);
  perc_ignore_walkers.AddEntry(entry);
}

void Parameters::SetHybridPhysicsRadius(const float radius) {
  float new_radius = std::max(radius, 0.0f);
  hybrid_physics_radius.store(new_radius);
}

void Parameters::SetOSMMode(const bool mode_switch) {
  osm_mode.store(mode_switch);
}

void Parameters::SetCustomPath(const ActorPtr &actor, const Path path, const bool empty_buffer) {
  const auto entry = std::make_pair(actor->GetId(), path);
  custom_path.AddEntry(entry);
  const auto entry2 = std::make_pair(actor->GetId(), empty_buffer);
  upload_path.AddEntry(entry2);
}

void Parameters::RemoveUploadPath(const ActorId &actor_id, const bool remove_path) {
  if (!remove_path) {
    upload_path.RemoveEntry(actor_id);
  } else {
    custom_path.RemoveEntry(actor_id);
  }
}

void Parameters::UpdateUploadPath(const ActorId &actor_id, const Path path) {
  custom_path.RemoveEntry(actor_id);
  const auto entry = std::make_pair(actor_id, path);
  custom_path.AddEntry(entry);
}

void Parameters::SetImportedRoute(const ActorPtr &actor, const Route route, const bool empty_buffer) {
  const auto entry = std::make_pair(actor->GetId(), route);
  custom_route.AddEntry(entry);
  const auto entry2 = std::make_pair(actor->GetId(), empty_buffer);
  upload_route.AddEntry(entry2);
}

void Parameters::RemoveImportedRoute(const ActorId &actor_id, const bool remove_path) {
  if (!remove_path) {
    upload_route.RemoveEntry(actor_id);
  } else {
    custom_route.RemoveEntry(actor_id);
  }
}

void Parameters::UpdateImportedRoute(const ActorId &actor_id, const Route route) {
  custom_route.RemoveEntry(actor_id);
  const auto entry = std::make_pair(actor_id, route);
  custom_route.AddEntry(entry);
}

//////////////////////////////////// GETTERS //////////////////////////////////

float Parameters::GetHybridPhysicsRadius() const {

  return hybrid_physics_radius.load();
}

bool Parameters::GetSynchronousMode() const {
  return synchronous_mode.load();
}

double Parameters::GetSynchronousModeTimeOutInMiliSecond() const {
  return synchronous_time_out.count();
}

float Parameters::GetVehicleTargetVelocity(const ActorId &actor_id, const float speed_limit) const {

  float percentage_difference = global_percentage_difference_from_limit.load();

  if (const auto percentage = percentage_difference_from_speed_limit.TryGet(actor_id)) {
    percentage_difference = *percentage;
  } else if (const auto desired_speed = exact_desired_speed.TryGet(actor_id)) {
    return *desired_speed;
  }

  return speed_limit * (1.0f - percentage_difference / 100.0f);
}

float Parameters::GetLaneOffset(const ActorId &actor_id) const {
  return lane_offset.TryGet(actor_id).value_or(global_lane_offset.load());
}

bool Parameters::GetLargeVehicleWideTurn(const ActorId &actor_id) const {
  return large_vehicle_wide_turn.TryGet(actor_id).value_or(global_large_vehicle_wide_turn.load());
}

bool Parameters::GetCollisionDetection(const ActorId &reference_actor_id, const ActorId &other_actor_id) const {

  const auto ignored = ignore_collision.TryGet(reference_actor_id);
  return !(ignored.has_value() && (*ignored)->Contains(other_actor_id));
}

ChangeLaneInfo Parameters::GetForceLaneChange(const ActorId &actor_id) {

  return force_lane_change.Take(actor_id).value_or(ChangeLaneInfo{false, false});
}

float Parameters::GetKeepSlowLanePercentage(const ActorId &actor_id) {

  return perc_keep_slow_lane.TryGet(actor_id).value_or(-1.0f);
}

float Parameters::GetRandomLeftLaneChangePercentage(const ActorId &actor_id) {

  return perc_random_left.TryGet(actor_id).value_or(-1.0f);
}

float Parameters::GetRandomRightLaneChangePercentage(const ActorId &actor_id) {

  return perc_random_right.TryGet(actor_id).value_or(-1.0f);
}

bool Parameters::GetAutoLaneChange(const ActorId &actor_id) const {

  return auto_lane_change.TryGet(actor_id).value_or(true);
}

float Parameters::GetDistanceToLeadingVehicle(const ActorId &actor_id) const {

  return distance_to_leading_vehicle.TryGet(actor_id).value_or(distance_margin.load());
}

float Parameters::GetPercentageRunningLight(const ActorId &actor_id) const {

  return perc_run_traffic_light.TryGet(actor_id).value_or(0.0f);
}

float Parameters::GetPercentageRunningSign(const ActorId &actor_id) const {

  return perc_run_traffic_sign.TryGet(actor_id).value_or(0.0f);
}

float Parameters::GetPercentageIgnoreWalkers(const ActorId &actor_id) const {

  return perc_ignore_walkers.TryGet(actor_id).value_or(0.0f);
}

bool Parameters::GetUpdateVehicleLights(const ActorId &actor_id) const {
  return auto_update_vehicle_lights.TryGet(actor_id).value_or(false);
}

float Parameters::GetPercentageIgnoreVehicles(const ActorId &actor_id) const {

  return perc_ignore_vehicles.TryGet(actor_id).value_or(0.0f);
}

bool Parameters::GetHybridPhysicsMode() const {

  return hybrid_physics_mode.load();
}


bool Parameters::GetOSMMode() const {

  return osm_mode.load();
}

bool Parameters::GetUploadPath(const ActorId &actor_id) const {

  return upload_path.TryGet(actor_id).value_or(false);
}

Path Parameters::GetCustomPath(const ActorId &actor_id) const {

  return custom_path.TryGet(actor_id).value_or(Path{});
}


bool Parameters::GetUploadRoute(const ActorId &actor_id) const {

  return upload_route.TryGet(actor_id).value_or(false);
}

Route Parameters::GetImportedRoute(const ActorId &actor_id) const {

  return custom_route.TryGet(actor_id).value_or(Route{});
}


} // namespace traffic_manager
} // namespace carla
