// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.


#include "TrafficLightComponent.h"
#include "Kismet/GameplayStatics.h"
#include "TrafficLightController.h"
#include "TrafficLightGroup.h"
#include "TrafficLightInterface.h"
#include "TrafficLightManager.h"
#include "Carla/Game/CarlaStatics.h"

#include <util/disable-ue4-macros.h>
#include <carla/road/element/RoadInfoSignal.h>
#include <util/enable-ue4-macros.h>


UTrafficLightComponent::UTrafficLightComponent()
  : Super()
{
}

void UTrafficLightComponent::InitializeSign(const carla::road::Map &Map)
{
  const double epsilon = 0.00001;

  auto References = GetAllReferencesToThisSignal(Map);

  for (auto& Reference : References)
  {
    auto RoadId = Reference.first;
    const auto* SignalReference = Reference.second;
    for(auto &validity : SignalReference->GetValidities())
    {
      for(auto lane : carla::geom::Math::GenerateRange(validity._from_lane, validity._to_lane))
      {
        if(lane == 0)
          continue;

        carla::road::element::Waypoint signal_waypoint;
        std::optional<carla::road::element::Waypoint> opt_signal_waypoint = Map.GetWaypoint(
            RoadId, lane, SignalReference->GetS());
        if(opt_signal_waypoint){
          signal_waypoint = opt_signal_waypoint.value();
        }else{
          continue;
        }

        if (Map.IsJunction(RoadId)) {
          auto predecessors = Map.GetPredecessors(signal_waypoint);
          if (predecessors.size() == 1) {
            auto predecessor = predecessors.front();
            if (!Map.IsJunction(predecessor.road_id)) {
              signal_waypoint = predecessor;
            }
          }
        }

        if(Map.GetLane(signal_waypoint).GetType() != cr::Lane::LaneType::Driving)
          continue;

        float BoxWidth = static_cast<float>(0.5f*Map.GetLaneWidth(signal_waypoint)*0.5);
        float BoxLength = 1.5f;
        float BoxHeight = 1.0f;

        BoxWidth = std::max(0.01f, BoxWidth);
        double LaneLength = Map.GetLane(signal_waypoint).GetLength();
        double LaneDistance = Map.GetLane(signal_waypoint).GetDistance();
        float AdditionalDistance = 1.5f;
        // Step back against the lane's direction of travel, which left-hand traffic reverses.
        if(Map.GetLane(signal_waypoint).IsPositiveDirection())
        {
          signal_waypoint.s = FMath::Clamp(signal_waypoint.s - (BoxLength + AdditionalDistance),
              LaneDistance + epsilon, LaneDistance + LaneLength - epsilon);
        }
        else
        {
          signal_waypoint.s = FMath::Clamp(signal_waypoint.s + (BoxLength + AdditionalDistance),
              LaneDistance + epsilon, LaneDistance + LaneLength - epsilon);
        }
        FTransform BoxTransform = Map.ComputeTransform(signal_waypoint);
        // The straight and turning lanes of a junction share their approach lane, which needs one box.
        const FVector BoxLocation = BoxTransform.GetLocation();
        if (GetEffectTriggerVolume().ContainsByPredicate([&BoxLocation](const UBoxComponent *Box)
            { return Box != nullptr && FVector::Dist(Box->GetComponentLocation(), BoxLocation) < 10.0; }))
        {
          continue;
        }
        GenerateTrafficLightBox(BoxTransform, FVector(100*BoxLength, 100*BoxWidth, 100*BoxHeight));
      }
    }
  }
  DisableBlueprintTriggers();
}

void UTrafficLightComponent::DisableBlueprintTriggers()
{
  // The blueprint's own trigger sits by the pole, inside the junction, and would
  // stop vehicles already crossing it; the OpenDRIVE boxes above replace it.
  const TArray<UBoxComponent*> OpenDriveBoxes = GetEffectTriggerVolume();
  AActor *Owner = GetOwner();
  if (Owner == nullptr || OpenDriveBoxes.Num() == 0)
  {
    return;
  }
  TArray<UBoxComponent*> Boxes;
  Owner->GetComponents<UBoxComponent>(Boxes);
  for (UBoxComponent *Box : Boxes)
  {
    if (!OpenDriveBoxes.Contains(Box))
    {
      Box->SetGenerateOverlapEvents(false);
      Box->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    }
  }
}

void UTrafficLightComponent::GenerateTrafficLightBox(const FTransform BoxTransform,
    const FVector BoxSize)
{
  UBoxComponent* BoxComponent = GenerateTriggerBox(BoxTransform, BoxSize);
  BoxComponent->OnComponentBeginOverlap.AddDynamic(this, &UTrafficLightComponent::OnBeginOverlapTriggerBox);
  BoxComponent->OnComponentEndOverlap.AddDynamic(this, &UTrafficLightComponent::OnEndOverlapTriggerBox);
  AddEffectTriggerVolume(BoxComponent);
}

void UTrafficLightComponent::SetLightState(ETrafficLightState NewState)
{
  LightState = NewState;
  LightChangeDispatcher.Broadcast();
  if (GetOwner() == nullptr)
  {
    return;
  }
  if (GetOwner()->Implements<UTrafficLightInterface>())
  {
    ITrafficLightInterface::Execute_LightChanged(GetOwner(), LightState);
  }
  ATrafficLightBase* OldTrafficLight = Cast<ATrafficLightBase>(GetOwner());
  if (OldTrafficLight)
  {
    OldTrafficLight->LightChangedCompatibility(NewState);
  }

  for (auto Controller : Vehicles)
  {
    if (Controller != nullptr)
    {
      Controller->SetTrafficLightState(LightState);
    }
  }
}

void UTrafficLightComponent::OnComponentDestroyed(bool bDestroyingHierarchy)
{
  if (TrafficLightController != nullptr)
  {
    TrafficLightController->RemoveTrafficLight(this);
    TrafficLightController = nullptr;
  }
  Super::OnComponentDestroyed(bDestroyingHierarchy);
}

ETrafficLightState UTrafficLightComponent::GetLightState() const
{
  return LightState;
}

void UTrafficLightComponent::SetFrozenGroup(bool InFreeze)
{
  if (GetGroup())
  {
    GetGroup()->SetFrozenGroup(InFreeze);
  }
}

ATrafficLightGroup* UTrafficLightComponent::GetGroup()
{
  return
    TrafficLightController != nullptr ?
        TrafficLightController->GetGroup() :
        nullptr;
}

const ATrafficLightGroup* UTrafficLightComponent::GetGroup() const
{
  return
    TrafficLightController != nullptr ?
        TrafficLightController->GetGroup() :
        nullptr;
}

UTrafficLightController* UTrafficLightComponent::GetController()
{
  return TrafficLightController;
}

const UTrafficLightController* UTrafficLightComponent::GetController() const
{
  return TrafficLightController;
}

void UTrafficLightComponent::OnBeginOverlapTriggerBox(UPrimitiveComponent *OverlappedComp,
    AActor *OtherActor,
    UPrimitiveComponent *OtherComp,
    int32 OtherBodyIndex,
    bool bFromSweep,
    const FHitResult &SweepResult)
{
  ACarlaWheeledVehicle * Vehicle = Cast<ACarlaWheeledVehicle>(OtherActor);
  if (Vehicle)
  {
    AWheeledVehicleAIController* VehicleController =
        Cast<AWheeledVehicleAIController>(Vehicle->GetController());
    if (VehicleController)
    {
      VehicleController->SetTrafficLightState(LightState);
      Vehicles.Add(VehicleController);
      VehicleController->SetTrafficLight(Cast<ATrafficLightBase>(GetOwner()));
    }
  }
}

void UTrafficLightComponent::OnEndOverlapTriggerBox(UPrimitiveComponent *OverlappedComp,
    AActor *OtherActor,
    UPrimitiveComponent *OtherComp,
    int32 OtherBodyIndex)
{
  ACarlaWheeledVehicle * Vehicle = Cast<ACarlaWheeledVehicle>(OtherActor);
  if (Vehicle)
  {
    AWheeledVehicleAIController* VehicleController =
        Cast<AWheeledVehicleAIController>(Vehicle->GetController());
    if (VehicleController)
    {
      VehicleController->SetTrafficLightState(ETrafficLightState::Green);
      VehicleController->SetTrafficLight(nullptr);
      Vehicles.Remove(VehicleController);
    }
  }
}

void UTrafficLightComponent::SetController(UTrafficLightController* Controller)
{
  TrafficLightController = Controller;
}
