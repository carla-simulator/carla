// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "Carla/Sensor/GnssSensor.h"
#include "Carla.h"
#include "Carla/Actor/ActorBlueprintFunctionLibrary.h"
#include "Carla/Game/CarlaEpisode.h"
#include "Carla/Game/CarlaStatics.h"

#include <util/disable-ue4-macros.h>
#include "carla/geom/Vector3D.h"
#include "carla/ros2/ROS2.h"
#include <util/enable-ue4-macros.h>

AGnssSensor::AGnssSensor(const FObjectInitializer &ObjectInitializer)
  : Super(ObjectInitializer)
{
  PrimaryActorTick.bCanEverTick = true;
  RandomEngine = CreateDefaultSubobject<URandomEngine>(TEXT("RandomEngine"));
}

FActorDefinition AGnssSensor::GetSensorDefinition()
{
  return UActorBlueprintFunctionLibrary::MakeGnssDefinition();
}

void AGnssSensor::Set(const FActorDescription &ActorDescription)
{
  Super::Set(ActorDescription);
  UActorBlueprintFunctionLibrary::SetGnss(ActorDescription, this);
}

void AGnssSensor::PostPhysTick(UWorld *World, ELevelTick TickType, float DeltaSeconds)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(AGnssSensor::PostPhysTick);

  carla::sensor::data::GnssData Data;
  const UCarlaEpisode *Episode = UCarlaStatics::GetCurrentEpisode(GetWorld());
  if (SatelliteModel.IsEnabled() && Episode != nullptr)
  {
    Data = SatelliteModel.Measure(*this, *Episode, *RandomEngine);
    LatitudeValue = Data.geo_location.latitude;
    LongitudeValue = Data.geo_location.longitude;
    AltitudeValue = Data.geo_location.altitude;
  }
  else
  {
    carla::geom::Location Location = GetActorLocation();
    carla::geom::GeoLocation CurrentLocation = CurrentGeoProjection.TransformToGeoLocation(Location);

    // Compute the noise for the sensor
    const float LatError = RandomEngine->GetNormalDistribution(0.0f, LatitudeDeviation);
    const float LonError = RandomEngine->GetNormalDistribution(0.0f, LongitudeDeviation);
    const float AltError = RandomEngine->GetNormalDistribution(0.0f, AltitudeDeviation);

    // Apply the noise to the sensor
    LatitudeValue = CurrentLocation.latitude + LatitudeBias + LatError;
    LongitudeValue = CurrentLocation.longitude + LongitudeBias + LonError;
    AltitudeValue = CurrentLocation.altitude + AltitudeBias + AltError;

    Data.geo_location = carla::geom::GeoLocation{LatitudeValue, LongitudeValue, AltitudeValue};
    Data.position_covariance = FGnssSatelliteModel::NoiseCovariance(
        CurrentLocation.latitude, LatitudeDeviation, LongitudeDeviation, AltitudeDeviation);
  }

  auto DataStream = GetDataStream(*this);

  // ROS2
  #if defined(WITH_ROS2)
  auto ROS2 = carla::ros2::ROS2::GetInstance();
  if (ROS2->IsEnabled())
  {
    TRACE_CPUPROFILER_EVENT_SCOPE_STR("ROS2 Send");
    auto StreamId = carla::streaming::detail::token_type(GetToken()).get_stream_id();
    const carla::ros2::GnssFixInfo Fix = FGnssSatelliteModel::MakeRos2FixInfo(Data, SatelliteModel.IsEnabled());
    AActor* ParentActor = GetAttachParentActor();
    if (ParentActor)
    {
      FTransform LocalTransformRelativeToParent = GetActorTransform().GetRelativeTransform(ParentActor->GetActorTransform());
      ROS2->ProcessDataFromGNSS(DataStream.GetSensorType(), StreamId, LocalTransformRelativeToParent, Data.geo_location, Fix, this);
    }
    else
    {
      ROS2->ProcessDataFromGNSS(DataStream.GetSensorType(), StreamId, DataStream.GetSensorTransform(), Data.geo_location, Fix, this);
    }
  }
  #endif
  {
    TRACE_CPUPROFILER_EVENT_SCOPE_STR("AGnssSensor Stream Send");
    DataStream.SerializeAndSend(*this, Data);
  }
}

void AGnssSensor::SetSatelliteModelSettings(const FGnssSatelliteModelSettings &Settings)
{
  SatelliteModel.Configure(Settings);
}

void AGnssSensor::SetLatitudeDeviation(float Value)
{
  LatitudeDeviation = Value;
}

void AGnssSensor::SetLongitudeDeviation(float Value)
{
  LongitudeDeviation = Value;
}

void AGnssSensor::SetAltitudeDeviation(float Value)
{
  AltitudeDeviation = Value;
}

void AGnssSensor::SetLatitudeBias(float Value)
{
  LatitudeBias = Value;
}

void AGnssSensor::SetLongitudeBias(float Value)
{
  LongitudeBias = Value;
}

void AGnssSensor::SetAltitudeBias(float Value)
{
  AltitudeBias = Value;
}

float AGnssSensor::GetLatitudeDeviation() const
{
  return LatitudeDeviation;
}
float AGnssSensor::GetLongitudeDeviation() const
{
  return LongitudeDeviation;
}
float AGnssSensor::GetAltitudeDeviation() const
{
  return AltitudeDeviation;
}

float AGnssSensor::GetLatitudeBias() const
{
  return LatitudeBias;
}
float AGnssSensor::GetLongitudeBias() const
{
  return LongitudeBias;
}
float AGnssSensor::GetAltitudeBias() const
{
  return AltitudeBias;
}

double AGnssSensor::GetLatitudeValue() const
{
  return LatitudeValue;
}

double AGnssSensor::GetLongitudeValue() const
{
  return LongitudeValue;
}

double AGnssSensor::GetAltitudeValue() const
{
  return AltitudeValue;
}

void AGnssSensor::BeginPlay()
{
  Super::BeginPlay();

  const UCarlaEpisode* episode = UCarlaStatics::GetCurrentEpisode(GetWorld());
  CurrentGeoProjection = episode->GetGeoProjection();
}

void AGnssSensor::GetMirrorState(carla::multigpu::SensorState &State) const
{
  if (RandomEngine != nullptr)
  {
    State.random_engine = RandomEngine->GetState();
  }
}

void AGnssSensor::SetMirrorState(const carla::multigpu::SensorState &State)
{
  if (State.random_engine && (RandomEngine != nullptr))
  {
    RandomEngine->SetState(*State.random_engine);
  }
}
