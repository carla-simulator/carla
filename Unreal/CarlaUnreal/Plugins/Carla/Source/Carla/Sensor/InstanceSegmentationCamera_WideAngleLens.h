// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "Carla/Sensor/ShaderBasedSensor_WideAngleLens.h"

#include "Carla/Actor/ActorDefinition.h"

#include "InstanceSegmentationCamera_WideAngleLens.generated.h"

/// Sensor that produces "Instance segmentation" images.
UCLASS()
class CARLA_API AInstanceSegmentationCamera_WideAngleLens : public AShaderBasedSensor_WideAngleLens
{
  GENERATED_BODY()

public:

  static FActorDefinition GetSensorDefinition();

  AInstanceSegmentationCamera_WideAngleLens(const FObjectInitializer &ObjectInitializer);

protected:

  bool ReadsSceneColor() const override
  {
    return false;
  }

  void SetUpSceneCaptureComponents(TArrayView<USceneCaptureComponent2D_CARLA*> SceneCaptures) override;
  void PostPhysTick(UWorld *World, ELevelTick TickType, float DeltaSeconds) override;
};
