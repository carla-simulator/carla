// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "Carla/Game/CarlaEpisode.h"
#include "Carla/Sensor/DataStream.h"
#include "Carla/Util/RandomEngine.h"
#include "Carla/Game/CarlaEngine.h"

#include <util/disable-ue4-macros.h>
#include <carla/Logging.h>
#include <carla/Buffer.h>
#include <carla/BufferView.h>
#include <carla/sensor/SensorRegistry.h>
#include <carla/multigpu/sensorOwnership.h>
#include <carla/multigpu/sensorSync.h>
#include <carla/streaming/detail/ImageCodec.h>
#include <util/enable-ue4-macros.h>

#include <util/ue-header-guard-begin.h>
#include "GameFramework/Actor.h"
#include <util/ue-header-guard-end.h>

#include <atomic>

#include "Sensor.generated.h"

struct FActorDescription;

/// Sensor frame metadata snapshotted at capture time, carried by value
/// through async delivery instead of re-read live.
struct FSensorCaptureContext
{
  uint64_t FrameIndex = 0;
  double Timestamp = 0.0;
  FTransform Transform;          // world transform at capture time
  FTransform RelativeTransform;  // relative to attach parent (for ROS2)
};



/*  @CARLA_UE5
    
    The FPixelReader class has been deprecated, as its functionality
    is now split between ImageUtil::ReadImageDataAsync (see Sensor/ImageUtil.h)
    and ASensor::SendDataToClient.
    Here's a brief example of how to use both:
    
    if (!AreClientsListening()) // Ideally, check whether there are any clients.
        return;

    auto CaptureContext = MakeCaptureContext(*this);
    ImageUtil::ReadImageDataAsync(
        *GetCaptureRenderTarget(),
        [this, CaptureContext](
            const void* MappedPtr,
            size_t RowPitch,
            size_t BufferHeight,
            EPixelFormat Format,
            FIntPoint Extent)
        {
            TArray<FColor> ImageData;
            // Parse the raw data into ImageData...
            SendDataToClient(
                *this,
                ImageData,
                CaptureContext);
            return true;
        });

    Alternatively, if you just want to retrieve the pixels as
    FColor/FLinearColor, you can just use ReadImageDataAsyncFColor
    or ReadImageDataAsyncFLinearColor.

*/



/// Base class for sensors.
UCLASS(Abstract, hidecategories = (Collision, Attachment, Actor))
class CARLA_API ASensor : public AActor
{
  GENERATED_BODY()

public:

  ASensor(const FObjectInitializer &ObjectInitializer);

  void SetEpisode(const UCarlaEpisode &InEpisode)
  {
    Episode = &InEpisode;
  }

  virtual void Set(const FActorDescription &Description);

  std::optional<FActorAttribute> GetAttribute(const FString Name);

  virtual void BeginPlay();

  /// Replace the FDataStream associated with this sensor.
  ///
  /// @warning Do not change the stream after BeginPlay. It is not thread-safe.
  void SetDataStream(FDataStream InStream)
  {
    Stream = std::move(InStream);
  }

  FDataStream MoveDataStream()
  {
    return std::move(Stream);
  }

  /// Return the token that allows subscribing to this sensor's stream.
  auto GetToken() const
  {
    return Stream.GetToken();
  }

  bool IsStreamReady()
  {
    return Stream.IsStreamReady();
  }

  /// Own-stream clients are always served; ROS 2 alone does not count while another process owns the sensor.
  bool AreClientsListening()
  {
    return carla::multigpu::ShouldProduceSensorData(
        bOwnsSensorStream, Stream.AreSessionsListening(), Stream.AreClientsListening());
  }

  /// True when no client stream, ROS 2 publisher (a stream enabled for ROS
  /// counts as listened) or in-process reader can consume this tick's output,
  /// so a ray-cast sensor may skip its traces.
  bool CanSkipRayCastSimulation();

  /// Seeds the random engine from the sensor seed and the current frame, so
  /// the random numbers of a frame do not depend on which ticks were skipped.
  void SeedRandomEngineForFrame();

  void Tick(const float DeltaTime) final;

  virtual void PrePhysTick(float DeltaSeconds) {}
  virtual void PostPhysTick(UWorld *World, ELevelTick TickType, float DeltaSeconds) {}
  // Small interface to notify sensors when clients are listening
  virtual void OnFirstClientConnected() {};
  // Small interface to notify sensors when no clients are listening
  virtual void OnLastClientDisconnected() {};


  void PostPhysTickInternal(UWorld *World, ELevelTick TickType, float DeltaSeconds);

  bool IsReadyToTick() const
  {
    return ReadyToTick;
  }

  void ClearReadyToTick()
  {
    ReadyToTick = false;
  }

  float GetReadyToTickDeltaSeconds() const
  {
    return ReadyToTickDeltaSeconds;
  }

  /// Multi-GPU secondary: tick in this engine frame, with the primary's
  /// delta. A mirror ticks on the primary's frames only, never on its own
  /// tick interval, so its sensor_tick phase is the primary's.
  void SetPrimaryTick(float DeltaSeconds)
  {
    PrimaryTickFrame = GFrameCounter;
    PrimaryTickDeltaSeconds = DeltaSeconds;
  }

  /// Multi-GPU: the runtime state this sensor starts its next tick from
  /// (noise generator, sweep angle, history). Override only for sensors whose
  /// PostPhysTick runs whether or not anyone listens: the primary's sensor
  /// owns the state of a sensor computed by a secondary.
  virtual void GetMirrorState(carla::multigpu::SensorState &State) const {}

  virtual void SetMirrorState(const carla::multigpu::SensorState &State) {}

  UFUNCTION(BlueprintCallable)
  URandomEngine *GetRandomEngine()
  {
    return RandomEngine;
  }

  UFUNCTION(BlueprintCallable)
  int32 GetSeed() const
  {
    return Seed;
  }

  UFUNCTION(BlueprintCallable)
  void SetSeed(int32 InSeed);

  const UCarlaEpisode &GetEpisode() const
  {
    check(Episode != nullptr);
    return *Episode;
  }

  void SetSavingDataToDisk(bool bSavingData) { bSavingDataToDisk = bSavingData; }

  /// Something in this process reads the sensor's output every tick, so a
  /// ray-cast sensor must not skip its traces.
  void SetHasInProcessConsumer(bool bHasConsumer) { bHasInProcessConsumer = bHasConsumer; }

  /// Call on the game thread right after CaptureScene().
  static FSensorCaptureContext MakeCaptureContext(const ASensor &Sensor)
  {
    FSensorCaptureContext Context;
    Context.FrameIndex = FCarlaEngine::GetFrameCounter();
    Context.Timestamp = Sensor.GetEpisode().GetElapsedGameTime();
    Context.Transform = Sensor.GetActorTransform();
    const AActor *ParentActor = Sensor.GetAttachParentActor();
    Context.RelativeTransform = ParentActor ?
        Context.Transform.GetRelativeTransform(ParentActor->GetActorTransform()) :
        Context.Transform;
    return Context;
  }

protected:

  void PostActorCreated() override;

  void EndPlay(EEndPlayReason::Type EndPlayReason) override;

  /// Return the FDataStream associated with this sensor.
  ///
  /// You need to provide a reference to self, this is necessary for template
  /// deduction.
  template <typename SensorType>
  FAsyncDataStream GetDataStream(SensorType&& Self)
  {
    return Stream.MakeAsyncDataStream<std::remove_cvref_t<SensorType>>(
      std::forward<SensorType>(Self),
      GetEpisode().GetElapsedGameTime());
  }


  // Send sensor data to the client.
  template <
    typename SensorType,
    typename ElementType>
  static void SendDataToClient(
    SensorType&& Sensor,                             // The data's owning sensor.
    TArrayView<ElementType> SensorData,              // Data to send to the client.
    const FSensorCaptureContext &CaptureContext      // Metadata snapshotted at capture time.
    )
  {
    using carla::sensor::SensorRegistry;
    using SensorT = std::remove_const_t<std::remove_reference_t<SensorType>>;
    constexpr size_t HeaderOffset = SensorRegistry::get<SensorT*>::type::header_offset;

    if (!Sensor.AreClientsListening())
        return;

    auto Stream = Sensor.GetDataStream(Sensor);
    Stream.SetFrameNumber(CaptureContext.FrameIndex);
    Stream.SetTimestamp(CaptureContext.Timestamp);
    Stream.SetTransform(CaptureContext.Transform);

    auto Buffer = Stream.PopBufferFromPool();
    Buffer.copy_from(
      HeaderOffset,
      boost::asio::buffer(
        SensorData.GetData(),
        SensorData.Num() * sizeof(ElementType)));

    if (!Buffer.data())
      return;

    auto Serialized = SensorRegistry::Serialize(Sensor, std::move(Buffer));
    auto SerializedBuffer = carla::Buffer(std::move(Serialized));
    auto BufferView = carla::BufferView::CreateFrom(std::move(SerializedBuffer));

#if defined(WITH_ROS2)
    auto ROS2 = carla::ros2::ROS2::GetInstance();
    if (ROS2->IsEnabled())
    {
      TRACE_CPUPROFILER_EVENT_SCOPE_STR("ROS2 SendDataToClient");
      auto StreamId = carla::streaming::detail::token_type(Sensor.GetToken()).get_stream_id();
      auto SensorTypeId = Stream.GetSensorType();
      const FTransform &Transform = CaptureContext.RelativeTransform;

      int W = -1, H = -1;
      float Fov = -1.0f;
      auto WidthOpt = Sensor.GetAttribute("image_size_x");
      if (WidthOpt.has_value())
        W = FCString::Atoi(*WidthOpt->Value);
      auto HeightOpt = Sensor.GetAttribute("image_size_y");
      if (HeightOpt.has_value())
        H = FCString::Atoi(*HeightOpt->Value);
      auto FovOpt = Sensor.GetAttribute("fov");
      if (FovOpt.has_value())
        Fov = FCString::Atof(*FovOpt->Value);

      ROS2->ProcessDataFromCamera(
        SensorTypeId,
        StreamId,
        CaptureContext.Timestamp,
        Transform,
        W, H,
        Fov,
        BufferView,
        &Sensor);
    }
#endif

    if (!Sensor.AreClientsListening())
      return;

    using Serializer = typename SensorRegistry::get<SensorT*>::type;
    if constexpr (
        std::is_same_v<Serializer, carla::sensor::s11n::ImageSerializer> &&
        sizeof(ElementType) == 4u)
    {
      if (Sensor.StreamCompression != carla::streaming::detail::ImageCompressionType::None)
      {
        // Sessions whose client takes it send the BGRA8 pixels compressed.
        carla::streaming::detail::ImageCompression Compression;
        Compression.type = Sensor.StreamCompression;
        Compression.pixels_offset = static_cast<uint32_t>(
            carla::sensor::s11n::SensorHeaderSerializer::header_offset + HeaderOffset);
        Compression.width = Sensor.GetImageWidth();
        Compression.height = Sensor.GetImageHeight();
        Compression.quality = Sensor.StreamCompressionQuality;
        Stream.SendImage(BufferView, Compression);
        return;
      }
    }
    Stream.Send(Sensor, BufferView);
  }

  /// Seed of the pseudo-random engine.
  UPROPERTY(Category = "Random Engine", EditAnywhere)
  int32 Seed = 123456789;

  /// Random Engine used to provide noise for sensor output.
  UPROPERTY()
  URandomEngine *RandomEngine = nullptr;

  UPROPERTY()
  bool bIsActive = false;

  // Property used when testing with SensorSpawnerActor in editor.
  bool bSavingDataToDisk = false;

  bool bHasInProcessConsumer = false;

  /// How the images go to clients that take compression (stream_compression).
  carla::streaming::detail::ImageCompressionType StreamCompression =
      carla::streaming::detail::ImageCompressionType::None;

  /// JPEG quality of stream_compression=jpeg, 40 to 100.
  uint8 StreamCompressionQuality = 90u;

private:

  FDataStream Stream;

  FDelegateHandle OnPostTickDelegate;

  FActorDescription SensorDescription;

  const UCarlaEpisode *Episode = nullptr;

  /// Allows the sensor to tick using the configured UE5 tick interval.
  bool ReadyToTick = false;

  /// Elapsed time computed by UE5's tick scheduler for the most recent Tick().
  float ReadyToTickDeltaSeconds = 0.0f;

  /// Multi-GPU secondary: ticks are driven by the primary's frames.
  bool bPrimaryDrivenTick = false;

  uint64 PrimaryTickFrame = MAX_uint64;

  float PrimaryTickDeltaSeconds = 0.0f;

  bool bClientsListening = false;

  /// Written by the game thread each tick, read by capture and readback threads.
  std::atomic<bool> bOwnsSensorStream{true};

  void UpdateSensorStreamOwnership();

};
