// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "Carla/Sensor/WorldObserver.h"
#include "Carla.h"
#include "Carla/Game/CarlaEpisode.h"
#include "Carla/Game/CarlaEngine.h"

void FWorldObserver::BroadcastTick(
    const UCarlaEpisode &Episode,
    float DeltaSecond,
    bool MapChange,
    bool PendingLightUpdates)
{
  TRACE_CPUPROFILER_EVENT_SCOPE_STR(__FUNCTION__);

  if (!Stream.IsStreamReady())
    return;

  auto AsyncStream = Stream.MakeAsyncDataStream(*this, Episode.GetElapsedGameTime());

  auto Full = carla::BufferView::CreateFrom(WholeBuilder.Build(
      AsyncStream.PopBufferFromPool(),
      Episode,
      DeltaSecond,
      MapChange,
      PendingLightUpdates));

  carla::SharedBufferView Delta = DeltaBuilder.Build(
      Full,
      FCarlaEngine::GetFrameCounter(),
      Stream.AreClientsListening() && (Episode.GetSettings().SnapshotBuilder == ESnapshotBuilderType::Delta),
      [&AsyncStream] { return AsyncStream.PopBufferFromPool(); });
  AsyncStream.SendDelta(std::move(Full), std::move(Delta));
}
