// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.



#pragma once

#include "Carla/Sensor/Sensor.h"
#include "Carla/Actor/ActorDefinition.h"
#include "Carla/Sensor/LidarDescription.h"
#include "Carla/Sensor/CarlaEmbreeScene.h"
#include "Carla/Actor/ActorBlueprintFunctionLibrary.h"

#include <util/disable-ue4-macros.h>
#include <carla/sensor/data/SemanticLidarData.h>
#include <util/enable-ue4-macros.h>

#include <numeric>
#include <type_traits>
#include <vector>

#include "RayCastSemanticLidar.generated.h"

/// A ray-cast based Lidar sensor.
UCLASS()
class CARLA_API ARayCastSemanticLidar : public ASensor
{
  GENERATED_BODY()

protected:

  using FSemanticLidarData = carla::sensor::data::SemanticLidarData;
  using FSemanticDetection = carla::sensor::data::SemanticLidarDetection;

public:
  static FActorDefinition GetSensorDefinition();

  ARayCastSemanticLidar(const FObjectInitializer &ObjectInitializer);

  virtual void Set(const FActorDescription &Description) override;
  virtual void Set(const FLidarDescription &LidarDescription);

  virtual void SimulateLidar(const float DeltaTime, bool bLockPhysics = true);

  virtual void SendData(const float DeltaTime);

  void GetMirrorState(carla::multigpu::SensorState &State) const override;

  void SetMirrorState(const carla::multigpu::SensorState &State) override;

  /// Advances the scan state of a tick whose simulation is skipped.
  virtual void SkipSimulation(const float DeltaTime);

  /// Whether this sensor traces with Embree (attribute ray_backend).
  bool UsesEmbree() const { return Description.RayBackend == TEXT("embree"); }

  /// Embree scene to trace this tick, or nullptr for Chaos; set by UCarlaLidarSubsystem.
  void SetEmbreeScene(const class FCarlaEmbreeScene *Scene) { EmbreeScene = Scene; }

protected:
  virtual void BeginPlay() override;
  virtual void EndPlay(EEndPlayReason::Type EndPlayReason) override;

  /// Creates a Laser for each channel.
  void CreateLasers();

  uint32 GetPointsToScanWithOneLaser(const float DeltaTime) const;

  void AdvanceHorizontalAngle(const float DeltaTime);

  /// Shoot a laser ray-trace, return whether the laser hit something.
  bool ShootLaser(const float VerticalAngle, float HorizontalAngle, FHitResult &HitResult, FCollisionQueryParams& TraceParams,
                  const FVector &LidarBodyLocation, const FRotator &LidarBodyRotation, float Range) const;

  /// Per-channel scan pattern values, or the uniform pattern's where a list is empty.
  float GetChannelAzimuthOffset(uint32 Channel) const
  {
    return Description.ChannelAzimuthOffsets.IsValidIndex(Channel) ? Description.ChannelAzimuthOffsets[Channel] : 0.0f;
  }
  uint32 GetChannelAzimuthDivisor(uint32 Channel) const
  {
    return Description.ChannelAzimuthDivisors.IsValidIndex(Channel) ? uint32(FMath::Max(1, Description.ChannelAzimuthDivisors[Channel])) : 1u;
  }
  float GetChannelRange(uint32 Channel) const
  {
    return Description.ChannelRanges.IsValidIndex(Channel) ? Description.ChannelRanges[Channel] : Description.Range;
  }

  /// Drops the rays of channels that fire only at every N-th scan azimuth.
  void ApplyChannelFiringPattern(uint32 Channels, uint32 MaxPointsPerChannel);

  /// End point of one laser: ShootLaser's direction, at Range (cm).
  FVector ComputeLaserEnd(const float VerticalAngle, const float HorizontalAngle,
                          const FVector &LidarBodyLocation, const FRotator &LidarBodyRotation, float Range) const;

  /// Traces one channel's rays (azimuth HorizontalAngleOf(i)), skipping dropped ones; Embree uses packets.
  template <typename AngleFn>
  void TraceChannel(uint32 Channel, uint32 NumPoints, AngleFn &&HorizontalAngleOf,
                    const FTransform &InverseSensorTransform, const FVector &LidarBodyLocation,
                    const FRotator &LidarBodyRotation)
  {
    const float VertAngle = LaserAngles[Channel];
    const float ChannelRange = GetChannelRange(Channel);
    const std::vector<bool> &ChannelPreprocessCondition = RayPreprocessCondition[Channel];
    if (EmbreeScene != nullptr)
    {
      constexpr uint32 Packet = FCarlaEmbreeScene::PacketSize;
      FVector Ends[Packet];
      bool Valid[Packet];
      FHitResult Hits[Packet];
      for (uint32 Base = 0u; Base < NumPoints; Base += Packet)
      {
        const uint32 Count = FMath::Min(Packet, NumPoints - Base);
        bool bAny = false;
        for (uint32 I = 0u; I < Count; ++I)
        {
          Valid[I] = ChannelPreprocessCondition[Base + I];
          if (Valid[I])
          {
            Ends[I] = ComputeLaserEnd(VertAngle, HorizontalAngleOf(Base + I), LidarBodyLocation, LidarBodyRotation, ChannelRange);
            bAny = true;
          }
        }
        if (!bAny)
        {
          continue;
        }
        const uint32 HitMask = EmbreeScene->RaycastPacket(LidarBodyLocation, Ends, Valid, Count, Hits);
        for (uint32 I = 0u; I < Count; ++I)
        {
          if (HitMask & (1u << I))
          {
            WriteDetectionAsync(Channel, Hits[I], InverseSensorTransform, LidarBodyLocation);
          }
        }
      }
      return;
    }

    FCollisionQueryParams TraceParams = FCollisionQueryParams(FName(TEXT("Laser_Trace")), true, this);
    TraceParams.bTraceComplex = true;
    TraceParams.bReturnPhysicalMaterial = false;
    for (uint32 Point = 0u; Point < NumPoints; ++Point)
    {
      // Rays dropped by a subclass's PreprocessRays or by the channel's firing pattern.
      if (!ChannelPreprocessCondition[Point])
      {
        continue;
      }
      FHitResult HitResult;
      if (ShootLaser(VertAngle, HorizontalAngleOf(Point), HitResult, TraceParams, LidarBodyLocation, LidarBodyRotation, ChannelRange))
      {
        WriteDetectionAsync(Channel, HitResult, InverseSensorTransform, LidarBodyLocation);
      }
    }
  }

  /// Method that allow to preprocess if the rays will be traced.
  virtual void PreprocessRays(uint32_t Channels, uint32_t MaxPointsPerChannel);

  /// Compute all raw detection information
  void ComputeRawDetection(const FHitResult &HitInfo, const FTransform &InverseSensorTransform, const FVector &SensorLocation, FSemanticDetection &Detection) const;

  /// Computes the detection of a hit inside the raycast ParallelFor.
  virtual void WriteDetectionAsync(uint32_t Channel, const FHitResult &HitInfo, const FTransform &InverseSensorTransform, const FVector &SensorLocation);

  /// Clear the per-channel detection buffers
  virtual void ResetDetections(uint32_t Channels, uint32_t MaxPointsPerChannel);

  /// Copies the per-channel detections into the LidarData structure.
  virtual void ComputeAndSaveDetections(const FTransform &SensorTransform);

  /// Clears every channel buffer and reserves room for a full scan.
  template <typename DetectionT>
  static void ResetChannelDetections(std::vector<std::vector<DetectionT>> &Detections, uint32_t Channels, uint32_t MaxPointsPerChannel)
  {
    Detections.resize(Channels);
    for (auto &ChannelDetections : Detections)
    {
      ChannelDetections.clear();
      ChannelDetections.reserve(MaxPointsPerChannel);
    }
  }

  /// Post-processes the detections channel by channel, drops the rejected ones and writes the rest to LidarData.
  /// Runs sequentially in channel and point order, so the random sequence for noise and drop-off is unchanged.
  template <typename DetectionT, typename LidarDataT, typename PostprocessT>
  static void CompactAndWriteDetections(
      std::vector<std::vector<DetectionT>> &Detections,
      std::vector<uint32_t> &OutPointsPerChannel,
      uint32_t Channels,
      LidarDataT &LidarData,
      PostprocessT &&Postprocess)
  {
    for (uint32_t Channel = 0u; Channel < Channels; ++Channel)
    {
      auto &ChannelDetections = Detections[Channel];
      size_t Kept = 0;
      for (DetectionT &Detection : ChannelDetections)
      {
        if (Postprocess(Detection))
        {
          ChannelDetections[Kept++] = Detection;
        }
      }
      ChannelDetections.resize(Kept);
      OutPointsPerChannel[Channel] = static_cast<uint32_t>(Kept);
    }

    LidarData.ResetMemory(OutPointsPerChannel);
    for (uint32_t Channel = 0u; Channel < Channels; ++Channel)
    {
      LidarData.WritePoints(Detections[Channel]);
    }
    LidarData.WriteChannelCount(OutPointsPerChannel);
  }

  /// Copies the kept detections into a flat x, y, z, intensity array (editor debug point cloud).
  template <typename DetectionT>
  static void CopyDetectionsToPointCloud(
      const std::vector<std::vector<DetectionT>> &Detections,
      const std::vector<uint32_t> &InPointsPerChannel,
      TArray<float> &PointCloud)
  {
    static_assert(sizeof(DetectionT) == sizeof(float) * 4, "Detection must be 4 packed floats");
    static_assert(std::is_trivially_copyable_v<DetectionT>, "Detection must be trivially copyable");

    const uint32_t TotalPoints = std::accumulate(InPointsPerChannel.begin(), InPointsPerChannel.end(), 0u);
    PointCloud.SetNumUninitialized(static_cast<int32>(TotalPoints * 4));

    float *Dest = PointCloud.GetData();
    for (const auto &ChannelDetections : Detections)
    {
      if (ChannelDetections.empty())
      {
        continue;
      }
      FMemory::Memcpy(Dest, ChannelDetections.data(), ChannelDetections.size() * sizeof(DetectionT));
      Dest += ChannelDetections.size() * 4;
    }
  }

  UPROPERTY(EditAnywhere)
  FLidarDescription Description;

  TArray<float> LaserAngles;

  std::vector<std::vector<bool>> RayPreprocessCondition;
  std::vector<uint32_t> PointsPerChannel;

  /// Sweep of the last SimulateLidar: horizontal angle of the first ray and
  /// angle swept [deg], rays cast per channel.
  float LastSweepStartAngle = 0.0f;
  float LastSweepAngle = 0.0f;
  uint32 LastRaysPerChannel = 0u;

private:

  const class FCarlaEmbreeScene *EmbreeScene = nullptr;

  FSemanticLidarData SemanticLidarData;

  std::vector<std::vector<FSemanticDetection>> SemanticDetections;

};
