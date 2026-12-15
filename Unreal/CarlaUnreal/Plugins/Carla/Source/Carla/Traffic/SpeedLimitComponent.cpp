// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "SpeedLimitComponent.h"
#include "Carla/Game/CarlaStatics.h"
#include "Carla/Vehicle/CarlaWheeledVehicle.h"
#include "Carla/Vehicle/WheeledVehicleAIController.h"

#include <util/disable-ue4-macros.h>
#include "carla/geom/Transform.h"
#include "carla/road/element/Waypoint.h"
#include "carla/road/element/RoadInfoSignal.h"
#include <util/enable-ue4-macros.h>

#include <util/ue-header-guard-begin.h>
#include "Game/CarlaStatics.h"
#include <util/ue-header-guard-end.h>

void USpeedLimitComponent::SetSpeedLimit(float Limit)
{
  SpeedLimit = Limit;
}

void USpeedLimitComponent::InitializeSign(const carla::road::Map &Map)
{
  const double epsilon = 0.00001;

  auto References = GetAllReferencesToThisSignal(Map);
  auto* Signal = GetSignal(Map);
  if (Signal)
  {
    // A 274 sign's value converted from its unit, the same limit the
    // OpenDRIVE map applies once the sign is passed.
    const auto Limit = Signal->GetSpeedLimitKmh();
    SetSpeedLimit(Limit.has_value() ? static_cast<float>(*Limit) : Signal->GetValue());
  }

  for (auto& Reference : References)
  {
    auto RoadId = Reference.first;
    const auto* SignalReference = Reference.second;
    for(auto &val : SignalReference->GetValidities())
    {
      for(auto lane : carla::geom::Math::GenerateRange(val._from_lane, val._to_lane))
      {
        if(lane == 0)
          continue;

        auto signal_waypoint_optional = Map.GetWaypoint(RoadId, lane, SignalReference->GetS());
        if (!signal_waypoint_optional)
        {
          carla::log_warning("SpeedLimitComponent: no lane", lane, "on road", RoadId, "at s", SignalReference->GetS(), "; ignored");
          continue;
        }
        auto signal_waypoint = signal_waypoint_optional.value();

        if(Map.GetLane(signal_waypoint).GetType() != cr::Lane::LaneType::Driving)
          continue;

        // Get 90% of the half size of the width of the lane
        float BoxSize = static_cast<float>(
            0.7f*Map.GetLaneWidth(signal_waypoint)*0.5);
        // Prevent a situation where the road width is 0,
        // this could happen in a lane that is just appearing
        BoxSize = std::max(0.01f, BoxSize);
        // Get min and max
        double LaneLength = Map.GetLane(signal_waypoint).GetLength();
        double LaneDistance = Map.GetLane(signal_waypoint).GetDistance();
        // Step back against the lane's direction of travel, which left-hand traffic reverses.
        if(Map.GetLane(signal_waypoint).IsPositiveDirection())
        {
          signal_waypoint.s = FMath::Clamp(signal_waypoint.s - BoxSize,
              LaneDistance + epsilon, LaneDistance + LaneLength - epsilon);
        }
        else
        {
          signal_waypoint.s = FMath::Clamp(signal_waypoint.s + BoxSize,
              LaneDistance + epsilon, LaneDistance + LaneLength - epsilon);
        }
        float UnrealBoxSize = 100*BoxSize;
        FTransform BoxTransform = Map.ComputeTransform(signal_waypoint);
        if (HasEffectTriggerVolumeAt(BoxTransform.GetLocation()))
        {
          continue;
        }
        GenerateSpeedBox(BoxTransform, UnrealBoxSize);
      }
    }
  }

}

void USpeedLimitComponent::GenerateSpeedBox(const FTransform BoxTransform, float BoxSize)
{
  UBoxComponent* BoxComponent = GenerateTriggerBox(BoxTransform, BoxSize);
  BoxComponent->OnComponentBeginOverlap.AddDynamic(this, &USpeedLimitComponent::OnOverlapBeginSpeedLimitBox);
  AddEffectTriggerVolume(BoxComponent);
}

void USpeedLimitComponent::OnOverlapBeginSpeedLimitBox(UPrimitiveComponent *OverlappedComp,
    AActor *OtherActor,
    UPrimitiveComponent *OtherComp,
    int32 OtherBodyIndex,
    bool bFromSweep,
    const FHitResult &SweepResult)
{
  ACarlaWheeledVehicle* Vehicle = Cast<ACarlaWheeledVehicle>(OtherActor);
  if (Vehicle)
  {
    auto Controller = Cast<AWheeledVehicleAIController>(Vehicle->GetController());
    if (Controller)
    {
      Controller->SetSpeedLimit(SpeedLimit);
    }
  }
}
