// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
// Copyright (c) 2019 Intel Corporation
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "ChronoMovementComponent.h"
#include "Carla/Vehicle/CarlaWheeledVehicle.h"
#include "Carla/Vehicle/MovementComponents/DefaultMovementComponent.h"
#include "Carla/Util/RayTracer.h"

#include <util/ue-header-guard-begin.h>
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Misc/Paths.h"
#include "PhysicalMaterials/PhysicalMaterial.h"
#include <util/ue-header-guard-end.h>

#include <util/disable-ue4-macros.h>
#include <carla/rpc/String.h>
#ifdef WITH_CHRONO
#include "chrono_thirdparty/rapidjson/document.h"
#endif
#include <util/enable-ue4-macros.h>

#ifdef WITH_CHRONO
// Declared here: including ChUtilsJSON.h triggers -Wdelete-non-abstract-non-virtual-dtor in libc++.
namespace chrono {
namespace vehicle {
CH_VEHICLE_API void ReadFileJSON(const std::string& filename, rapidjson::Document& d);
CH_VEHICLE_API std::shared_ptr<ChEngine> ReadEngineJSON(const std::string& filename);
CH_VEHICLE_API std::shared_ptr<ChTransmission> ReadTransmissionJSON(const std::string& filename);
CH_VEHICLE_API std::shared_ptr<ChTire> ReadTireJSON(const std::string& filename);
}  // namespace vehicle
}  // namespace chrono
#endif


#ifdef WITH_CHRONO
namespace
{
  // Reads the optional "CARLA Pose Offset" of a vehicle template: {"Location": [x, y, z], "Pitch": degrees}, each key optional.
  FString ReadPoseOffset(const rapidjson::Value& Offset, FVector& LocationOffset, float& PitchOffset)
  {
    if (!Offset.IsObject())
    {
      return TEXT("\"CARLA Pose Offset\" must be an object");
    }
    for (auto Member = Offset.MemberBegin(); Member != Offset.MemberEnd(); ++Member)
    {
      const std::string Name = Member->name.GetString();
      if (Name != "Location" && Name != "Pitch")
      {
        return FString::Printf(TEXT("\"CARLA Pose Offset\" has an unknown key \"%s\" (expected \"Location\" or \"Pitch\")"),
            *carla::rpc::ToFString(Name));
      }
    }
    if (Offset.HasMember("Location"))
    {
      const rapidjson::Value& Location = Offset["Location"];
      if (!Location.IsArray() || Location.Size() != 3 ||
          !Location[0].IsNumber() || !Location[1].IsNumber() || !Location[2].IsNumber())
      {
        return TEXT("\"CARLA Pose Offset\" \"Location\" must be three numbers [x, y, z] in metres");
      }
      LocationOffset = FVector(Location[0].GetDouble(), Location[1].GetDouble(), Location[2].GetDouble());
    }
    if (Offset.HasMember("Pitch"))
    {
      if (!Offset["Pitch"].IsNumber())
      {
        return TEXT("\"CARLA Pose Offset\" \"Pitch\" must be a number of degrees");
      }
      PitchOffset = Offset["Pitch"].GetDouble();
    }
    return FString();
  }
}
#endif

FString UChronoMovementComponent::CreateChronoMovementComponent(
    ACarlaWheeledVehicle* Vehicle,
    uint64_t MaxSubsteps,
    float MaxSubstepDeltaTime,
    FString VehicleJSON,
    FString PowertrainJSON,
    FString TireJSON,
    FString BaseJSONPath)
{
  #ifdef WITH_CHRONO
  auto Fail = [](const FString& Error)
  {
    UE_LOG(LogCarla, Error, TEXT("%s; Chrono physics not enabled."), *Error);
    return Error;
  };
  UChronoMovementComponent* ChronoMovementComponent = NewObject<UChronoMovementComponent>(Vehicle);
  if (!VehicleJSON.IsEmpty())
  {
    ChronoMovementComponent->VehicleJSON = VehicleJSON;
  }
  if (!PowertrainJSON.IsEmpty())
  {
    ChronoMovementComponent->PowertrainJSON = PowertrainJSON;
  }
  if (!TireJSON.IsEmpty())
  {
    ChronoMovementComponent->TireJSON = TireJSON;
  }
  if (!BaseJSONPath.IsEmpty())
  {
    ChronoMovementComponent->BaseJSONPath = BaseJSONPath;
  }
  else
  {
    // The templates of the source tree this server was built from, else those staged at the package root.
    ChronoMovementComponent->BaseJSONPath = FPaths::ConvertRelativePathToFull(
        FPaths::ProjectDir() / TEXT("../../Co-Simulation/Chrono/Vehicles/"));
    if (!FPaths::DirectoryExists(ChronoMovementComponent->BaseJSONPath))
    {
      ChronoMovementComponent->BaseJSONPath = FPaths::ConvertRelativePathToFull(
          FPaths::RootDir() / TEXT("Co-Simulation/Chrono/Vehicles/"));
    }
    if (!ChronoMovementComponent->BaseJSONPath.EndsWith(TEXT("/")))
    {
      ChronoMovementComponent->BaseJSONPath += TEXT("/");
    }
  }
  ChronoMovementComponent->MaxSubsteps = MaxSubsteps;
  ChronoMovementComponent->MaxSubstepDeltaTime = MaxSubstepDeltaTime;

  // Resolve the engine and transmission named by the powertrain template before swapping components.
  const std::string PowertrainPath =
      carla::rpc::FromFString(ChronoMovementComponent->BaseJSONPath) +
      carla::rpc::FromFString(ChronoMovementComponent->PowertrainJSON);
  rapidjson::Document Powertrain;
  chrono::vehicle::ReadFileJSON(PowertrainPath, Powertrain);
  if (!Powertrain.IsObject() ||
      !Powertrain.HasMember("Engine Input File") ||
      !Powertrain["Engine Input File"].IsString() ||
      !Powertrain.HasMember("Transmission Input File") ||
      !Powertrain["Transmission Input File"].IsString())
  {
    return Fail(FString::Printf(TEXT(
        "Chrono powertrain template %s must name an \"Engine Input File\" and a "
        "\"Transmission Input File\""),
        *carla::rpc::ToFString(PowertrainPath)));
  }
  ChronoMovementComponent->EngineJSON =
      carla::rpc::ToFString(Powertrain["Engine Input File"].GetString());
  ChronoMovementComponent->TransmissionJSON =
      carla::rpc::ToFString(Powertrain["Transmission Input File"].GetString());

  // Check every template up front: Chrono neither null-checks unreadable files nor checks their "Type".
  const std::pair<const FString*, const char*> Templates[] = {
      {&ChronoMovementComponent->VehicleJSON, "Vehicle"},
      {&ChronoMovementComponent->TireJSON, "Tire"},
      {&ChronoMovementComponent->EngineJSON, "Engine"},
      {&ChronoMovementComponent->TransmissionJSON, "Transmission"}};
  for (const auto& [Template, ExpectedType] : Templates)
  {
    const std::string TemplatePath =
        carla::rpc::FromFString(ChronoMovementComponent->BaseJSONPath) +
        carla::rpc::FromFString(*Template);
    rapidjson::Document Document;
    chrono::vehicle::ReadFileJSON(TemplatePath, Document);
    if (!Document.IsObject())
    {
      return Fail(FString::Printf(
          TEXT("Could not read Chrono template %s"),
          *carla::rpc::ToFString(TemplatePath)));
    }
    if (!Document.HasMember("Type") || !Document["Type"].IsString() ||
        std::string(Document["Type"].GetString()) != ExpectedType ||
        !Document.HasMember("Template") || !Document["Template"].IsString())
    {
      return Fail(FString::Printf(
          TEXT("Chrono template %s is not a \"%s\" template (its \"Type\" must be "
               "\"%s\" and it must name a \"Template\")"),
          *carla::rpc::ToFString(TemplatePath),
          *carla::rpc::ToFString(ExpectedType),
          *carla::rpc::ToFString(ExpectedType)));
    }
    if (Template == &ChronoMovementComponent->VehicleJSON && Document.HasMember("CARLA Pose Offset"))
    {
      const FString Error = ReadPoseOffset(Document["CARLA Pose Offset"],
          ChronoMovementComponent->ChronoLocationOffset, ChronoMovementComponent->ChronoPitchOffset);
      if (!Error.IsEmpty())
      {
        return Fail(FString::Printf(TEXT("Chrono template %s: %s"), *carla::rpc::ToFString(TemplatePath), *Error));
      }
    }
  }

  // Build the Chrono vehicle before swapping components, so a rejection keeps the current physics.
  ChronoMovementComponent->CarlaVehicle = Vehicle;
  try
  {
    ChronoMovementComponent->InitializeChronoVehicle();
  }
  catch (const std::exception& Exception)
  {
    return Fail(FString::Printf(
        TEXT("Chrono could not build the vehicle: %s"),
        *carla::rpc::ToFString(Exception.what())));
  }

  Vehicle->SetCarlaMovementComponent(ChronoMovementComponent);
  ChronoMovementComponent->RegisterComponent();
  return FString();
  #else
  const FString Error = TEXT(
      "Chrono is not enabled in this build; configure CARLA with -DENABLE_CHRONO=ON");
  UE_LOG(LogCarla, Warning, TEXT("Error: %s"), *Error);
  return Error;
  #endif
}

#ifdef WITH_CHRONO

using namespace chrono;
using namespace chrono::vehicle;

constexpr double CMTOM = 0.01;
ChVector3d UE4LocationToChrono(const FVector& Location)
{
  return CMTOM*ChVector3d(Location.X, -Location.Y, Location.Z);
}
constexpr double MTOCM = 100;
FVector ChronoToUE4Location(const ChVector3d& position)
{
  return MTOCM*FVector(position.x(), -position.y(), position.z());
}
ChVector3d UE4DirectionToChrono(const FVector& Location)
{
  return ChVector3d(Location.X, -Location.Y, Location.Z);
}
FVector ChronoToUE4Direction(const ChVector3d& position)
{
  return FVector(position.x(), -position.y(), position.z());
}
ChQuaterniond UE4QuatToChrono(const FQuat& Quat)
{
  return ChQuaterniond(Quat.W, -Quat.X, Quat.Y, -Quat.Z);
}
FQuat ChronoToUE4Quat(const ChQuaterniond& quat)
{
  return FQuat(-quat.e1(), quat.e2(), -quat.e3(), quat.e0());
}

UERayCastTerrain::UERayCastTerrain(
    ACarlaWheeledVehicle* UEVehicle,
    chrono::vehicle::ChVehicle* ChrVehicle)
    : CarlaVehicle(UEVehicle), ChronoVehicle(ChrVehicle) {}

namespace
{
  // Down from the wheel point + 0.5 m: what the terrain searches below a point (cm).
  constexpr double TerrainSearchDistance = 1000000.0;
  // Bridge a gap from up to a tire's width around the point (cm; the sedan's is 24.5, road-marking gaps on Town10HD_Opt at most 20), in rings this far apart.
  constexpr double NearbyGroundRadius = 25.0;
  constexpr double NearbyGroundRingStep = 5.0;
  constexpr int NearbyGroundDirections = 8;
  // Ground beside the point counts only this far below it (cm), so a gap is not bridged to a road under a bridge.
  constexpr double NearbyGroundMaxDrop = 150.0;

  bool TraceDown(UWorld *World, const AActor *Ignored, const FVector &Start, double Distance, FHitResult &Hit)
  {
    FCollisionQueryParams CollisionQueryParams;
    CollisionQueryParams.AddIgnoredActor(Ignored);
    CollisionQueryParams.bReturnPhysicalMaterial = true;
    return World->LineTraceSingleByChannel(
        Hit,
        Start,
        Start + FVector(0, 0, -Distance),
        ECC_GameTraceChannel2, // camera (any collision)
        CollisionQueryParams,
        FCollisionResponseParams());
  }
}

std::pair<bool, FHitResult>
    UERayCastTerrain::GetTerrainProperties(const FVector &Location) const
{
  FHitResult Hit;
  const bool bDidHit = TraceDown(CarlaVehicle->GetWorld(), CarlaVehicle, Location, TerrainSearchDistance, Hit);
  return std::make_pair(bDidHit, Hit);
}

std::pair<bool, FHitResult>
    UERayCastTerrain::FindNearbyGround(const FVector &Location) const
{
  // The nearest ring with ground wins, and within it the highest hit: the edge a tire spanning the gap rests on.
  UWorld *World = CarlaVehicle->GetWorld();
  for (double Radius = NearbyGroundRingStep; Radius <= NearbyGroundRadius; Radius += NearbyGroundRingStep)
  {
    bool bFound = false;
    FHitResult Best;
    for (int i = 0; i < NearbyGroundDirections; ++i)
    {
      const double Angle = 2.0 * PI * i / NearbyGroundDirections;
      const FVector Start = Location + FVector(Radius * FMath::Cos(Angle), Radius * FMath::Sin(Angle), 0.0);
      FHitResult Hit;
      // Location is 0.5 m above the wheel point.
      if (TraceDown(World, CarlaVehicle, Start, 50.0 + NearbyGroundMaxDrop, Hit) &&
          (!bFound || Hit.Location.Z > Best.Location.Z))
      {
        Best = Hit;
        bFound = true;
      }
    }
    if (bFound)
    {
      return std::make_pair(true, Best);
    }
  }
  return std::make_pair(false, FHitResult());
}

void UERayCastTerrain::GetProperties(
    const ChVector3d& loc,
    ChVector3d& point,
    double& height,
    ChVector3d& normal,
    float& friction) const
{
  // One trace from slightly above answers every query; Chrono 10 tires also read the contact point.
  const FVector Location = ChronoToUE4Location(loc + ChVector3d(0,0,0.5));
  auto point_pair = GetTerrainProperties(Location);
  if (!point_pair.first)
  {
    point_pair = FindNearbyGround(Location);
  }
  if (point_pair.first)
  {
    const FHitResult &Hit = point_pair.second;
    // The ground under loc itself, also when it was found beside it.
    height = UE4LocationToChrono(Hit.Location).z();
    point = ChVector3d(loc.x(), loc.y(), height);
    normal = UE4DirectionToChrono(Hit.Normal);
    // Use the surface's Chaos friction, which Chrono's tires scale their grip by.
    const UPhysicalMaterial* Material = Hit.PhysMaterial.Get();
    friction = Material ? Material->Friction : DefaultFriction;
    return;
  }
  friction = DefaultFriction;
  height = -1000000.0;
  point = ChVector3d(loc.x(), loc.y(), height);
  normal = UE4DirectionToChrono(FVector(0,0,1));
}

double UERayCastTerrain::GetHeight(const ChVector3d& loc) const
{
  ChVector3d Point, Normal;
  double Height;
  float Friction;
  GetProperties(loc, Point, Height, Normal, Friction);
  return Height;
}
ChVector3d UERayCastTerrain::GetPoint(const ChVector3d& loc) const
{
  ChVector3d Point, Normal;
  double Height;
  float Friction;
  GetProperties(loc, Point, Height, Normal, Friction);
  return Point;
}
ChVector3d UERayCastTerrain::GetNormal(const ChVector3d& loc) const
{
  ChVector3d Point, Normal;
  double Height;
  float Friction;
  GetProperties(loc, Point, Height, Normal, Friction);
  return Normal;
}
float UERayCastTerrain::GetCoefficientFriction(const ChVector3d& loc) const
{
  ChVector3d Point, Normal;
  double Height;
  float Friction;
  GetProperties(loc, Point, Height, Normal, Friction);
  return Friction;
}

void UChronoMovementComponent::BeginPlay()
{
  Super::BeginPlay();

  DisableUE4VehiclePhysics();

  // Step after the ticks that hand this tick's control to ProcessControl (the AI controller's, and the vehicle's own in velocity control); otherwise the order varies and synchronous runs drift apart.
  AddTickPrerequisiteActor(CarlaVehicle);
  if (AController* Controller = CarlaVehicle->GetController())
  {
    AddTickPrerequisiteActor(Controller);
  }

  // The Chrono vehicle was already built by CreateChronoMovementComponent.

  // Create the terrain
  Terrain = chrono_types::make_shared<UERayCastTerrain>(CarlaVehicle, Vehicle.get());

  CarlaVehicle->OnActorHit.AddDynamic(
      this, &UChronoMovementComponent::OnVehicleHit);
  CarlaVehicle->GetMesh()->OnComponentBeginOverlap.AddDynamic(
      this, &UChronoMovementComponent::OnVehicleOverlap);
  CarlaVehicle->GetMesh()->SetCollisionResponseToChannel(
      ECollisionChannel::ECC_WorldStatic, ECollisionResponse::ECR_Overlap);
}

void UChronoMovementComponent::InitializeChronoVehicle()
{
  // // // Chrono System
  // Chrono 9+ has no default collision system; use Bullet as Chrono 6 did.
  Sys.SetCollisionSystemType(ChCollisionSystem::Type::BULLET);
  Sys.SetGravitationalAcceleration(ChVector3d(0, 0, -9.81));
  Sys.SetSolverType(ChSolver::Type::BARZILAIBORWEIN);
  Sys.GetSolver()->AsIterative()->SetMaxIterations(150);
  Sys.SetMaxPenetrationRecoverySpeed(4.0);

  // Initial location with small offset to prevent falling through the ground
  FVector VehicleLocation = CarlaVehicle->GetActorLocation() + FVector(0,0,25);
  FQuat VehicleRotation = CarlaVehicle->GetActorRotation().Quaternion();
  auto ChronoLocation = UE4LocationToChrono(VehicleLocation);
  auto ChronoRotation = UE4QuatToChrono(VehicleRotation);

  // Set base path for vehicle JSON files
  SetVehicleDataPath(carla::rpc::FromFString(BaseJSONPath));

  std::string BasePath_string = carla::rpc::FromFString(BaseJSONPath);

  // Create full path for json files
  // Do NOT use vehicle::GetDataFile() as strings from chrono lib
  // messes with unreal's std lib
  std::string VehicleJSON_string = carla::rpc::FromFString(VehicleJSON);
  std::string VehiclePath_string = BasePath_string + VehicleJSON_string;
  FString VehicleJSONPath = carla::rpc::ToFString(VehiclePath_string);

  std::string PowerTrainJSON_string = carla::rpc::FromFString(PowertrainJSON);
  std::string PowerTrain_string = BasePath_string + PowerTrainJSON_string;
  FString PowerTrainJSONPath = carla::rpc::ToFString(PowerTrain_string);

  std::string TireJSON_string = carla::rpc::FromFString(TireJSON);
  std::string Tire_string = BasePath_string + TireJSON_string;
  FString TireJSONPath = carla::rpc::ToFString(Tire_string);

  UE_LOG(LogCarla, Log, TEXT("Loading Chrono files: Vehicle: %s, PowerTrain: %s, Tire: %s"),
      *VehicleJSONPath,
      *PowerTrainJSONPath,
      *TireJSONPath);
  // Engine and transmission resolved from the powertrain template in CreateChronoMovementComponent.
  std::string EngineJSON_string =
      BasePath_string + carla::rpc::FromFString(EngineJSON);
  std::string TransmissionJSON_string =
      BasePath_string + carla::rpc::FromFString(TransmissionJSON);

  // Create JSON vehicle; its powertrain and tires come from the RPC templates, not the vehicle JSON.
  Vehicle = chrono_types::make_shared<WheeledVehicle>(
      &Sys,
      VehiclePath_string,
      false,
      false);
  Vehicle->Initialize(ChCoordsysd(ChronoLocation, ChronoRotation));
  Vehicle->GetChassis()->SetFixed(false);
  // Create and initialize the powertrain System
  auto Engine = ReadEngineJSON(EngineJSON_string);
  auto Transmission = ReadTransmissionJSON(TransmissionJSON_string);
  if (!Engine || !Transmission)
  {
    throw std::runtime_error("could not read the engine or transmission template");
  }
  Vehicle->InitializePowertrain(
      chrono_types::make_shared<ChPowertrainAssembly>(Engine, Transmission));
  // Create the tires without visualization; a MESH one crashes the server if the tire .obj is missing.
  for (auto& axle : Vehicle->GetAxles()) {
      for (auto& wheel : axle->GetWheels()) {
          auto tire = ReadTireJSON(Tire_string);
          if (!tire)
          {
            throw std::runtime_error("could not read the tire template");
          }
          Vehicle->InitializeTire(tire, wheel, VisualizationType::NONE);
      }
  }
}

void UChronoMovementComponent::ProcessControl(FVehicleControl &Control)
{
  VehicleControl = Control;
  auto Transmission = Vehicle ? Vehicle->GetTransmission() : nullptr;
  if (Transmission && Transmission->IsAutomatic())
  {
    Transmission->asAutomatic()->SetDriveMode(VehicleControl.bReverse ?
        ChAutomaticTransmission::DriveMode::REVERSE :
        ChAutomaticTransmission::DriveMode::FORWARD);
  }
  // Report the gear back (-1 reverse, 0 neutral, 1+ forward), or FlushVehicleControl() drops reverse.
  if (Transmission)
  {
    Control.Gear = Transmission->GetCurrentGear();
  }
}

void UChronoMovementComponent::TickComponent(float DeltaTime,
      ELevelTick TickType,
      FActorComponentTickFunction* ThisTickFunction)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(UChronoMovementComponent::TickComponent);
  // A pose this component did not write comes from set_transform: restart Chrono there instead of reading the jump as divergence.
  constexpr double TeleportDistance = 1.0; // cm
  constexpr double TeleportAngle = 0.01; // rad
  if (bLastActorPoseValid &&
      (FVector::Dist(CarlaVehicle->GetActorLocation(), LastActorLocation) > TeleportDistance ||
       CarlaVehicle->GetActorQuat().AngularDistance(LastActorRotation) > TeleportAngle))
  {
    if (!ResetChronoVehicle())
    {
      return;
    }
  }
  if (DeltaTime > MaxSubstepDeltaTime)
  {
    uint64_t NumberSubSteps =
        FGenericPlatformMath::FloorToInt(DeltaTime/MaxSubstepDeltaTime);
    if (NumberSubSteps < MaxSubsteps)
    {
      for (uint64_t i = 0; i < NumberSubSteps; ++i)
      {
        AdvanceChronoSimulation(MaxSubstepDeltaTime);
      }
      float RemainingTime = DeltaTime - NumberSubSteps*MaxSubstepDeltaTime;
      if (RemainingTime > 0)
      {
        AdvanceChronoSimulation(RemainingTime);
      }
    }
    else
    {
      double SubDelta = DeltaTime / MaxSubsteps;
      for (uint64_t i = 0; i < MaxSubsteps; ++i)
      {
        AdvanceChronoSimulation(SubDelta);
      }
    }
  }
  else
  {
    AdvanceChronoSimulation(DeltaTime);
  }

  const auto ChronoPositionOffset = ChVector3d(ChronoLocationOffset.X, ChronoLocationOffset.Y, ChronoLocationOffset.Z);
  auto VehiclePos = Vehicle->GetPos() + ChronoPositionOffset;
  auto VehicleRot = Vehicle->GetRot();
  double Time = Vehicle->GetSystem()->GetChTime();

  FVector NewLocation = ChronoToUE4Location(VehiclePos);
  FQuat NewRotation = ChronoToUE4Quat(VehicleRot);
  // Before moving the actor, hand a diverged simulation (non-finite, too fast, or jumping) back to Chaos at rest.
  constexpr double MaxPlausibleSpeed = 150.0; // m/s, 540 km/h
  constexpr double MaxPlausibleTurnRate = 4.0 * PI; // rad/s, 720 deg/s
  auto IsFinite = [](double X, double Y, double Z, double W = 0.0)
  {
    return FMath::IsFinite(X) && FMath::IsFinite(Y) &&
        FMath::IsFinite(Z) && FMath::IsFinite(W);
  };
  const double ChronoSpeed = Vehicle->GetPointVelocity(ChVector3d(0,0,0)).Length();
  FRotator NewRotator = NewRotation.Rotator();
  // The template's pose offset; the default compensates the sedan, which settles nose-down with its origin above the ground.
  NewRotator.Add(ChronoPitchOffset, 0.f, 0.f);
  const double JumpSpeed = DeltaTime > 0.f ?
      CMTOM * FVector::Dist(NewLocation, CarlaVehicle->GetActorLocation()) / DeltaTime :
      0.0;
  const double TurnRate = DeltaTime > 0.f ?
      CarlaVehicle->GetActorQuat().AngularDistance(NewRotator.Quaternion()) / DeltaTime :
      0.0;
  if (!IsFinite(NewLocation.X, NewLocation.Y, NewLocation.Z) ||
      !IsFinite(NewRotation.X, NewRotation.Y, NewRotation.Z, NewRotation.W) ||
      !FMath::IsFinite(ChronoSpeed) || ChronoSpeed > MaxPlausibleSpeed ||
      JumpSpeed > MaxPlausibleSpeed || TurnRate > MaxPlausibleTurnRate)
  {
    bLastActorPoseValid = false;
    UE_LOG(LogCarla, Warning, TEXT(
        "Error: Chrono simulation diverged (non-finite pose, a speed of %g m/s, "
        "a jump of %g m/s or a turn of %g deg/s). Disabling chrono physics..."),
        ChronoSpeed, JumpSpeed, FMath::RadiansToDegrees(TurnRate));
    DisableChronoPhysics(true);
    return;
  }
  CarlaVehicle->SetActorLocation(NewLocation);
  CarlaVehicle->SetActorRotation(NewRotator);
  LastActorLocation = CarlaVehicle->GetActorLocation();
  LastActorRotation = CarlaVehicle->GetActorQuat();
  bLastActorPoseValid = true;
}

bool UChronoMovementComponent::ResetChronoVehicle()
{
  UE_LOG(LogCarla, Log, TEXT("Chrono vehicle teleported; restarting Chrono at rest at the new pose."));
  bLastActorPoseValid = false;
  Terrain.reset();
  Vehicle.reset();
  Sys.Clear();
  try
  {
    InitializeChronoVehicle();
  }
  catch (const std::exception& Exception)
  {
    UE_LOG(LogCarla, Warning, TEXT("Chrono could not rebuild the vehicle after a teleport (%s); reverting to the default physics."),
        *carla::rpc::ToFString(Exception.what()));
    DisableChronoPhysics(true);
    return false;
  }
  Terrain = chrono_types::make_shared<UERayCastTerrain>(CarlaVehicle, Vehicle.get());
  return true;
}

void UChronoMovementComponent::AdvanceChronoSimulation(float StepSize)
{
  double Time = Vehicle->GetSystem()->GetChTime();
  double Throttle = VehicleControl.Throttle;
  double Steering = -VehicleControl.Steer; // RHF to LHF
  double Brake = VehicleControl.Brake + VehicleControl.bHandBrake;
  Vehicle->Synchronize(Time, {Steering, Throttle, Brake, 0.0}, *Terrain.get());
  Vehicle->Advance(StepSize);
  Sys.DoStepDynamics(StepSize);
}

FVector UChronoMovementComponent::GetVelocity() const
{
  if (Vehicle)
  {
    return ChronoToUE4Location(
        Vehicle->GetPointVelocity(ChVector3d(0,0,0)));
  }
  return FVector();
}

int32 UChronoMovementComponent::GetVehicleCurrentGear() const
{
  if (Vehicle)
  {
    auto Transmission = Vehicle->GetTransmission();
    if (Transmission)
    {
      return Transmission->GetCurrentGear();
    }
  }
  return 0;
}

float UChronoMovementComponent::GetVehicleForwardSpeed() const
{
  if (Vehicle)
  {
    return GetVelocity().X;
  }
  return 0.f;
}

void UChronoMovementComponent::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
  if(!CarlaVehicle)
  {
    Super::EndPlay(EndPlayReason);
    return;
  }
  // reset callbacks to react to collisions
  CarlaVehicle->OnActorHit.RemoveDynamic(
      this, &UChronoMovementComponent::OnVehicleHit);
  CarlaVehicle->GetMesh()->OnComponentBeginOverlap.RemoveDynamic(
      this, &UChronoMovementComponent::OnVehicleOverlap);
  CarlaVehicle->GetMesh()->SetCollisionResponseToChannel(
      ECollisionChannel::ECC_WorldStatic, ECollisionResponse::ECR_Block);
  Super::EndPlay(EndPlayReason);
}
#endif

void UChronoMovementComponent::DisableSpecialPhysics()
{
  DisableChronoPhysics();
}

void UChronoMovementComponent::DisableChronoPhysics(bool bResetVelocity)
{
  this->SetComponentTickEnabled(false);
  // Read before the swap below, while GetVelocity() is still Chrono's.
  const FVector Velocity = bResetVelocity ? FVector::ZeroVector : GetVelocity();
  CarlaVehicle->OnActorHit.RemoveDynamic(this, &UChronoMovementComponent::OnVehicleHit);
  CarlaVehicle->GetMesh()->OnComponentBeginOverlap.RemoveDynamic(
      this, &UChronoMovementComponent::OnVehicleOverlap);
  CarlaVehicle->GetMesh()->SetCollisionResponseToChannel(
      ECollisionChannel::ECC_WorldStatic, ECollisionResponse::ECR_Block);
  // Swap components before re-enabling Chaos, which reads the velocity (NaN from a diverged Chrono).
  UDefaultMovementComponent::CreateDefaultMovementComponent(CarlaVehicle);
  EnableUE4VehiclePhysics(Velocity, bResetVelocity);
}

void UChronoMovementComponent::OnVehicleHit(AActor *Actor,
    AActor *OtherActor,
    FVector NormalImpulse,
    const FHitResult &Hit)
{
  UE_LOG(LogCarla, Warning, TEXT("Chrono physics does not support collisions yet, reverting to the default physics (hit %s)."),
      *GetNameSafe(OtherActor));
  DisableChronoPhysics();
}

// On car mesh overlap, only works when carsim is enabled
// (this event triggers when overlapping with static environment)
void UChronoMovementComponent::OnVehicleOverlap(
    UPrimitiveComponent* OverlappedComponent,
    AActor* OtherActor,
    UPrimitiveComponent* OtherComp,
    int32 OtherBodyIndex,
    bool bFromSweep,
    const FHitResult & SweepResult)
{
  if (OtherComp->GetCollisionResponseToChannel(
      ECollisionChannel::ECC_WorldDynamic) ==
      ECollisionResponse::ECR_Block &&
      !IsDrivenOver(OtherComp))
  {
    const UStaticMeshComponent* StaticMesh = Cast<UStaticMeshComponent>(OtherComp);
    UE_LOG(LogCarla, Warning, TEXT("Chrono physics does not support collisions yet, reverting to the default physics (overlapped %s of %s)."),
        StaticMesh ? *GetNameSafe(StaticMesh->GetStaticMesh()) : *GetNameSafe(OtherComp), *GetNameSafe(OtherActor));
    DisableChronoPhysics();
  }
}

bool UChronoMovementComponent::IsDrivenOver(const UPrimitiveComponent *Component) const
{
#ifdef WITH_CHRONO
  // Ground the vehicle drives over (under a wheel's contact patch, or no taller than a curb above the lowest tire bottom) is carried by the terrain, not a collision.
  constexpr double MaxClimbHeight = 15.0; // cm
  if (!Vehicle || !Component)
  {
    return false;
  }
  UWorld *World = CarlaVehicle->GetWorld();
  const FVector Forward = CarlaVehicle->GetActorForwardVector();
  const FVector Right = CarlaVehicle->GetActorRightVector();
  FCollisionQueryParams CollisionQueryParams;
  CollisionQueryParams.AddIgnoredActor(CarlaVehicle);
  double LowestWheelBottom = TNumericLimits<double>::Max();
  bool bUnderAWheel = false;
  for (const auto &Axle : Vehicle->GetAxles())
  {
    for (const auto &Wheel : Axle->GetWheels())
    {
      const auto Tire = Wheel->GetTire();
      const double Radius = (Tire ? Tire->GetRadius() : 0.35) * MTOCM;
      const double HalfWidth = 0.5 * (Tire ? Tire->GetWidth() : 0.25) * MTOCM;
      const FVector Centre = ChronoToUE4Location(Wheel->GetPos());
      LowestWheelBottom = FMath::Min(LowestWheelBottom, Centre.Z - Radius);
      for (double Along : {-Radius, 0.0, Radius})
      {
        for (double Across : {-HalfWidth, 0.0, HalfWidth})
        {
          const FVector Start = Centre + Along * Forward + Across * Right;
          FHitResult Hit;
          bUnderAWheel = bUnderAWheel || (World->LineTraceSingleByChannel(
                  Hit, Start, Start - FVector(0, 0, 2.0 * Radius),
                  ECC_GameTraceChannel2, CollisionQueryParams, FCollisionResponseParams()) &&
              Hit.GetComponent() == Component);
        }
      }
    }
  }
  return bUnderAWheel || Component->Bounds.GetBox().Max.Z < LowestWheelBottom + MaxClimbHeight;
#else
  return false;
#endif
}
