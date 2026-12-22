// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include <Carla/Sensor/Sensor.h>
#include <Carla.h>
#include <Carla/Sensor/SensorManager.h>
#include <Carla/Actor/ActorDescription.h>
#include <Carla/Actor/ActorBlueprintFunctionLibrary.h>
#include <Carla/Game/CarlaStatics.h>
#include <Carla/Sensor/ImageUtil.h>
#include <Carla/Sensor/ShaderBasedSensor.h>

#if defined(WITH_ROS2)
#include <util/disable-ue4-macros.h>
#include "carla/ros2/ROS2.h"
#include <util/enable-ue4-macros.h>
#endif

#include <util/ue-header-guard-begin.h>
#include <Engine/CollisionProfile.h>
#include <util/ue-header-guard-end.h>

ASensor::ASensor(const FObjectInitializer &ObjectInitializer)
  : Super(ObjectInitializer)
{
  auto *Mesh = CreateDefaultSubobject<UStaticMeshComponent>(TEXT("CamMesh"));
  Mesh->SetCollisionProfileName(UCollisionProfile::NoCollision_ProfileName);
  Mesh->bHiddenInGame = true;
  Mesh->CastShadow = false;
  RootComponent = Mesh;
}

void ASensor::BeginPlay()
{
  UCarlaEpisode* CurrentEpisode = UCarlaStatics::GetCurrentEpisode(GetWorld());
  if (CurrentEpisode && !CurrentEpisode->bIsPrimaryServer)
  {
    // A mirror ticks every engine frame, and acts only on the frames the
    // primary's sensor ticked (SetPrimaryTick); before the tick registers.
    bPrimaryDrivenTick = true;
    SetActorTickInterval(0.0f);
  }
  Super::BeginPlay();
  FSensorManager& SensorManager = CurrentEpisode->GetSensorManager();
  SensorManager.RegisterSensor(this);
}

void ASensor::Set(const FActorDescription &Description)
{
  // make a copy
  SensorDescription = Description;

  const FString Compression = UActorBlueprintFunctionLibrary::RetrieveActorAttributeToString(
      "stream_compression", Description.Variations, TEXT("none"));
  StreamCompression =
      Compression == TEXT("lossless") ? carla::streaming::detail::ImageCompressionType::Lossless :
      Compression == TEXT("jpeg") ? carla::streaming::detail::ImageCompressionType::Jpeg :
      carla::streaming::detail::ImageCompressionType::None;
  StreamCompressionQuality = static_cast<uint8>(FMath::Clamp(
      UActorBlueprintFunctionLibrary::RetrieveActorAttributeToInt(
          "stream_compression_quality", Description.Variations, 90),
      40, 100));

  // set the tick interval of the sensor
  if (Description.Variations.Contains("sensor_tick"))
  {
    SetActorTickInterval(
        UActorBlueprintFunctionLibrary::ActorAttributeToFloat(Description.Variations["sensor_tick"],
        0.0f));
  }
}

std::optional<FActorAttribute> ASensor::GetAttribute(const FString Name)
{
  if (SensorDescription.Variations.Contains(Name))
  {
    return SensorDescription.Variations[Name];
  }
  else
    return {};
}

void ASensor::Tick(const float DeltaTime)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(ASensor::Tick);
  float SensorDeltaTime = DeltaTime;
  if (bPrimaryDrivenTick)
  {
    if (PrimaryTickFrame != GFrameCounter)
    {
      return;
    }
    SensorDeltaTime = PrimaryTickDeltaSeconds;
  }
  Super::Tick(SensorDeltaTime);
  UpdateSensorStreamOwnership();
  if (bClientsListening)
  {
    if(!AreClientsListening())
    {
      OnLastClientDisconnected();
      bClientsListening = false;
    }
  }
  else
  {
    if(AreClientsListening())
    {
      OnFirstClientConnected();
      bClientsListening = true;
    }
  }
  
  ReadyToTick = true;
  ReadyToTickDeltaSeconds = SensorDeltaTime;
  PrePhysTick(SensorDeltaTime);
}

bool ASensor::CanSkipRayCastSimulation()
{
  return !(bSavingDataToDisk || bHasInProcessConsumer || AreClientsListening());
}

void ASensor::SeedRandomEngineForFrame()
{
  if (RandomEngine == nullptr)
  {
    return;
  }
  RandomEngine->Seed(static_cast<int32>(
      HashCombine(GetTypeHash(Seed), GetTypeHash(FCarlaEngine::GetFrameCounter()))));
}

void ASensor::UpdateSensorStreamOwnership()
{
  if (!Stream.IsStreamReady())
  {
    return;
  }
  UCarlaGameInstance *GameInstance = UCarlaStatics::GetGameInstance(this);
  const FCarlaEngine *CarlaEngine = (GameInstance != nullptr) ? GameInstance->GetCarlaEngine() : nullptr;
  if (CarlaEngine == nullptr)
  {
    return;
  }
  const auto StreamId = carla::streaming::detail::token_type(Stream.GetToken()).get_stream_id();
  const bool bOwns = CarlaEngine->OwnsSensorStream(StreamId, false);
  bOwnsSensorStream = bOwns;
#if defined(WITH_ROS2)
  // Every tick: a readback started before the ownership moved may have created a publisher.
  if (!bOwns)
  {
    auto ROS2 = carla::ros2::ROS2::GetInstance();
    if (ROS2->IsEnabled())
    {
      ROS2->ReleasePublication(this);
    }
  }
#endif
}

void ASensor::SetSeed(const int32 InSeed)
{
  check(RandomEngine != nullptr);
  Seed = InSeed;
  RandomEngine->Seed(InSeed);
}

void ASensor::PostActorCreated()
{
  Super::PostActorCreated();

#if WITH_EDITOR
  auto *StaticMeshComponent = Cast<UStaticMeshComponent>(RootComponent);
  if (StaticMeshComponent && !IsRunningCommandlet() && !StaticMeshComponent->GetStaticMesh())
  {
    UStaticMesh *CamMesh = LoadObject<UStaticMesh>(
        NULL,
        TEXT("/Engine/EditorMeshes/MatineeCam_SM.MatineeCam_SM"),
        NULL,
        LOAD_None,
        NULL);
    StaticMeshComponent->SetStaticMesh(CamMesh);
  }
#endif // WITH_EDITOR
}

void ASensor::EndPlay(EEndPlayReason::Type EndPlayReason)
{
  Super::EndPlay(EndPlayReason);

  // close all sessions associated to the sensor stream
  auto *GameInstance = UCarlaStatics::GetGameInstance(GetEpisode().GetWorld());
  auto &StreamingServer = GameInstance->GetServer().GetStreamingServer();
  auto StreamId = carla::streaming::detail::token_type(Stream.GetToken()).get_stream_id();
  StreamingServer.CloseStream(StreamId);

  UCarlaEpisode* CurrentEpisode = UCarlaStatics::GetCurrentEpisode(GetWorld());
  if(CurrentEpisode)
  {
    FSensorManager& SensorManager = CurrentEpisode->GetSensorManager();
    SensorManager.DeRegisterSensor(this);
  }
}

void ASensor::PostPhysTickInternal(UWorld *World, ELevelTick TickType, [[maybe_unused]] float DeltaSeconds)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(ASensor::PostPhysTickInternal);
  if(ReadyToTick)
  {
    // DeltaSeconds is only the current physics substep's delta; this sensor's
    // own tick interval may span several substeps, so the correct elapsed
    // time is ReadyToTickDeltaSeconds (captured in Tick(), see Sensor.h).
    PostPhysTick(World, TickType, ReadyToTickDeltaSeconds);
    ReadyToTick = false;
  }
}
