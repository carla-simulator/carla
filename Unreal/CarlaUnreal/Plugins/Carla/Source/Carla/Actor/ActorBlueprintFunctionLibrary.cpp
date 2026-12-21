// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "Carla/Actor/ActorBlueprintFunctionLibrary.h"
#include "Engine/Engine.h"
#include "Carla.h"
#include "Carla/Actor/ActorDescription.h"
#include "Carla/Sensor/GnssSensor.h"
#include "Carla/Autoware/Sensors/AutowareGnssSensor.h"
#include "Carla/Sensor/Radar.h"
#include "Carla/Sensor/InertialMeasurementUnit.h"
#include "Carla/Sensor/V2XSensor.h"
#include "Carla/Sensor/CustomV2XSensor.h"
#include "Carla/Sensor/LidarDescription.h"
#include "Carla/Sensor/SceneCaptureSensor.h"
#include "Carla/Sensor/ShaderBasedSensor.h"
#include "Carla/Sensor/SceneCaptureSensor_WideAngleLens.h"
#include "Carla/Sensor/ShaderBasedSensor_WideAngleLens.h"
#include "Carla/Util/ScopedStack.h"
#include "BlueprintLibary/PostProcessJsonUtils.h"
#include "Engine/StaticMeshActor.h"

#include <algorithm>
#include <limits>
#include <stack>

static constexpr float DefaultKannalaBrandtCoefficients[] =
{
  0.08309221636708493f,
  0.01112126630599195f,
  0.008587261043925865f,
  0.0008542188930970716f
};

/// Checks validity of FActorDefinition.
class FActorDefinitionValidator
{
public:
  /// Iterate all actor definitions and their properties and display messages on
  /// error.
  bool AreValid(const TArray<FActorDefinition> &ActorDefinitions)
  {
    return AreValid(TEXT("Actor Definition"), ActorDefinitions);
  }

  /// Validate @a ActorDefinition and display messages on error.
  bool SingleIsValid(const FActorDefinition &Definition)
  {
    auto ScopeText = FString::Printf(TEXT("[Actor Definition : %s]"), *Definition.Id);
    auto Scope = Stack.PushScope(ScopeText);
    return IsValid(Definition);
  }

private:
  /// If @a Predicate is false, print an error message. If possible the message
  /// is printed to the editor window.
  template <typename T, typename... ARGS>
  bool OnScreenAssert(bool Predicate, const T &Format, ARGS &&...Args) const
  {
    if (!Predicate)
    {
      FString Message;
      for (auto &String : Stack)
      {
        Message += String;
      }
      Message += TEXT(" ");
      // FString::Printf validates its format string at compile time in UE 5.8,
      // which rejects a format forwarded through a function parameter.
      // FCString::Snprintf accepts the forwarded literal reference.
      TCHAR Formatted[4096];
      FCString::Snprintf(Formatted, UE_ARRAY_COUNT(Formatted), Format, std::forward<ARGS>(Args)...);
      Message += Formatted;

      UE_LOG(LogCarla, Error, TEXT("%s"), *Message);
#if WITH_EDITOR
      if (GEngine)
      {
        GEngine->AddOnScreenDebugMessage(42, 15.0f, FColor::Red, Message);
      }
#endif // WITH_EDITOR
    }
    return Predicate;
  }

  template <typename T>
  FString GetDisplayId(const FString &Type, size_t Index, const T &Item)
  {
    return FString::Printf(TEXT("[%s %d : %s]"), *Type, Index, *Item.Id);
  }

  FString GetDisplayId(const FString &Type, size_t Index, const FString &Item)
  {
    return FString::Printf(TEXT("[%s %d : %s]"), *Type, Index, *Item);
  }

  /// Applies @a Validator to each item in @a Array. Pushes a new context to the
  /// stack for each item.
  template <typename T, typename F>
  bool ForEach(const FString &Type, const TArray<T> &Array, F Validator)
  {
    bool Result = true;
    auto Counter = 0u;
    for (const auto &Item : Array)
    {
      auto Scope = Stack.PushScope(GetDisplayId(Type, Counter, Item));
      Result &= Validator(Item);
      ++Counter;
    }
    return Result;
  }

  /// Applies @a IsValid to each item in @a Array. Pushes a new context to the
  /// stack for each item.
  template <typename T>
  bool AreValid(const FString &Type, const TArray<T> &Array)
  {
    return ForEach(Type, Array, [this](const auto &Item)
                   { return IsValid(Item); });
  }

  bool IsIdValid(const FString &Id)
  {
    /// @todo Do more checks.
    return OnScreenAssert((!Id.IsEmpty() && Id != TEXT(".")), TEXT("Id cannot be empty"));
  }

  bool AreTagsValid(const FString &Tags)
  {
    /// @todo Do more checks.
    return OnScreenAssert(!Tags.IsEmpty(), TEXT("Tags cannot be empty"));
  }

  bool IsValid(const EActorAttributeType Type)
  {
    /// @todo Do more checks.
    return OnScreenAssert(Type < EActorAttributeType::SIZE, TEXT("Invalid type"));
  }

  bool ValueIsValid(const EActorAttributeType Type, const FString &Value)
  {
    /// @todo Do more checks.
    return true;
  }

  bool IsValid(const FActorVariation &Variation)
  {
    return IsIdValid(Variation.Id) &&
           IsValid(Variation.Type) &&
           OnScreenAssert(Variation.RecommendedValues.Num() > 0, TEXT("Recommended values cannot be empty")) &&
           ForEach(TEXT("Recommended Value"), Variation.RecommendedValues, [&](auto &Value)
                   { return ValueIsValid(Variation.Type, Value); });
  }

  bool IsValid(const FActorAttribute &Attribute)
  {
    return IsIdValid(Attribute.Id) &&
           IsValid(Attribute.Type) &&
           ValueIsValid(Attribute.Type, Attribute.Value);
  }

  bool IsValid(const FActorDefinition &ActorDefinition)
  {
    /// @todo Validate Class and make sure IDs are not repeated.
    return IsIdValid(ActorDefinition.Id) &&
           AreTagsValid(ActorDefinition.Tags) &&
           AreValid(TEXT("Variation"), ActorDefinition.Variations) &&
           AreValid(TEXT("Attribute"), ActorDefinition.Attributes);
  }

  FScopedStack<FString> Stack;
};

template <typename... ARGS>
static FString JoinStrings(const FString &Separator, ARGS &&...Args)
{
  return FString::Join(TArray<FString>{std::forward<ARGS>(Args)...}, *Separator);
}

static FString ColorToFString(const FColor &Color)
{
  return JoinStrings(
      TEXT(","),
      FString::FromInt(Color.R),
      FString::FromInt(Color.G),
      FString::FromInt(Color.B));
}

static FString VectorToFString(const FVector &TextVector)
{
  return JoinStrings(
      TEXT(","),
      FString::SanitizeFloat(TextVector.X),
      FString::SanitizeFloat(TextVector.Y),
      FString::SanitizeFloat(TextVector.Z));
}

/// ============================================================================
/// -- Actor definition validators ---------------------------------------------
/// ============================================================================

bool UActorBlueprintFunctionLibrary::CheckActorDefinition(const FActorDefinition &ActorDefinition)
{
  FActorDefinitionValidator Validator;
  return Validator.SingleIsValid(ActorDefinition);
}

bool UActorBlueprintFunctionLibrary::CheckActorDefinitions(const TArray<FActorDefinition> &ActorDefinitions)
{
  FActorDefinitionValidator Validator;
  return Validator.AreValid(ActorDefinitions);
}

/// ============================================================================
/// -- Helpers to create actor definitions -------------------------------------
/// ============================================================================

template <typename... TStrs>
static void FillIdAndTags(FActorDefinition &Def, TStrs &&...Strings)
{
  Def.Id = JoinStrings(TEXT("."), std::forward<TStrs>(Strings)...).ToLower();
  Def.Tags = JoinStrings(TEXT(","), std::forward<TStrs>(Strings)...).ToLower();

  // each actor gets an actor role name attribute (empty by default)
  FActorVariation ActorRole;
  ActorRole.Id = TEXT("role_name");
  ActorRole.Type = EActorAttributeType::String;
  ActorRole.RecommendedValues = {TEXT("default")};
  ActorRole.bRestrictToRecommended = false;
  Def.Variations.Emplace(ActorRole);

  // ROS2
  {
    FActorVariation Var;
    Var.Id = TEXT("ros_name");
    Var.Type = EActorAttributeType::String;
    Var.RecommendedValues = {Def.Id};
    Var.bRestrictToRecommended = false;
    Def.Variations.Emplace(Var);
  }

  // Exact ROS2 topic-name override (tier4 Autoware port); when left at the
  // default (== blueprint id) the runtime generates the conventional topic.
  {
    FActorVariation Var;
    Var.Id = TEXT("ros_topic_name");
    Var.Type = EActorAttributeType::String;
    Var.RecommendedValues = {Def.Id};
    Var.bRestrictToRecommended = false;
    Def.Variations.Emplace(Var);
  }

  // frame_id of the published messages (empty: the ros_name), e.g. a frame of
  // the robot's own TF tree
  {
    FActorVariation Var;
    Var.Id = TEXT("ros_frame_id");
    Var.Type = EActorAttributeType::String;
    Var.RecommendedValues = {TEXT("")};
    Var.bRestrictToRecommended = false;
    Def.Variations.Emplace(Var);
  }

  // Whether the actor's transform is published on /tf (off when its frame
  // already belongs to the robot's own TF tree)
  {
    FActorVariation Var;
    Var.Id = TEXT("ros_publish_tf");
    Var.Type = EActorAttributeType::Bool;
    Var.RecommendedValues = {TEXT("true")};
    Var.bRestrictToRecommended = false;
    Def.Variations.Emplace(Var);
  }
}

static void AddRecommendedValuesForActorRoleName(
    FActorDefinition &Definition,
    TArray<FString> &&RecommendedValues)
{
  for (auto &&ActorVariation : Definition.Variations)
  {
    if (ActorVariation.Id == "role_name")
    {
      ActorVariation.RecommendedValues = RecommendedValues;
      return;
    }
  }
}

static void AddRecommendedValuesForSensorRoleNames(FActorDefinition &Definition)
{
  AddRecommendedValuesForActorRoleName(Definition, {TEXT("front"), TEXT("back"), TEXT("left"), TEXT("right"), TEXT("front_left"), TEXT("front_right"), TEXT("back_left"), TEXT("back_right")});
}

static void AddVariationsForSensor(FActorDefinition &Def)
{
  FActorVariation Tick;

  Tick.Id = TEXT("sensor_tick");
  Tick.Type = EActorAttributeType::Float;
  Tick.RecommendedValues = {TEXT("0.0")};
  Tick.bRestrictToRecommended = false;

  Def.Variations.Emplace(Tick);
}

static void AddVariationsForTrigger(FActorDefinition &Def)
{
  // Friction
  FActorVariation Friction;
  Friction.Id = FString("friction");
  Friction.Type = EActorAttributeType::Float;
  Friction.RecommendedValues = {TEXT("3.5f")};
  Friction.bRestrictToRecommended = false;
  Def.Variations.Emplace(Friction);

  // Extent
  FString Extent("extent");
  FString Coordinates[3] = {FString("x"), FString("y"), FString("z")};

  for (auto Coordinate : Coordinates)
  {
    FActorVariation ExtentCoordinate;

    ExtentCoordinate.Id = JoinStrings(TEXT("_"), Extent, Coordinate);
    ExtentCoordinate.Type = EActorAttributeType::Float;
    ExtentCoordinate.RecommendedValues = {TEXT("1.0f")};
    ExtentCoordinate.bRestrictToRecommended = false;

    Def.Variations.Emplace(ExtentCoordinate);
  }
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeGenericDefinition(
    const FString &Category,
    const FString &Type,
    const FString &Id)
{
  FActorDefinition Definition;
  FillIdAndTags(Definition, Category, Type, Id);
  return Definition;
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeGenericSensorDefinition(
    const FString &Type,
    const FString &Id)
{
  auto Definition = MakeGenericDefinition(TEXT("sensor"), Type, Id);
  AddRecommendedValuesForSensorRoleNames(Definition);
  return Definition;
}

/// Show-only render mode attributes shared by every scene-capture camera
/// family (pinhole, wide-angle cubemap and ray-traced lens). See
/// FCarlaShowOnlyFilter for the semantics.
static void AddShowOnlyVariations(FActorDefinition &Definition)
{
  FActorVariation ShowOnlyTags;
  ShowOnlyTags.Id = TEXT("show_only_tags");
  ShowOnlyTags.Type = EActorAttributeType::String;
  ShowOnlyTags.RecommendedValues = {TEXT("")};
  ShowOnlyTags.bRestrictToRecommended = false;

  FActorVariation ShadowCatcherTags;
  ShadowCatcherTags.Id = TEXT("shadow_catcher_tags");
  ShadowCatcherTags.Type = EActorAttributeType::String;
  ShadowCatcherTags.RecommendedValues = {TEXT("")};
  ShadowCatcherTags.bRestrictToRecommended = false;

  FActorVariation ShowOnlyActorIds;
  ShowOnlyActorIds.Id = TEXT("show_only_actor_ids");
  ShowOnlyActorIds.Type = EActorAttributeType::String;
  ShowOnlyActorIds.RecommendedValues = {TEXT("")};
  ShowOnlyActorIds.bRestrictToRecommended = false;

  Definition.Variations.Append({ShowOnlyTags, ShadowCatcherTags, ShowOnlyActorIds});
}

template <typename CameraT>
static void SetShowOnlyFromDescription(const FActorDescription &Description, CameraT *Camera)
{
  using L = UActorBlueprintFunctionLibrary;
  const auto &Variations = Description.Variations;
  if (Variations.Contains("show_only_tags"))
    Camera->SetShowOnlyTags(L::RetrieveActorAttributeToString("show_only_tags", Variations, TEXT("")));
  if (Variations.Contains("shadow_catcher_tags"))
    Camera->SetShadowCatcherTags(L::RetrieveActorAttributeToString("shadow_catcher_tags", Variations, TEXT("")));
  if (Variations.Contains("show_only_actor_ids"))
    Camera->SetShowOnlyActorIds(L::RetrieveActorAttributeToString("show_only_actor_ids", Variations, TEXT("")));
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeCameraDefinition(
    const FString &Id,
    const bool bEnableModifyingPostProcessEffects)
{
  FActorDefinition Definition;
  bool Success;
  MakeCameraDefinition(Id, bEnableModifyingPostProcessEffects, Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeCameraDefinition(
    const FString &Id,
    const bool bEnableModifyingPostProcessEffects,
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("camera"), Id);
  AddRecommendedValuesForSensorRoleNames(Definition);
  AddVariationsForSensor(Definition);

  // FOV
  FActorVariation FOV;
  FOV.Id = TEXT("fov");
  FOV.Type = EActorAttributeType::Float;
  FOV.RecommendedValues = {TEXT("90.0")};
  FOV.bRestrictToRecommended = false;

  // Resolution
  FActorVariation ResX;
  ResX.Id = TEXT("image_size_x");
  ResX.Type = EActorAttributeType::Int;
  ResX.RecommendedValues = {TEXT("800")};
  ResX.bRestrictToRecommended = false;

  FActorVariation ResY;
  ResY.Id = TEXT("image_size_y");
  ResY.Type = EActorAttributeType::Int;
  ResY.RecommendedValues = {TEXT("600")};
  ResY.bRestrictToRecommended = false;

  // Lens parameters
  FActorVariation LensCircleFalloff;
  LensCircleFalloff.Id = TEXT("lens_circle_falloff");
  LensCircleFalloff.Type = EActorAttributeType::Float;
  LensCircleFalloff.RecommendedValues = {TEXT("5.0")};
  LensCircleFalloff.bRestrictToRecommended = false;

  FActorVariation LensCircleMultiplier;
  LensCircleMultiplier.Id = TEXT("lens_circle_multiplier");
  LensCircleMultiplier.Type = EActorAttributeType::Float;
  LensCircleMultiplier.RecommendedValues = {TEXT("0.0")};
  LensCircleMultiplier.bRestrictToRecommended = false;

  FActorVariation LensK;
  LensK.Id = TEXT("lens_k");
  LensK.Type = EActorAttributeType::Float;
  LensK.RecommendedValues = {TEXT("-1.0")};
  LensK.bRestrictToRecommended = false;

  FActorVariation LensKcube;
  LensKcube.Id = TEXT("lens_kcube");
  LensKcube.Type = EActorAttributeType::Float;
  LensKcube.RecommendedValues = {TEXT("0.0")};
  LensKcube.bRestrictToRecommended = false;

  FActorVariation LensXSize;
  LensXSize.Id = TEXT("lens_x_size");
  LensXSize.Type = EActorAttributeType::Float;
  LensXSize.RecommendedValues = {TEXT("0.08")};
  LensXSize.bRestrictToRecommended = false;

  FActorVariation LensYSize;
  LensYSize.Id = TEXT("lens_y_size");
  LensYSize.Type = EActorAttributeType::Float;
  LensYSize.RecommendedValues = {TEXT("0.08")};
  LensYSize.bRestrictToRecommended = false;

  // Per-sensor hardware ray-tracing opt-out. Defaults to true so camera
  // output matches the simulator viewport. Set to false to skip the ~700
  // MiB-1 GiB VRAM cost of per-camera HW-RT for sensors that do not need
  // it (depth, semantic, lidar). The global CVar carla.Camera.UseRayTracing
  // forces on/off across every camera regardless of this attribute.
  FActorVariation UseRayTracing;
  UseRayTracing.Id = TEXT("use_ray_tracing");
  UseRayTracing.Type = EActorAttributeType::Bool;
  UseRayTracing.RecommendedValues = {TEXT("true")};
  UseRayTracing.bRestrictToRecommended = false;

  // Optional DLSS Super Resolution upscaling: render the capture internally at
  // dlss_screen_percentage (25-100) of the output resolution and let DLSS fill
  // the full-size image. Off by default so non-NVIDIA users keep the stock
  // full-resolution path; without NVIDIA hardware an enabled sensor degrades
  // to a bilinear upscale (output stays full size and valid). Requires
  // enable_postprocess_effects=true for DLSS (temporal AA) to engage.
  FActorVariation EnableDLSS;
  EnableDLSS.Id = TEXT("enable_dlss");
  EnableDLSS.Type = EActorAttributeType::Bool;
  EnableDLSS.RecommendedValues = {TEXT("false")};
  EnableDLSS.bRestrictToRecommended = false;

  FActorVariation DLSSScreenPercentage;
  DLSSScreenPercentage.Id = TEXT("dlss_screen_percentage");
  DLSSScreenPercentage.Type = EActorAttributeType::Float;
  // 50 renders a quarter of the pixels (DLSS "Performance"); 33 one ninth
  // ("Ultra Performance").
  DLSSScreenPercentage.RecommendedValues = {TEXT("50.0")};
  DLSSScreenPercentage.bRestrictToRecommended = false;

  Definition.Variations.Append({ResX,
                                ResY,
                                FOV,
                                LensCircleFalloff,
                                LensCircleMultiplier,
                                LensK,
                                LensKcube,
                                LensXSize,
                                LensYSize,
                                UseRayTracing,
                                EnableDLSS,
                                DLSSScreenPercentage});

  if (bEnableModifyingPostProcessEffects)
  {
    FActorVariation PostProccess;
    PostProccess.Id = TEXT("enable_postprocess_effects");
    PostProccess.Type = EActorAttributeType::Bool;
    PostProccess.RecommendedValues = {TEXT("true")};
    PostProccess.bRestrictToRecommended = false;

    // post_process_profile
    FActorVariation post_process_profile;
    post_process_profile.Id = TEXT("post_process_profile");
    post_process_profile.Type = EActorAttributeType::String;
    post_process_profile.RecommendedValues = {TEXT("")};
    post_process_profile.bRestrictToRecommended = false;

    Definition.Variations.Append({PostProccess, post_process_profile});

  }

  AddShowOnlyVariations(Definition);

  Success = CheckActorDefinition(Definition);
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeWideAngleLensCameraDefinition(
    const FString &Id,
    bool bEnableModifyingPostProcessEffects)
{
  FActorDefinition Definition;
  bool Success;
  MakeWideAngleLensCameraDefinition(Id, bEnableModifyingPostProcessEffects, Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeWideAngleLensCameraDefinition(
    const FString &Id,
    bool bEnableModifyingPostProcessEffects,
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("camera"), Id + TEXT("_fisheye"));
  AddRecommendedValuesForSensorRoleNames(Definition);
  AddVariationsForSensor(Definition);

  // Camera Model (same names as sensor.camera.rt_lens; "kannala-brandt" is
  // also accepted for backwards compatibility).
  FActorVariation CameraModel;
  CameraModel.Id = TEXT("camera_model");
  CameraModel.Type = EActorAttributeType::String;
  CameraModel.RecommendedValues =
  {
    TEXT("perspective"),
    TEXT("stereographic"),
    TEXT("equidistant"),
    TEXT("equisolid"),
    TEXT("orthographic"),
    TEXT("kannala_brandt"),
    TEXT("lut"),
    TEXT("ftheta")
  };
  CameraModel.bRestrictToRecommended = false;

  // Lens calibration shared with sensor.camera.rt_lens (see
  // ASceneCaptureSensor_WideAngleLens::SetLensIntrinsics / SetLensLUT):
  // fx, fy, cx, cy in normalized viewport units (x_px = (cx + fx * R cos phi)
  // * width, y_px = (cy + fy * R sin phi) * height). fx <= 0 keeps the legacy
  // fov / focal_length projection centred on the image.
  FActorVariation WAL_Fx;
  WAL_Fx.Id = TEXT("fx");
  WAL_Fx.Type = EActorAttributeType::Float;
  WAL_Fx.RecommendedValues = {TEXT("0.0")};
  WAL_Fx.bRestrictToRecommended = false;

  FActorVariation WAL_Fy;
  WAL_Fy.Id = TEXT("fy");
  WAL_Fy.Type = EActorAttributeType::Float;
  WAL_Fy.RecommendedValues = {TEXT("0.0")};
  WAL_Fy.bRestrictToRecommended = false;

  FActorVariation WAL_Cx;
  WAL_Cx.Id = TEXT("cx");
  WAL_Cx.Type = EActorAttributeType::Float;
  WAL_Cx.RecommendedValues = {TEXT("0.5")};
  WAL_Cx.bRestrictToRecommended = false;

  FActorVariation WAL_Cy;
  WAL_Cy.Id = TEXT("cy");
  WAL_Cy.Type = EActorAttributeType::Float;
  WAL_Cy.RecommendedValues = {TEXT("0.5")};
  WAL_Cy.bRestrictToRecommended = false;

  // camera_model=lut: comma-separated R(theta) samples, uniformly spaced over
  // [0, theta_max_deg], in the units of fx (R * fx * width = pixels).
  FActorVariation WAL_Lut;
  WAL_Lut.Id = TEXT("lut");
  WAL_Lut.Type = EActorAttributeType::String;
  WAL_Lut.RecommendedValues = {TEXT("")};
  WAL_Lut.bRestrictToRecommended = false;

  FActorVariation WAL_ThetaMaxDeg;
  WAL_ThetaMaxDeg.Id = TEXT("theta_max_deg");
  WAL_ThetaMaxDeg.Type = EActorAttributeType::Float;
  WAL_ThetaMaxDeg.RecommendedValues = {TEXT("0.0")};
  WAL_ThetaMaxDeg.bRestrictToRecommended = false;

  // Side of the six cube-face render targets in pixels; 0 = max(image_size_x,
  // image_size_y). Each face carries a full scene view, so this is the GPU
  // memory knob of the sensor.
  FActorVariation WAL_FaceSize;
  WAL_FaceSize.Id = TEXT("face_size");
  WAL_FaceSize.Type = EActorAttributeType::Int;
  WAL_FaceSize.RecommendedValues = {TEXT("0")};
  WAL_FaceSize.bRestrictToRecommended = false;

  // Coefficient #1
  FActorVariation K0;
  K0.Id = TEXT("k0");
  K0.Type = EActorAttributeType::Float;
  K0.RecommendedValues = {FString::SanitizeFloat(DefaultKannalaBrandtCoefficients[0])};
  K0.bRestrictToRecommended = false;

  // Coefficient #2
  FActorVariation K1;
  K1.Id = TEXT("k1");
  K1.Type = EActorAttributeType::Float;
  K1.RecommendedValues = {FString::SanitizeFloat(DefaultKannalaBrandtCoefficients[1])};
  K1.bRestrictToRecommended = false;

  // Coefficient #3
  FActorVariation K2;
  K2.Id = TEXT("k2");
  K2.Type = EActorAttributeType::Float;
  K2.RecommendedValues = {FString::SanitizeFloat(DefaultKannalaBrandtCoefficients[2])};
  K2.bRestrictToRecommended = false;

  // Coefficient #4
  FActorVariation K3;
  K3.Id = TEXT("k3");
  K3.Type = EActorAttributeType::Float;
  K3.RecommendedValues = {FString::SanitizeFloat(DefaultKannalaBrandtCoefficients[3])};
  K3.bRestrictToRecommended = false;

  // FOV
  FActorVariation WAL_FOV;
  WAL_FOV.Id = TEXT("fov");
  WAL_FOV.Type = EActorAttributeType::Float;
  WAL_FOV.RecommendedValues = {TEXT("90.0")};
  WAL_FOV.bRestrictToRecommended = false;

  // Focal Length
  FActorVariation FocalLength;
  FocalLength.Id = TEXT("focal_length");
  FocalLength.Type = EActorAttributeType::Float;
  FocalLength.RecommendedValues = {TEXT("0.0")};
  FocalLength.bRestrictToRecommended = false;

  FActorVariation WAL_Perspective;
  WAL_Perspective.Id = TEXT("perspective");
  WAL_Perspective.Type = EActorAttributeType::Bool;
  WAL_Perspective.RecommendedValues = {TEXT("false")};
  WAL_Perspective.bRestrictToRecommended = false;

  FActorVariation Equirectangular;
  Equirectangular.Id = TEXT("equirectangular");
  Equirectangular.Type = EActorAttributeType::Bool;
  Equirectangular.RecommendedValues = {TEXT("false")};
  Equirectangular.bRestrictToRecommended = false;

  FActorVariation FOVMask;
  FOVMask.Id = TEXT("fov_mask");
  FOVMask.Type = EActorAttributeType::Bool;
  FOVMask.RecommendedValues = {TEXT("false")};
  FOVMask.bRestrictToRecommended = false;

  FActorVariation FOVFadeSize;
  FOVFadeSize.Id = TEXT("fov_fade_size");
  FOVFadeSize.Type = EActorAttributeType::Float;
  FOVFadeSize.RecommendedValues = {TEXT("0.0")};
  FOVFadeSize.bRestrictToRecommended = false;

  FActorVariation LongitudeOffset;
  LongitudeOffset.Id = TEXT("longitude_offset");
  LongitudeOffset.Type = EActorAttributeType::Float;
  LongitudeOffset.RecommendedValues = {TEXT("0.0")};
  LongitudeOffset.bRestrictToRecommended = false;

  // Resolution
  FActorVariation WAL_ResX;
  WAL_ResX.Id = TEXT("image_size_x");
  WAL_ResX.Type = EActorAttributeType::Int;
  WAL_ResX.RecommendedValues = {TEXT("800")};
  WAL_ResX.bRestrictToRecommended = false;

  FActorVariation WAL_ResY;
  WAL_ResY.Id = TEXT("image_size_y");
  WAL_ResY.Type = EActorAttributeType::Int;
  WAL_ResY.RecommendedValues = {TEXT("600")};
  WAL_ResY.bRestrictToRecommended = false;

  // Lens parameters
  FActorVariation WAL_LensCircleFalloff;
  WAL_LensCircleFalloff.Id = TEXT("lens_circle_falloff");
  WAL_LensCircleFalloff.Type = EActorAttributeType::Float;
  WAL_LensCircleFalloff.RecommendedValues = {TEXT("5.0")};
  WAL_LensCircleFalloff.bRestrictToRecommended = false;

  FActorVariation WAL_LensCircleMultiplier;
  WAL_LensCircleMultiplier.Id = TEXT("lens_circle_multiplier");
  WAL_LensCircleMultiplier.Type = EActorAttributeType::Float;
  WAL_LensCircleMultiplier.RecommendedValues = {TEXT("0.0")};
  WAL_LensCircleMultiplier.bRestrictToRecommended = false;

  FActorVariation WAL_LensK;
  WAL_LensK.Id = TEXT("lens_k");
  WAL_LensK.Type = EActorAttributeType::Float;
  WAL_LensK.RecommendedValues = {TEXT("-1.0")};
  WAL_LensK.bRestrictToRecommended = false;

  FActorVariation WAL_LensKcube;
  WAL_LensKcube.Id = TEXT("lens_kcube");
  WAL_LensKcube.Type = EActorAttributeType::Float;
  WAL_LensKcube.RecommendedValues = {TEXT("0.0")};
  WAL_LensKcube.bRestrictToRecommended = false;

  FActorVariation WAL_LensXSize;
  WAL_LensXSize.Id = TEXT("lens_x_size");
  WAL_LensXSize.Type = EActorAttributeType::Float;
  WAL_LensXSize.RecommendedValues = {TEXT("0.08")};
  WAL_LensXSize.bRestrictToRecommended = false;

  FActorVariation WAL_LensYSize;
  WAL_LensYSize.Id = TEXT("lens_y_size");
  WAL_LensYSize.Type = EActorAttributeType::Float;
  WAL_LensYSize.RecommendedValues = {TEXT("0.08")};
  WAL_LensYSize.bRestrictToRecommended = false;

  Definition.Variations.Append({
      CameraModel,
      K0, K1, K2, K3,
      WAL_Fx, WAL_Fy, WAL_Cx, WAL_Cy,
      WAL_Lut, WAL_ThetaMaxDeg, WAL_FaceSize,
      WAL_ResX,
      WAL_ResY,
      WAL_FOV,
      FocalLength,
      Equirectangular,
      FOVMask,
      FOVFadeSize,
      LongitudeOffset,
      WAL_Perspective,
      WAL_LensCircleFalloff,
      WAL_LensCircleMultiplier,
      WAL_LensK,
      WAL_LensKcube,
      WAL_LensXSize,
      WAL_LensYSize});

  if (bEnableModifyingPostProcessEffects)
  {
    FActorVariation PostProccess;
    PostProccess.Id = TEXT("enable_postprocess_effects");
    PostProccess.Type = EActorAttributeType::Bool;
    PostProccess.RecommendedValues = {TEXT("true")};
    PostProccess.bRestrictToRecommended = false;

    // post_process_profile: same camera-lens presets as the pinhole cameras
    // (Content/Carla/Config/PostProcess/<name>.json), loaded into every cube
    // face so exposure, tonemapper and grading match a pinhole sensor.
    FActorVariation WAL_PostProcessProfile;
    WAL_PostProcessProfile.Id = TEXT("post_process_profile");
    WAL_PostProcessProfile.Type = EActorAttributeType::String;
    WAL_PostProcessProfile.RecommendedValues = {TEXT("")};
    WAL_PostProcessProfile.bRestrictToRecommended = false;

    // Gamma
    FActorVariation WAL_Gamma;
    WAL_Gamma.Id = TEXT("gamma");
    WAL_Gamma.Type = EActorAttributeType::Float;
    WAL_Gamma.RecommendedValues = {TEXT("2.2")};
    WAL_Gamma.bRestrictToRecommended = false;

    // Motion Blur
    FActorVariation MBIntesity;
    MBIntesity.Id = TEXT("motion_blur_intensity");
    MBIntesity.Type = EActorAttributeType::Float;
    MBIntesity.RecommendedValues = {TEXT("0.45")};
    MBIntesity.bRestrictToRecommended = false;

    FActorVariation MBMaxDistortion;
    MBMaxDistortion.Id = TEXT("motion_blur_max_distortion");
    MBMaxDistortion.Type = EActorAttributeType::Float;
    MBMaxDistortion.RecommendedValues = {TEXT("0.35")};
    MBMaxDistortion.bRestrictToRecommended = false;

    FActorVariation MBMinObjectScreenSize;
    MBMinObjectScreenSize.Id = TEXT("motion_blur_min_object_screen_size");
    MBMinObjectScreenSize.Type = EActorAttributeType::Float;
    MBMinObjectScreenSize.RecommendedValues = {TEXT("0.1")};
    MBMinObjectScreenSize.bRestrictToRecommended = false;

    // Lens Flare
    FActorVariation LensFlareIntensity;
    LensFlareIntensity.Id = TEXT("lens_flare_intensity");
    LensFlareIntensity.Type = EActorAttributeType::Float;
    LensFlareIntensity.RecommendedValues = {TEXT("0.1")};
    LensFlareIntensity.bRestrictToRecommended = false;

    // Bloom
    FActorVariation BloomIntensity;
    BloomIntensity.Id = TEXT("bloom_intensity");
    BloomIntensity.Type = EActorAttributeType::Float;
    BloomIntensity.RecommendedValues = {TEXT("0.675")};
    BloomIntensity.bRestrictToRecommended = false;

    // Exposure
    FActorVariation ExposureMode;
    ExposureMode.Id = TEXT("exposure_mode");
    ExposureMode.Type = EActorAttributeType::String;
    ExposureMode.RecommendedValues = {TEXT("histogram"), TEXT("manual")};
    ExposureMode.bRestrictToRecommended = true;

    FActorVariation ExposureCompensation;
    ExposureCompensation.Id = TEXT("exposure_compensation");
    ExposureCompensation.Type = EActorAttributeType::Float;
    ExposureCompensation.RecommendedValues = {TEXT("0.0")};
    ExposureCompensation.bRestrictToRecommended = false;

    // The camera shutter speed in seconds.
    FActorVariation ShutterSpeed; // (1/t)
    ShutterSpeed.Id = TEXT("shutter_speed");
    ShutterSpeed.Type = EActorAttributeType::Float;
    ShutterSpeed.RecommendedValues = {TEXT("200.0")};
    ShutterSpeed.bRestrictToRecommended = false;

    // The camera sensor sensitivity.
    FActorVariation ISO; // S
    ISO.Id = TEXT("iso");
    ISO.Type = EActorAttributeType::Float;
    ISO.RecommendedValues = {TEXT("100.0")};
    ISO.bRestrictToRecommended = false;

    // Defines the size of the opening for the camera lens.
    FActorVariation Aperture; // N
    Aperture.Id = TEXT("fstop");
    Aperture.Type = EActorAttributeType::Float;
    Aperture.RecommendedValues = {TEXT("1.4")};
    Aperture.bRestrictToRecommended = false;

    FActorVariation ExposureMinBright;
    ExposureMinBright.Id = TEXT("exposure_min_bright");
    ExposureMinBright.Type = EActorAttributeType::Float;
    ExposureMinBright.RecommendedValues = {TEXT("10.0")};
    ExposureMinBright.bRestrictToRecommended = false;

    FActorVariation ExposureMaxBright;
    ExposureMaxBright.Id = TEXT("exposure_max_bright");
    ExposureMaxBright.Type = EActorAttributeType::Float;
    ExposureMaxBright.RecommendedValues = {TEXT("12.0")};
    ExposureMaxBright.bRestrictToRecommended = false;

    FActorVariation ExposureSpeedUp;
    ExposureSpeedUp.Id = TEXT("exposure_speed_up");
    ExposureSpeedUp.Type = EActorAttributeType::Float;
    ExposureSpeedUp.RecommendedValues = {TEXT("3.0")};
    ExposureSpeedUp.bRestrictToRecommended = false;

    FActorVariation ExposureSpeedDown;
    ExposureSpeedDown.Id = TEXT("exposure_speed_down");
    ExposureSpeedDown.Type = EActorAttributeType::Float;
    ExposureSpeedDown.RecommendedValues = {TEXT("1.0")};
    ExposureSpeedDown.bRestrictToRecommended = false;

    // Calibration constant for 18% Albedo.
    FActorVariation CalibrationConstant;
    CalibrationConstant.Id = TEXT("calibration_constant");
    CalibrationConstant.Type = EActorAttributeType::Float;
    CalibrationConstant.RecommendedValues = {TEXT("16.0")};
    CalibrationConstant.bRestrictToRecommended = false;

    // Distance in which the Depth of Field effect should be sharp (cm).
    FActorVariation FocalDistance;
    FocalDistance.Id = TEXT("focal_distance");
    FocalDistance.Type = EActorAttributeType::Float;
    FocalDistance.RecommendedValues = {TEXT("1000.0")};
    FocalDistance.bRestrictToRecommended = false;

    // Depth blur km for 50%
    FActorVariation DepthBlurAmount;
    DepthBlurAmount.Id = TEXT("blur_amount");
    DepthBlurAmount.Type = EActorAttributeType::Float;
    DepthBlurAmount.RecommendedValues = {TEXT("1.0")};
    DepthBlurAmount.bRestrictToRecommended = false;

    // Depth blur radius in pixels at 1920x
    FActorVariation DepthBlurRadius;
    DepthBlurRadius.Id = TEXT("blur_radius");
    DepthBlurRadius.Type = EActorAttributeType::Float;
    DepthBlurRadius.RecommendedValues = {TEXT("0.0")};
    DepthBlurRadius.bRestrictToRecommended = false;

    FActorVariation MaxAperture;
    MaxAperture.Id = TEXT("min_fstop");
    MaxAperture.Type = EActorAttributeType::Float;
    MaxAperture.RecommendedValues = {TEXT("1.2")};
    MaxAperture.bRestrictToRecommended = false;

    FActorVariation BladeCount;
    BladeCount.Id = TEXT("blade_count");
    BladeCount.Type = EActorAttributeType::Int;
    BladeCount.RecommendedValues = {TEXT("5")};
    BladeCount.bRestrictToRecommended = false;

    FActorVariation FilmSlope;
    FilmSlope.Id = TEXT("slope");
    FilmSlope.Type = EActorAttributeType::Float;
    FilmSlope.RecommendedValues = {TEXT("0.88")};
    FilmSlope.bRestrictToRecommended = false;

    FActorVariation FilmToe;
    FilmToe.Id = TEXT("toe");
    FilmToe.Type = EActorAttributeType::Float;
    FilmToe.RecommendedValues = {TEXT("0.55")};
    FilmToe.bRestrictToRecommended = false;

    FActorVariation FilmShoulder;
    FilmShoulder.Id = TEXT("shoulder");
    FilmShoulder.Type = EActorAttributeType::Float;
    FilmShoulder.RecommendedValues = {TEXT("0.26")};
    FilmShoulder.bRestrictToRecommended = false;

    FActorVariation FilmBlackClip;
    FilmBlackClip.Id = TEXT("black_clip");
    FilmBlackClip.Type = EActorAttributeType::Float;
    FilmBlackClip.RecommendedValues = {TEXT("0.0")};
    FilmBlackClip.bRestrictToRecommended = false;

    FActorVariation FilmWhiteClip;
    FilmWhiteClip.Id = TEXT("white_clip");
    FilmWhiteClip.Type = EActorAttributeType::Float;
    FilmWhiteClip.RecommendedValues = {TEXT("0.04")};
    FilmWhiteClip.bRestrictToRecommended = false;

    // Color
    FActorVariation Temperature;
    Temperature.Id = TEXT("temp");
    Temperature.Type = EActorAttributeType::Float;
    Temperature.RecommendedValues = {TEXT("6500.0")};
    Temperature.bRestrictToRecommended = false;

    FActorVariation Tint;
    Tint.Id = TEXT("tint");
    Tint.Type = EActorAttributeType::Float;
    Tint.RecommendedValues = {TEXT("0.0")};
    Tint.bRestrictToRecommended = false;

    FActorVariation ChromaticIntensity;
    ChromaticIntensity.Id = TEXT("chromatic_aberration_intensity");
    ChromaticIntensity.Type = EActorAttributeType::Float;
    ChromaticIntensity.RecommendedValues = {TEXT("0.0")};
    ChromaticIntensity.bRestrictToRecommended = false;

    FActorVariation ChromaticOffset;
    ChromaticOffset.Id = TEXT("chromatic_aberration_offset");
    ChromaticOffset.Type = EActorAttributeType::Float;
    ChromaticOffset.RecommendedValues = {TEXT("0.0")};
    ChromaticOffset.bRestrictToRecommended = false;

    Definition.Variations.Append({
      ExposureMode,
      ExposureCompensation,
      ShutterSpeed,
      ISO,
      Aperture,
      PostProccess,
      WAL_PostProcessProfile,
      WAL_Gamma,
      MBIntesity,
      MBMaxDistortion,
      LensFlareIntensity,
      BloomIntensity,
      MBMinObjectScreenSize,
      ExposureMinBright,
      ExposureMaxBright,
      ExposureSpeedUp,
      ExposureSpeedDown,
      CalibrationConstant,
      FocalDistance,
      MaxAperture,
      BladeCount,
      DepthBlurAmount,
      DepthBlurRadius,
      FilmSlope,
      FilmToe,
      FilmShoulder,
      FilmBlackClip,
      FilmWhiteClip,
      Temperature,
      Tint,
      ChromaticIntensity,
      ChromaticOffset});
  }

  AddShowOnlyVariations(Definition);

  Success = CheckActorDefinition(Definition);
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeNormalsCameraDefinition()
{
  FActorDefinition Definition;
  bool Success;
  MakeNormalsCameraDefinition(Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeNormalsCameraDefinition(bool &Success, FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("camera"), TEXT("normals"));
  AddRecommendedValuesForSensorRoleNames(Definition);
  AddVariationsForSensor(Definition);

  // FOV
  FActorVariation FOV;
  FOV.Id = TEXT("fov");
  FOV.Type = EActorAttributeType::Float;
  FOV.RecommendedValues = {TEXT("90.0")};
  FOV.bRestrictToRecommended = false;

  // Resolution
  FActorVariation ResX;
  ResX.Id = TEXT("image_size_x");
  ResX.Type = EActorAttributeType::Int;
  ResX.RecommendedValues = {TEXT("800")};
  ResX.bRestrictToRecommended = false;

  FActorVariation ResY;
  ResY.Id = TEXT("image_size_y");
  ResY.Type = EActorAttributeType::Int;
  ResY.RecommendedValues = {TEXT("600")};
  ResY.bRestrictToRecommended = false;

  // Lens parameters
  FActorVariation LensCircleFalloff;
  LensCircleFalloff.Id = TEXT("lens_circle_falloff");
  LensCircleFalloff.Type = EActorAttributeType::Float;
  LensCircleFalloff.RecommendedValues = {TEXT("5.0")};
  LensCircleFalloff.bRestrictToRecommended = false;

  FActorVariation LensCircleMultiplier;
  LensCircleMultiplier.Id = TEXT("lens_circle_multiplier");
  LensCircleMultiplier.Type = EActorAttributeType::Float;
  LensCircleMultiplier.RecommendedValues = {TEXT("0.0")};
  LensCircleMultiplier.bRestrictToRecommended = false;

  FActorVariation LensK;
  LensK.Id = TEXT("lens_k");
  LensK.Type = EActorAttributeType::Float;
  LensK.RecommendedValues = {TEXT("-1.0")};
  LensK.bRestrictToRecommended = false;

  FActorVariation LensKcube;
  LensKcube.Id = TEXT("lens_kcube");
  LensKcube.Type = EActorAttributeType::Float;
  LensKcube.RecommendedValues = {TEXT("0.0")};
  LensKcube.bRestrictToRecommended = false;

  FActorVariation LensXSize;
  LensXSize.Id = TEXT("lens_x_size");
  LensXSize.Type = EActorAttributeType::Float;
  LensXSize.RecommendedValues = {TEXT("0.08")};
  LensXSize.bRestrictToRecommended = false;

  FActorVariation LensYSize;
  LensYSize.Id = TEXT("lens_y_size");
  LensYSize.Type = EActorAttributeType::Float;
  LensYSize.RecommendedValues = {TEXT("0.08")};
  LensYSize.bRestrictToRecommended = false;

  // Per-sensor hardware ray-tracing opt-out. See MakeCameraDefinition for the
  // full rationale; the normals pipeline does not need RT, so leaving the
  // default at "true" still costs ~700 MiB-1 GiB of GPU memory until the
  // attribute is set false.
  FActorVariation UseRayTracing;
  UseRayTracing.Id = TEXT("use_ray_tracing");
  UseRayTracing.Type = EActorAttributeType::Bool;
  UseRayTracing.RecommendedValues = {TEXT("true")};
  UseRayTracing.bRestrictToRecommended = false;

  Definition.Variations.Append({ResX,
                                ResY,
                                FOV,
                                LensCircleFalloff,
                                LensCircleMultiplier,
                                LensK,
                                LensKcube,
                                LensXSize,
                                LensYSize,
                                UseRayTracing});

  Success = CheckActorDefinition(Definition);
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeRayTracedLensCameraDefinition(
    const FString &Id,
    const bool bEnableModifyingPostProcessEffects)
{
  FActorDefinition Definition;
  bool Success;
  MakeRayTracedLensCameraDefinition(Id, bEnableModifyingPostProcessEffects, Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeRayTracedLensCameraDefinition(
    const FString &Id,
    const bool bEnableModifyingPostProcessEffects,
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("camera"), Id);
  AddRecommendedValuesForSensorRoleNames(Definition);
  AddVariationsForSensor(Definition);

  // FOV
  FActorVariation FOV;
  FOV.Id = TEXT("fov");
  FOV.Type = EActorAttributeType::Float;
  FOV.RecommendedValues = {TEXT("90.0")};
  FOV.bRestrictToRecommended = false;

  // Resolution
  FActorVariation ResX;
  ResX.Id = TEXT("image_size_x");
  ResX.Type = EActorAttributeType::Int;
  ResX.RecommendedValues = {TEXT("800")};
  ResX.bRestrictToRecommended = false;

  FActorVariation ResY;
  ResY.Id = TEXT("image_size_y");
  ResY.Type = EActorAttributeType::Int;
  ResY.RecommendedValues = {TEXT("600")};
  ResY.bRestrictToRecommended = false;

  // Kept for attribute-surface parity with the other cameras, but the
  // constructor's SetUseRayTracing(true) wins regardless: the path tracer has
  // no rasterized fallback the way ASceneCaptureCamera does.
  FActorVariation UseRayTracing;
  UseRayTracing.Id = TEXT("use_ray_tracing");
  UseRayTracing.Type = EActorAttributeType::Bool;
  UseRayTracing.RecommendedValues = {TEXT("true")};
  UseRayTracing.bRestrictToRecommended = false;

  // Lens model (see Util/CameraModelUtil.h for FLensModelDescriptor).
  FActorVariation CameraModelVar;
  CameraModelVar.Id = TEXT("camera_model");
  CameraModelVar.Type = EActorAttributeType::String;
  CameraModelVar.RecommendedValues =
  {
    TEXT("perspective"),
    TEXT("stereographic"),
    TEXT("equidistant"),
    TEXT("equisolid"),
    TEXT("orthographic"),
    TEXT("kannala_brandt"),
    TEXT("brown_conrady"),
    TEXT("lut"),
    TEXT("ftheta")
  };
  CameraModelVar.bRestrictToRecommended = false;

  // Comma-separated distortion coefficients; meaning is camera_model-specific
  // (KannalaBrandt: k1..k4, BrownConrady: k1,k2,k3,p1,p2, FTheta: c0..c7 of
  // theta = sum c_i r^i with r in pixels when fx = 1/width -- the NVIDIA rig
  // pixeldist_to_angle polynomial verbatim).
  FActorVariation DistortionCoeffs;
  DistortionCoeffs.Id = TEXT("distortion_coeffs");
  DistortionCoeffs.Type = EActorAttributeType::String;
  DistortionCoeffs.RecommendedValues = {TEXT("")};
  DistortionCoeffs.bRestrictToRecommended = false;

  // Comma-separated theta->r samples for camera_model=lut. Optional.
  FActorVariation Lut;
  Lut.Id = TEXT("lut");
  Lut.Type = EActorAttributeType::String;
  Lut.RecommendedValues = {TEXT("")};
  Lut.bRestrictToRecommended = false;

  // Focal lengths, normalized per axis: fx by the image width, fy by its height.
  // 0 = derive from the fov attribute through the camera_model, with square pixels.
  FActorVariation Fx;
  Fx.Id = TEXT("fx");
  Fx.Type = EActorAttributeType::Float;
  Fx.RecommendedValues = {TEXT("0.0")};
  Fx.bRestrictToRecommended = false;

  FActorVariation Fy;
  Fy.Id = TEXT("fy");
  Fy.Type = EActorAttributeType::Float;
  Fy.RecommendedValues = {TEXT("0.0")};
  Fy.bRestrictToRecommended = false;

  FActorVariation Cx;
  Cx.Id = TEXT("cx");
  Cx.Type = EActorAttributeType::Float;
  Cx.RecommendedValues = {TEXT("0.5")};
  Cx.bRestrictToRecommended = false;

  FActorVariation Cy;
  Cy.Id = TEXT("cy");
  Cy.Type = EActorAttributeType::Float;
  Cy.RecommendedValues = {TEXT("0.5")};
  Cy.bRestrictToRecommended = false;

  // Maximum half-angle accepted by the lens, in degrees. 0 = automatic:
  // large enough that every pixel out to the frame corners receives a ray.
  FActorVariation ThetaMaxDeg;
  ThetaMaxDeg.Id = TEXT("theta_max_deg");
  ThetaMaxDeg.Type = EActorAttributeType::Float;
  ThetaMaxDeg.RecommendedValues = {TEXT("0.0")};
  ThetaMaxDeg.bRestrictToRecommended = false;

  // Depth of field. aperture_fstop=0 means pinhole (no DOF).
  FActorVariation ApertureFstop;
  ApertureFstop.Id = TEXT("aperture_fstop");
  ApertureFstop.Type = EActorAttributeType::Float;
  ApertureFstop.RecommendedValues = {TEXT("0.0")};
  ApertureFstop.bRestrictToRecommended = false;

  FActorVariation FocusDistanceM;
  FocusDistanceM.Id = TEXT("focus_distance_m");
  FocusDistanceM.Type = EActorAttributeType::Float;
  FocusDistanceM.RecommendedValues = {TEXT("1000.0")};
  FocusDistanceM.bRestrictToRecommended = false;

  // Chromatic aberration: per-channel radial scale relative to green (1.0 = none).
  FActorVariation CAShiftR;
  CAShiftR.Id = TEXT("ca_shift_r");
  CAShiftR.Type = EActorAttributeType::Float;
  CAShiftR.RecommendedValues = {TEXT("1.0")};
  CAShiftR.bRestrictToRecommended = false;

  FActorVariation CAShiftB;
  CAShiftB.Id = TEXT("ca_shift_b");
  CAShiftB.Type = EActorAttributeType::Float;
  CAShiftB.RecommendedValues = {TEXT("1.0")};
  CAShiftB.bRestrictToRecommended = false;

  // Path-tracer quality.
  FActorVariation SamplesPerPixel;
  SamplesPerPixel.Id = TEXT("samples_per_pixel");
  SamplesPerPixel.Type = EActorAttributeType::Int;
  SamplesPerPixel.RecommendedValues = {TEXT("16")};
  SamplesPerPixel.bRestrictToRecommended = false;

  FActorVariation EnableDenoiser;
  EnableDenoiser.Id = TEXT("enable_denoiser");
  EnableDenoiser.Type = EActorAttributeType::Bool;
  EnableDenoiser.RecommendedValues = {TEXT("true")};
  EnableDenoiser.bRestrictToRecommended = false;

  // Exposure. "auto" = the post_process_profile's auto exposure, its upper end
  // capped by carla.RTLens.MaxAutoExposureEV; "manual" = the physical camera of
  // the profile, deterministic frame to frame (compositing).
  // exposure_compensation (EV) adds to the profile's bias.
  FActorVariation RTExposureMode;
  RTExposureMode.Id = TEXT("exposure_mode");
  RTExposureMode.Type = EActorAttributeType::String;
  RTExposureMode.RecommendedValues = {TEXT("auto"), TEXT("manual")};
  RTExposureMode.bRestrictToRecommended = false;
  FActorVariation RTExposureCompensation;
  RTExposureCompensation.Id = TEXT("exposure_compensation");
  RTExposureCompensation.Type = EActorAttributeType::Float;
  RTExposureCompensation.RecommendedValues = {TEXT("0.0")};
  RTExposureCompensation.bRestrictToRecommended = false;

  Definition.Variations.Append({ResX,
                                ResY,
                                FOV,
                                UseRayTracing,
                                CameraModelVar,
                                DistortionCoeffs,
                                Lut,
                                Fx,
                                Fy,
                                Cx,
                                Cy,
                                ThetaMaxDeg,
                                ApertureFstop,
                                FocusDistanceM,
                                CAShiftR,
                                CAShiftB,
                                SamplesPerPixel,
                                EnableDenoiser,
                                RTExposureMode,
                                RTExposureCompensation});

  if (bEnableModifyingPostProcessEffects)
  {
    FActorVariation PostProccess;
    PostProccess.Id = TEXT("enable_postprocess_effects");
    PostProccess.Type = EActorAttributeType::Bool;
    PostProccess.RecommendedValues = {TEXT("true")};
    PostProccess.bRestrictToRecommended = false;

    FActorVariation post_process_profile;
    post_process_profile.Id = TEXT("post_process_profile");
    post_process_profile.Type = EActorAttributeType::String;
    post_process_profile.RecommendedValues = {TEXT("")};
    post_process_profile.bRestrictToRecommended = false;

    Definition.Variations.Append({PostProccess, post_process_profile});
  }

  AddShowOnlyVariations(Definition);

  Success = CheckActorDefinition(Definition);
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeIMUDefinition()
{
  FActorDefinition Definition;
  bool Success;
  MakeIMUDefinition(Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeIMUDefinition(
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("other"), TEXT("imu"));
  AddVariationsForSensor(Definition);

  // - Noise seed --------------------------------
  FActorVariation NoiseSeed;
  NoiseSeed.Id = TEXT("noise_seed");
  NoiseSeed.Type = EActorAttributeType::Int;
  NoiseSeed.RecommendedValues = {TEXT("0")};
  NoiseSeed.bRestrictToRecommended = false;

  // - Accelerometer Standard Deviation ----------
  // X Component
  FActorVariation StdDevAccelX;
  StdDevAccelX.Id = TEXT("noise_accel_stddev_x");
  StdDevAccelX.Type = EActorAttributeType::Float;
  StdDevAccelX.RecommendedValues = {TEXT("0.0")};
  StdDevAccelX.bRestrictToRecommended = false;
  // Y Component
  FActorVariation StdDevAccelY;
  StdDevAccelY.Id = TEXT("noise_accel_stddev_y");
  StdDevAccelY.Type = EActorAttributeType::Float;
  StdDevAccelY.RecommendedValues = {TEXT("0.0")};
  StdDevAccelY.bRestrictToRecommended = false;
  // Z Component
  FActorVariation StdDevAccelZ;
  StdDevAccelZ.Id = TEXT("noise_accel_stddev_z");
  StdDevAccelZ.Type = EActorAttributeType::Float;
  StdDevAccelZ.RecommendedValues = {TEXT("0.0")};
  StdDevAccelZ.bRestrictToRecommended = false;

  // - Gyroscope Standard Deviation --------------
  // X Component
  FActorVariation StdDevGyroX;
  StdDevGyroX.Id = TEXT("noise_gyro_stddev_x");
  StdDevGyroX.Type = EActorAttributeType::Float;
  StdDevGyroX.RecommendedValues = {TEXT("0.0")};
  StdDevGyroX.bRestrictToRecommended = false;
  // Y Component
  FActorVariation StdDevGyroY;
  StdDevGyroY.Id = TEXT("noise_gyro_stddev_y");
  StdDevGyroY.Type = EActorAttributeType::Float;
  StdDevGyroY.RecommendedValues = {TEXT("0.0")};
  StdDevGyroY.bRestrictToRecommended = false;
  // Z Component
  FActorVariation StdDevGyroZ;
  StdDevGyroZ.Id = TEXT("noise_gyro_stddev_z");
  StdDevGyroZ.Type = EActorAttributeType::Float;
  StdDevGyroZ.RecommendedValues = {TEXT("0.0")};
  StdDevGyroZ.bRestrictToRecommended = false;

  // - Gyroscope Bias ----------------------------
  // X Component
  FActorVariation BiasGyroX;
  BiasGyroX.Id = TEXT("noise_gyro_bias_x");
  BiasGyroX.Type = EActorAttributeType::Float;
  BiasGyroX.RecommendedValues = {TEXT("0.0")};
  BiasGyroX.bRestrictToRecommended = false;
  // Y Component
  FActorVariation BiasGyroY;
  BiasGyroY.Id = TEXT("noise_gyro_bias_y");
  BiasGyroY.Type = EActorAttributeType::Float;
  BiasGyroY.RecommendedValues = {TEXT("0.0")};
  BiasGyroY.bRestrictToRecommended = false;
  // Z Component
  FActorVariation BiasGyroZ;
  BiasGyroZ.Id = TEXT("noise_gyro_bias_z");
  BiasGyroZ.Type = EActorAttributeType::Float;
  BiasGyroZ.RecommendedValues = {TEXT("0.0")};
  BiasGyroZ.bRestrictToRecommended = false;

  Definition.Variations.Append({NoiseSeed,
                                StdDevAccelX,
                                StdDevAccelY,
                                StdDevAccelZ,
                                StdDevGyroX,
                                StdDevGyroY,
                                StdDevGyroZ,
                                BiasGyroX,
                                BiasGyroY,
                                BiasGyroZ});

  Success = CheckActorDefinition(Definition);
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeRadarDefinition()
{
  FActorDefinition Definition;
  bool Success;
  MakeRadarDefinition(Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeRadarDefinition(
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("other"), TEXT("radar"));
  AddVariationsForSensor(Definition);

  FActorVariation HorizontalFOV;
  HorizontalFOV.Id = TEXT("horizontal_fov");
  HorizontalFOV.Type = EActorAttributeType::Float;
  HorizontalFOV.RecommendedValues = {TEXT("30")};
  HorizontalFOV.bRestrictToRecommended = false;

  FActorVariation VerticalFOV;
  VerticalFOV.Id = TEXT("vertical_fov");
  VerticalFOV.Type = EActorAttributeType::Float;
  VerticalFOV.RecommendedValues = {TEXT("30")};
  VerticalFOV.bRestrictToRecommended = false;

  FActorVariation Range;
  Range.Id = TEXT("range");
  Range.Type = EActorAttributeType::Float;
  Range.RecommendedValues = {TEXT("100")};
  Range.bRestrictToRecommended = false;

  FActorVariation PointsPerSecond;
  PointsPerSecond.Id = TEXT("points_per_second");
  PointsPerSecond.Type = EActorAttributeType::Int;
  PointsPerSecond.RecommendedValues = {TEXT("1500")};
  PointsPerSecond.bRestrictToRecommended = false;

  // Noise seed
  FActorVariation NoiseSeed;
  NoiseSeed.Id = TEXT("noise_seed");
  NoiseSeed.Type = EActorAttributeType::Int;
  NoiseSeed.RecommendedValues = {TEXT("0")};
  NoiseSeed.bRestrictToRecommended = false;

  Definition.Variations.Append({HorizontalFOV,
                                VerticalFOV,
                                Range,
                                PointsPerSecond,
                                NoiseSeed});

  Success = CheckActorDefinition(Definition);
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeLidarDefinition(
    const FString &Id)
{
  FActorDefinition Definition;
  bool Success;
  MakeLidarDefinition(Id, Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeLidarDefinition(
    const FString &Id,
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("lidar"), Id);
  AddRecommendedValuesForSensorRoleNames(Definition);
  AddVariationsForSensor(Definition);
  // Number of channels.
  FActorVariation Channels;
  Channels.Id = TEXT("channels");
  Channels.Type = EActorAttributeType::Int;
  Channels.RecommendedValues = {TEXT("64")};
  // Range.
  FActorVariation Range;
  Range.Id = TEXT("range");
  Range.Type = EActorAttributeType::Float;
  Range.RecommendedValues = {TEXT("50.0")}; // 50 meters
  // Points per second.
  FActorVariation PointsPerSecond;
  PointsPerSecond.Id = TEXT("points_per_second");
  PointsPerSecond.Type = EActorAttributeType::Int;
  PointsPerSecond.RecommendedValues = {TEXT("600000")};
  // Frequency.
  FActorVariation Frequency;
  Frequency.Id = TEXT("rotation_frequency");
  Frequency.Type = EActorAttributeType::Float;
  Frequency.RecommendedValues = {TEXT("60.0")};
  // Upper FOV limit.
  FActorVariation UpperFOV;
  UpperFOV.Id = TEXT("upper_fov");
  UpperFOV.Type = EActorAttributeType::Float;
  UpperFOV.RecommendedValues = {TEXT("10.0")};
  // Lower FOV limit.
  FActorVariation LowerFOV;
  LowerFOV.Id = TEXT("lower_fov");
  LowerFOV.Type = EActorAttributeType::Float;
  LowerFOV.RecommendedValues = {TEXT("-30.0")};
  // Horizontal FOV.
  FActorVariation HorizontalFOV;
  HorizontalFOV.Id = TEXT("horizontal_fov");
  HorizontalFOV.Type = EActorAttributeType::Float;
  HorizontalFOV.RecommendedValues = {TEXT("360.0")};
  // Atmospheric Attenuation Rate.
  FActorVariation AtmospAttenRate;
  AtmospAttenRate.Id = TEXT("atmosphere_attenuation_rate");
  AtmospAttenRate.Type = EActorAttributeType::Float;
  AtmospAttenRate.RecommendedValues = {TEXT("0.004")};
  // Noise seed
  FActorVariation NoiseSeed;
  NoiseSeed.Id = TEXT("noise_seed");
  NoiseSeed.Type = EActorAttributeType::Int;
  NoiseSeed.RecommendedValues = {TEXT("0")};
  NoiseSeed.bRestrictToRecommended = false;
  // Dropoff General Rate
  FActorVariation DropOffGenRate;
  DropOffGenRate.Id = TEXT("dropoff_general_rate");
  DropOffGenRate.Type = EActorAttributeType::Float;
  DropOffGenRate.RecommendedValues = {TEXT("0.45")};
  // Dropoff intensity limit.
  FActorVariation DropOffIntensityLimit;
  DropOffIntensityLimit.Id = TEXT("dropoff_intensity_limit");
  DropOffIntensityLimit.Type = EActorAttributeType::Float;
  DropOffIntensityLimit.RecommendedValues = {TEXT("0.8")};
  // Dropoff at zero intensity.
  FActorVariation DropOffAtZeroIntensity;
  DropOffAtZeroIntensity.Id = TEXT("dropoff_zero_intensity");
  DropOffAtZeroIntensity.Type = EActorAttributeType::Float;
  DropOffAtZeroIntensity.RecommendedValues = {TEXT("0.4")};
  // Noise in lidar cloud points.
  FActorVariation StdDevLidar;
  StdDevLidar.Id = TEXT("noise_stddev");
  StdDevLidar.Type = EActorAttributeType::Float;
  StdDevLidar.RecommendedValues = {TEXT("0.0")};
  // Azimuth of the ROS 2 extended (Autoware XYZIRCAEDT) point cloud: the
  // direction it grows in, and the interval it is reported in (degrees from
  // forward). The defaults are atan2(y, x) in the ROS frame. Every lidar takes
  // them, through the shared SetLidar(); they apply where the published layout
  // has an azimuth field, which today is ray_cast's extended layout.
  FActorVariation AzimuthDirection;
  AzimuthDirection.Id = TEXT("azimuth_direction");
  AzimuthDirection.Type = EActorAttributeType::String;
  AzimuthDirection.RecommendedValues = {TEXT("counterclockwise"), TEXT("clockwise")};
  AzimuthDirection.bRestrictToRecommended = true;
  FActorVariation AzimuthRangeStart;
  AzimuthRangeStart.Id = TEXT("azimuth_range_start");
  AzimuthRangeStart.Type = EActorAttributeType::Float;
  AzimuthRangeStart.RecommendedValues = {TEXT("-180.0")};
  FActorVariation AzimuthRangeEnd;
  AzimuthRangeEnd.Id = TEXT("azimuth_range_end");
  AzimuthRangeEnd.Type = EActorAttributeType::Float;
  AzimuthRangeEnd.RecommendedValues = {TEXT("180.0")};
  // Ray engine: Chaos scene queries, or Embree on a copy of the query geometry (experimental).
  FActorVariation RayBackend;
  RayBackend.Id = TEXT("ray_backend");
  RayBackend.Type = EActorAttributeType::String;
  RayBackend.RecommendedValues = {TEXT("chaos"), TEXT("embree")};
  RayBackend.bRestrictToRecommended = true;

  // ROS 2 output like a lidar driver (full rotations, per-point times).
  FActorVariation RosFullScan;
  RosFullScan.Id = TEXT("ros_full_scan");
  RosFullScan.Type = EActorAttributeType::Bool;
  RosFullScan.RecommendedValues = {TEXT("false")};
  RosFullScan.bRestrictToRecommended = false;
  // Full scan: azimuth where a rotation starts (ROS sensor frame, degrees).
  FActorVariation RosFullScanStartAngle;
  RosFullScanStartAngle.Id = TEXT("ros_full_scan_start_angle");
  RosFullScanStartAngle.Type = EActorAttributeType::Float;
  RosFullScanStartAngle.RecommendedValues = {TEXT("180.0")};

  if (Id == "ray_cast")
  {
    Definition.Variations.Append({RosFullScan, RosFullScanStartAngle});
    Definition.Variations.Append({Channels,
                                  Range,
                                  PointsPerSecond,
                                  Frequency,
                                  UpperFOV,
                                  LowerFOV,
                                  AtmospAttenRate,
                                  NoiseSeed,
                                  DropOffGenRate,
                                  DropOffIntensityLimit,
                                  DropOffAtZeroIntensity,
                                  StdDevLidar,
                                  HorizontalFOV,
                                  AzimuthDirection,
                                  AzimuthRangeStart,
                                  AzimuthRangeEnd,
                                  RayBackend});
  }
  else if (Id == "hss_lidar")
  {
    FActorVariation HorizontalResolution;
    HorizontalResolution.Id = TEXT("horizontal_resolution");
    HorizontalResolution.Type = EActorAttributeType::Float;
    HorizontalResolution.RecommendedValues = { TEXT("0.1") };

    Channels.RecommendedValues = { TEXT("128") };
    Range.RecommendedValues = { TEXT("200") };
    Frequency.RecommendedValues = { TEXT("20") };
    UpperFOV.RecommendedValues = { TEXT("12.9") };
    LowerFOV.RecommendedValues = { TEXT("-12.5") };
    HorizontalFOV.RecommendedValues = { TEXT("120.0") };

    Definition.Variations.Append({
        Channels,
        Range,
        Frequency,
        UpperFOV,
        LowerFOV,
        AtmospAttenRate,
        NoiseSeed,
        DropOffGenRate,
        DropOffIntensityLimit,
        DropOffAtZeroIntensity,
        StdDevLidar,
        HorizontalFOV,
        HorizontalResolution,
        AzimuthDirection,
        AzimuthRangeStart,
        AzimuthRangeEnd,
        RayBackend});
  }
  else if (Id == "ray_cast_semantic")
  {
    Definition.Variations.Append({Channels,
                                  Range,
                                  PointsPerSecond,
                                  Frequency,
                                  UpperFOV,
                                  LowerFOV,
                                  HorizontalFOV,
                                  AzimuthDirection,
                                  AzimuthRangeStart,
                                  AzimuthRangeEnd,
                                  RayBackend});
  }
  else
  {
    DEBUG_ASSERT(false);
  }

  Success = CheckActorDefinition(Definition);
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeGnssDefinition()
{
  FActorDefinition Definition;
  bool Success;
  MakeGnssDefinition(Success, Definition, TEXT("gnss"));
  check(Success);
  return Definition;
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeAutowareGnssDefinition()
{
  FActorDefinition Definition;
  bool Success;
  MakeGnssDefinition(Success, Definition, TEXT("autoware_gnss"));
  check(Success);
  return Definition;
}

FActorDefinition UActorBlueprintFunctionLibrary::MakeVehicleStatusDefinition()
{
  FActorDefinition Definition;
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("other"), TEXT("vehicle_status"));
  AddVariationsForSensor(Definition);

  // Optional attribute exposed in the Python API (tier4 port).
  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("speed_units"),
      EActorAttributeType::String,
      TEXT("mps")});

  bool Success = CheckActorDefinition(Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeGnssDefinition(
    bool &Success,
    FActorDefinition &Definition,
    FString Name)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("other"), Name);
  AddVariationsForSensor(Definition);

  // - Noise seed --------------------------------
  FActorVariation NoiseSeed;
  NoiseSeed.Id = TEXT("noise_seed");
  NoiseSeed.Type = EActorAttributeType::Int;
  NoiseSeed.RecommendedValues = {TEXT("0")};
  NoiseSeed.bRestrictToRecommended = false;

  // - Latitude ----------------------------------
  FActorVariation StdDevLat;
  StdDevLat.Id = TEXT("noise_lat_stddev");
  StdDevLat.Type = EActorAttributeType::Float;
  StdDevLat.RecommendedValues = {TEXT("0.0")};
  StdDevLat.bRestrictToRecommended = false;
  FActorVariation BiasLat;
  BiasLat.Id = TEXT("noise_lat_bias");
  BiasLat.Type = EActorAttributeType::Float;
  BiasLat.RecommendedValues = {TEXT("0.0")};
  BiasLat.bRestrictToRecommended = false;

  // - Longitude ---------------------------------
  FActorVariation StdDevLong;
  StdDevLong.Id = TEXT("noise_lon_stddev");
  StdDevLong.Type = EActorAttributeType::Float;
  StdDevLong.RecommendedValues = {TEXT("0.0")};
  StdDevLong.bRestrictToRecommended = false;
  FActorVariation BiasLong;
  BiasLong.Id = TEXT("noise_lon_bias");
  BiasLong.Type = EActorAttributeType::Float;
  BiasLong.RecommendedValues = {TEXT("0.0")};
  BiasLong.bRestrictToRecommended = false;

  // - Altitude ----------------------------------
  FActorVariation StdDevAlt;
  StdDevAlt.Id = TEXT("noise_alt_stddev");
  StdDevAlt.Type = EActorAttributeType::Float;
  StdDevAlt.RecommendedValues = {TEXT("0.0")};
  StdDevAlt.bRestrictToRecommended = false;
  FActorVariation BiasAlt;
  BiasAlt.Id = TEXT("noise_alt_bias");
  BiasAlt.Type = EActorAttributeType::Float;
  BiasAlt.RecommendedValues = {TEXT("0.0")};
  BiasAlt.bRestrictToRecommended = false;

  Definition.Variations.Append({NoiseSeed,
                                StdDevLat,
                                BiasLat,
                                StdDevLong,
                                BiasLong,
                                StdDevAlt,
                                BiasAlt});

  // - Satellite model -----------------------------
  // "noise" (default) adds the noise above; "satellites" solves from traced pseudoranges (noise_seed only).
  auto MakeGnssVariation = [](const TCHAR *Id, EActorAttributeType Type, const TCHAR *Value)
  {
    FActorVariation Variation;
    Variation.Id = Id;
    Variation.Type = Type;
    Variation.RecommendedValues = {Value};
    Variation.bRestrictToRecommended = false;
    return Variation;
  };
  FActorVariation GnssModel;
  GnssModel.Id = TEXT("gnss_model");
  GnssModel.Type = EActorAttributeType::String;
  GnssModel.RecommendedValues = {TEXT("noise"), TEXT("satellites")};
  GnssModel.bRestrictToRecommended = true;
  FActorVariation NlosModel;
  NlosModel.Id = TEXT("nlos_model");
  NlosModel.Type = EActorAttributeType::String;
  NlosModel.RecommendedValues = {TEXT("reflection"), TEXT("drop")};
  NlosModel.bRestrictToRecommended = true;

  Definition.Variations.Append({
      GnssModel,
      NlosModel,
      MakeGnssVariation(TEXT("elevation_mask"), EActorAttributeType::Float, TEXT("5.0")),
      MakeGnssVariation(TEXT("pseudorange_noise_stddev"), EActorAttributeType::Float, TEXT("0.5")),
      MakeGnssVariation(TEXT("sisre_stddev"), EActorAttributeType::Float, TEXT("0.5")),
      MakeGnssVariation(TEXT("iono_residual"), EActorAttributeType::Float, TEXT("0.3")),
      MakeGnssVariation(TEXT("tropo_residual_stddev"), EActorAttributeType::Float, TEXT("0.05")),
      MakeGnssVariation(TEXT("error_correlation_time"), EActorAttributeType::Float, TEXT("600.0")),
      MakeGnssVariation(TEXT("attenuation_noise_factor"), EActorAttributeType::Float, TEXT("3.0")),
      MakeGnssVariation(TEXT("occlusion_distance"), EActorAttributeType::Float, TEXT("1000.0")),
      MakeGnssVariation(TEXT("reflection_distance"), EActorAttributeType::Float, TEXT("200.0"))});

  Success = CheckActorDefinition(Definition);
}

static FGnssSatelliteModelSettings RetrieveGnssSatelliteSettings(
    const FActorDescription &Description)
{
  using L = UActorBlueprintFunctionLibrary;
  const auto &V = Description.Variations;
  FGnssSatelliteModelSettings Settings;
  Settings.bEnabled =
      L::RetrieveActorAttributeToString("gnss_model", V, TEXT("noise")) == TEXT("satellites");
  Settings.bReflections =
      L::RetrieveActorAttributeToString("nlos_model", V, TEXT("reflection")) != TEXT("drop");
  Settings.OcclusionDistance = FMath::Max(
      1.0f, L::RetrieveActorAttributeToFloat("occlusion_distance", V, 1000.0f));
  Settings.ReflectionDistance = FMath::Max(
      0.0f, L::RetrieveActorAttributeToFloat("reflection_distance", V, 200.0f));
  auto &Receiver = Settings.Receiver;
  Receiver.elevation_mask_deg = L::RetrieveActorAttributeToFloat("elevation_mask", V, 5.0f);
  Receiver.correlation_time = L::RetrieveActorAttributeToFloat("error_correlation_time", V, 600.0f);
  Receiver.attenuation_noise_scale = FMath::Max(
      1.0f, L::RetrieveActorAttributeToFloat("attenuation_noise_factor", V, 3.0f));
  Receiver.errors.pseudorange_noise = FMath::Max(
      0.01f, L::RetrieveActorAttributeToFloat("pseudorange_noise_stddev", V, 0.5f));
  Receiver.errors.sisre = FMath::Max(0.0f, L::RetrieveActorAttributeToFloat("sisre_stddev", V, 0.5f));
  Receiver.errors.iono_residual = FMath::Max(0.0f, L::RetrieveActorAttributeToFloat("iono_residual", V, 0.3f));
  Receiver.errors.tropo_residual = FMath::Max(
      0.0f, L::RetrieveActorAttributeToFloat("tropo_residual_stddev", V, 0.05f));
  return Settings;
}

void UActorBlueprintFunctionLibrary::MakeVehicleDefinition(
    const FVehicleParameters &Parameters,
    bool &Success,
    FActorDefinition &Definition)
{
  /// @todo We need to validate here the params.
  FillIdAndTags(Definition, TEXT("vehicle"), Parameters.Make, Parameters.Model);
  AddRecommendedValuesForActorRoleName(Definition,
                                       {TEXT("autopilot"), TEXT("scenario"), TEXT("ego_vehicle")});
  // Resolve the soft class at definition time. The catalog stores
  // TSoftClassPtr so JSON parsing does not force-load; the UClass is needed
  // here to hand the dispatcher a concrete spawn target.
  Definition.Class = Parameters.Class.LoadSynchronous();

  if (Parameters.RecommendedColors.Num() > 0)
  {
    FActorVariation Colors;
    Colors.Id = TEXT("color");
    Colors.Type = EActorAttributeType::RGBColor;
    Colors.bRestrictToRecommended = false;
    for (auto &Color : Parameters.RecommendedColors)
    {
      Colors.RecommendedValues.Emplace(ColorToFString(Color));
    }
    Definition.Variations.Emplace(Colors);
  }

  if (Parameters.SupportedDrivers.Num() > 0)
  {
    FActorVariation Drivers;
    Drivers.Id = TEXT("driver_id");
    Drivers.Type = EActorAttributeType::Int;
    Drivers.bRestrictToRecommended = true;
    for (auto &Id : Parameters.SupportedDrivers)
    {
      Drivers.RecommendedValues.Emplace(FString::FromInt(Id));
    }
    Definition.Variations.Emplace(Drivers);
  }

  FActorVariation StickyControl;
  StickyControl.Id = TEXT("sticky_control");
  StickyControl.Type = EActorAttributeType::Bool;
  StickyControl.bRestrictToRecommended = false;
  StickyControl.RecommendedValues.Emplace(TEXT("true"));
  Definition.Variations.Emplace(StickyControl);

  FActorVariation TerramechanicsAttribute;
  TerramechanicsAttribute.Id = TEXT("terramechanics");
  TerramechanicsAttribute.Type = EActorAttributeType::Bool;
  TerramechanicsAttribute.bRestrictToRecommended = false;
  TerramechanicsAttribute.RecommendedValues.Emplace(TEXT("false"));
  Definition.Variations.Emplace(TerramechanicsAttribute);

  // Opt-in to the ROS 2 Ackermann control topic. When true the vehicle subscribes to
  // the Ackermann control command instead of the direct VehicleControl command; the two
  // are mutually exclusive so they cannot fight over the actor frame to frame.
  FActorVariation ROS2AckermannControl;
  ROS2AckermannControl.Id = TEXT("ros2_ackermann_control");
  ROS2AckermannControl.Type = EActorAttributeType::Bool;
  ROS2AckermannControl.bRestrictToRecommended = false;
  ROS2AckermannControl.RecommendedValues.Emplace(TEXT("false"));
  Definition.Variations.Emplace(ROS2AckermannControl);

  // ROS2: opt-in flag wiring the Autoware /control/command/* + /vehicle/engage
  // subscribers instead of the direct or Ackermann control topic (tier4 port).
  FActorVariation ROS2AutowareControl;
  ROS2AutowareControl.Id = TEXT("ros2_autoware_control");
  ROS2AutowareControl.Type = EActorAttributeType::Bool;
  ROS2AutowareControl.bRestrictToRecommended = false;
  ROS2AutowareControl.RecommendedValues.Emplace(TEXT("false"));
  Definition.Variations.Emplace(ROS2AutowareControl);

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("object_type"),
      EActorAttributeType::String,
      Parameters.ObjectType});

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("base_type"),
      EActorAttributeType::String,
      Parameters.BaseType});
  Success = CheckActorDefinition(Definition);

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("special_type"),
      EActorAttributeType::String,
      Parameters.SpecialType});
  Success = CheckActorDefinition(Definition);

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("number_of_wheels"),
      EActorAttributeType::Int,
      FString::FromInt(Parameters.NumberOfWheels)});
  Success = CheckActorDefinition(Definition);

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("generation"),
      EActorAttributeType::Int,
      FString::FromInt(Parameters.Generation)});
  Success = CheckActorDefinition(Definition);

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("has_dynamic_doors"),
      EActorAttributeType::Bool,
      Parameters.HasDynamicDoors ? TEXT("true") : TEXT("false")});
  Success = CheckActorDefinition(Definition);

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("has_lights"),
      EActorAttributeType::Bool,
      Parameters.HasLights ? TEXT("true") : TEXT("false")});
  Success = CheckActorDefinition(Definition);
}

template <typename T, typename Functor>
static void FillActorDefinitionArray(
    const TArray<T> &ParameterArray,
    TArray<FActorDefinition> &Definitions,
    Functor Maker)
{
  for (auto &Item : ParameterArray)
  {
    FActorDefinition Definition;
    bool Success = false;
    Maker(Item, Success, Definition);
    if (Success)
    {
      Definitions.Emplace(std::move(Definition));
    }
  }
}

void UActorBlueprintFunctionLibrary::MakeVehicleDefinitions(
    const TArray<FVehicleParameters> &ParameterArray,
    TArray<FActorDefinition> &Definitions)
{
  FillActorDefinitionArray(ParameterArray, Definitions, &MakeVehicleDefinition);
}

void UActorBlueprintFunctionLibrary::MakePedestrianDefinition(
    const FPedestrianParameters &Parameters,
    bool &Success,
    FActorDefinition &Definition)
{
  /// @todo We need to validate here the params.
  FillIdAndTags(Definition, TEXT("walker"), TEXT("pedestrian"), Parameters.Id);
  AddRecommendedValuesForActorRoleName(Definition, {TEXT("pedestrian")});
  // Resolve the soft class at definition time (see MakeVehicleDefinition).
  Definition.Class = Parameters.Class.LoadSynchronous();

  auto GetGender = [](EPedestrianGender Value)
  {
    switch (Value)
    {
    case EPedestrianGender::Female:
      return TEXT("female");
    case EPedestrianGender::Male:
      return TEXT("male");
    default:
      return TEXT("other");
    }
  };

  auto GetAge = [](EPedestrianAge Value)
  {
    switch (Value)
    {
    case EPedestrianAge::Child:
      return TEXT("child");
    case EPedestrianAge::Teenager:
      return TEXT("teenager");
    case EPedestrianAge::Elderly:
      return TEXT("elderly");
    default:
      return TEXT("adult");
    }
  };

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("gender"),
      EActorAttributeType::String,
      GetGender(Parameters.Gender)});

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("generation"),
      EActorAttributeType::Int,
      FString::FromInt(Parameters.Generation)});

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("age"),
      EActorAttributeType::String,
      GetAge(Parameters.Age)});

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("can_use_wheelchair"),
      EActorAttributeType::Bool,
      Parameters.bCanUseWheelChair ? TEXT("true") : TEXT("false")});

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("special_type"),
      EActorAttributeType::String,
      Parameters.SpecialType});

  if (Parameters.Speed.Num() > 0)
  {
    FActorVariation Speed;
    Speed.Id = TEXT("speed");
    Speed.Type = EActorAttributeType::Float;
    for (auto &Value : Parameters.Speed)
    {
      Speed.RecommendedValues.Emplace(FString::SanitizeFloat(Value));
    }
    Speed.bRestrictToRecommended = false;
    Definition.Variations.Emplace(Speed);
  }

  FActorVariation IsInvincible;
  IsInvincible.Id = TEXT("is_invincible");
  IsInvincible.Type = EActorAttributeType::Bool;
  IsInvincible.RecommendedValues = {TEXT("true")};
  IsInvincible.bRestrictToRecommended = false;
  Definition.Variations.Emplace(IsInvincible);

  FActorVariation WheelChairVariation;
  WheelChairVariation.Id = TEXT("use_wheelchair");
  WheelChairVariation.Type = EActorAttributeType::Bool;
  if (Parameters.bCanUseWheelChair)
  {
    WheelChairVariation.RecommendedValues = {TEXT("false"), TEXT("true")};
  }
  else
  {
    WheelChairVariation.RecommendedValues = {TEXT("false")};
  }
  WheelChairVariation.bRestrictToRecommended = true;
  Definition.Variations.Emplace(WheelChairVariation);

  Success = CheckActorDefinition(Definition);
}

void UActorBlueprintFunctionLibrary::MakePedestrianDefinitions(
    const TArray<FPedestrianParameters> &ParameterArray,
    TArray<FActorDefinition> &Definitions)
{
  FillActorDefinitionArray(ParameterArray, Definitions, &MakePedestrianDefinition);
}

void UActorBlueprintFunctionLibrary::MakeTriggerDefinitions(
    const TArray<FString> &ParameterArray,
    TArray<FActorDefinition> &Definitions)
{
  FillActorDefinitionArray(ParameterArray, Definitions, &MakeTriggerDefinition);
}

void UActorBlueprintFunctionLibrary::MakeTriggerDefinition(
    const FString &Id,
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("static"), TEXT("trigger"), Id);
  AddVariationsForTrigger(Definition);
  Success = CheckActorDefinition(Definition);
  check(Success);
}

void UActorBlueprintFunctionLibrary::MakePropDefinition(
    const FPropParameters &Parameters,
    bool &Success,
    FActorDefinition &Definition)
{
  /// @todo We need to validate here the params.
  FillIdAndTags(Definition, TEXT("static"), TEXT("prop"), Parameters.Name);
  AddRecommendedValuesForActorRoleName(Definition, {TEXT("prop")});

  Definition.Class = AStaticMeshActor::StaticClass();
  if (!Parameters.Mesh.IsNull())
  {
    Definition.Variations.Emplace(FActorVariation{
        TEXT("mesh_path"),
        EActorAttributeType::String,
        {Parameters.Mesh.ToSoftObjectPath().ToString()},
        false});
  }

  auto GetSize = [](EPropSize Value)
  {
    switch (Value)
    {
    case EPropSize::Tiny:
      return TEXT("tiny");
    case EPropSize::Small:
      return TEXT("small");
    case EPropSize::Medium:
      return TEXT("medium");
    case EPropSize::Big:
      return TEXT("big");
    case EPropSize::Huge:
      return TEXT("huge");
    default:
      return TEXT("unknown");
    }
  };

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("size"),
      EActorAttributeType::String,
      GetSize(Parameters.Size)});

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("base_type"),
      EActorAttributeType::String,
      Parameters.BaseType});

  Definition.Attributes.Emplace(FActorAttribute{
      TEXT("subtype"),
      EActorAttributeType::String,
      Parameters.SubType});

  Success = CheckActorDefinition(Definition);
}

void UActorBlueprintFunctionLibrary::MakePropDefinitions(
    const TArray<FPropParameters> &ParameterArray,
    TArray<FActorDefinition> &Definitions)
{
  FillActorDefinitionArray(ParameterArray, Definitions, &MakePropDefinition);
}

void UActorBlueprintFunctionLibrary::MakeBlueprintDefinition(
    const FBlueprintParameters &Parameters,
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("blueprint"), Parameters.Name);
  AddRecommendedValuesForActorRoleName(Definition, {TEXT("blueprint")});

  // The catalog stores the blueprint's class path; an asset path is accepted
  // too by appending the generated-class suffix (see MakeVehicleDefinition).
  FString ClassPath = Parameters.Path;
  if (!ClassPath.IsEmpty() && !ClassPath.EndsWith(TEXT("_C")))
  {
    ClassPath += TEXT("_C");
  }
  Definition.Class = LoadClass<AActor>(nullptr, *ClassPath);

  // Definition.Attributes.Emplace(FActorAttribute{
  //   EActorAttributeType::String,
  //   Parameters.ObjectType});

  Success = CheckActorDefinition(Definition);
}

void UActorBlueprintFunctionLibrary::MakeBlueprintDefinitions(
    const TArray<FBlueprintParameters> &ParameterArray,
    TArray<FActorDefinition> &Definitions)
{
  FillActorDefinitionArray(ParameterArray, Definitions, &MakeBlueprintDefinition);
}

void UActorBlueprintFunctionLibrary::MakeObstacleDetectorDefinitions(
    const FString &Type,
    const FString &Id,
    FActorDefinition &Definition)
{
  Definition = MakeGenericSensorDefinition(TEXT("other"), TEXT("obstacle"));
  AddVariationsForSensor(Definition);
  // Distance.
  FActorVariation distance;
  distance.Id = TEXT("distance");
  distance.Type = EActorAttributeType::Float;
  distance.RecommendedValues = {TEXT("5.0")};
  distance.bRestrictToRecommended = false;
  // HitRadius.
  FActorVariation hitradius;
  hitradius.Id = TEXT("hit_radius");
  hitradius.Type = EActorAttributeType::Float;
  hitradius.RecommendedValues = {TEXT("0.5")};
  hitradius.bRestrictToRecommended = false;
  // Only Dynamics
  FActorVariation onlydynamics;
  onlydynamics.Id = TEXT("only_dynamics");
  onlydynamics.Type = EActorAttributeType::Bool;
  onlydynamics.RecommendedValues = {TEXT("false")};
  onlydynamics.bRestrictToRecommended = false;
  // Debug Line Trace
  FActorVariation debuglinetrace;
  debuglinetrace.Id = TEXT("debug_linetrace");
  debuglinetrace.Type = EActorAttributeType::Bool;
  debuglinetrace.RecommendedValues = {TEXT("false")};
  debuglinetrace.bRestrictToRecommended = false;

  Definition.Variations.Append({distance,
                                hitradius,
                                onlydynamics,
                                debuglinetrace});
}
/// ============================================================================
/// -- Helpers to retrieve attribute values ------------------------------------
/// ============================================================================

bool UActorBlueprintFunctionLibrary::ActorAttributeToBool(
    const FActorAttribute &ActorAttribute,
    bool Default)
{
  if (ActorAttribute.Type != EActorAttributeType::Bool)
  {
    UE_LOG(LogCarla, Error, TEXT("ActorAttribute '%s' is not a bool"), *ActorAttribute.Id);
    return Default;
  }
  return ActorAttribute.Value.ToBool();
}

int32 UActorBlueprintFunctionLibrary::ActorAttributeToInt(
    const FActorAttribute &ActorAttribute,
    int32 Default)
{
  if (ActorAttribute.Type != EActorAttributeType::Int)
  {
    UE_LOG(LogCarla, Error, TEXT("ActorAttribute '%s' is not an int"), *ActorAttribute.Id);
    return Default;
  }
  return FCString::Atoi(*ActorAttribute.Value);
}

float UActorBlueprintFunctionLibrary::ActorAttributeToFloat(
    const FActorAttribute &ActorAttribute,
    float Default)
{
  if (ActorAttribute.Type != EActorAttributeType::Float)
  {
    UE_LOG(LogCarla, Error, TEXT("ActorAttribute '%s' is not a float"), *ActorAttribute.Id);
    return Default;
  }
  return FCString::Atof(*ActorAttribute.Value);
}

FString UActorBlueprintFunctionLibrary::ActorAttributeToString(
    const FActorAttribute &ActorAttribute,
    const FString &Default)
{
  if (ActorAttribute.Type != EActorAttributeType::String)
  {
    UE_LOG(LogCarla, Error, TEXT("ActorAttribute '%s' is not a string"), *ActorAttribute.Id);
    return Default;
  }
  return ActorAttribute.Value;
}

FColor UActorBlueprintFunctionLibrary::ActorAttributeToColor(
    const FActorAttribute &ActorAttribute,
    const FColor &Default)
{
  if (ActorAttribute.Type != EActorAttributeType::RGBColor)
  {
    UE_LOG(LogCarla, Error, TEXT("ActorAttribute '%s' is not a color"), *ActorAttribute.Id);
    return Default;
  }
  TArray<FString> Channels;
  ActorAttribute.Value.ParseIntoArray(Channels, TEXT(","), false);
  if (Channels.Num() != 3)
  {
    UE_LOG(LogCarla,
           Error,
           TEXT("ActorAttribute '%s': invalid color '%s'"),
           *ActorAttribute.Id,
           *ActorAttribute.Value);
    return Default;
  }
  TArray<uint8> Colors;
  for (auto &Str : Channels)
  {
    auto Val = FCString::Atoi(*Str);
    if ((Val < 0) || (Val > std::numeric_limits<uint8>::max()))
    {
      UE_LOG(LogCarla,
             Error,
             TEXT("ActorAttribute '%s': invalid color '%s'"),
             *ActorAttribute.Id,
             *ActorAttribute.Value);
      return Default;
    }
    Colors.Add(Val);
  }
  FColor Color;
  Color.R = Colors[0u];
  Color.G = Colors[1u];
  Color.B = Colors[2u];
  Color.A = 255u;
  return Color;
}

FVector UActorBlueprintFunctionLibrary::ActorAttributeToVector(
    const FActorAttribute &ActorAttribute,
    const FVector &Default)
{
  if (ActorAttribute.Type != EActorAttributeType::Vector)
  {
    UE_LOG(LogCarla, Error, TEXT("ActorAttribute '%s' is not a vector"), *ActorAttribute.Id);
    return Default;
  }
  TArray<FString> Values;
  ActorAttribute.Value.ParseIntoArray(Values, TEXT(","), false);
  if (Values.Num() != 3)
  {
    UE_LOG(LogCarla,
           Error,
           TEXT("ActorAttribute '%s': invalid vector '%s' must contain 3 values separated with comma"),
           *ActorAttribute.Id,
           *ActorAttribute.Value);
    return Default;
  }

  FVector NewVector;
  NewVector.X = FCString::Atof(*(Values[0]));
  NewVector.Y = FCString::Atof(*(Values[1]));
  NewVector.Z = FCString::Atof(*(Values[2]));
  return NewVector;
}

bool UActorBlueprintFunctionLibrary::RetrieveActorAttributeToBool(
    const FString &Id,
    const TMap<FString, FActorAttribute> &Attributes,
    bool Default)
{
  return Attributes.Contains(Id) ? ActorAttributeToBool(Attributes[Id], Default) : Default;
}

int32 UActorBlueprintFunctionLibrary::RetrieveActorAttributeToInt(
    const FString &Id,
    const TMap<FString, FActorAttribute> &Attributes,
    int32 Default)
{
  return Attributes.Contains(Id) ? ActorAttributeToInt(Attributes[Id], Default) : Default;
}

float UActorBlueprintFunctionLibrary::RetrieveActorAttributeToFloat(
    const FString &Id,
    const TMap<FString, FActorAttribute> &Attributes,
    float Default)
{
  return Attributes.Contains(Id) ? ActorAttributeToFloat(Attributes[Id], Default) : Default;
}

FString UActorBlueprintFunctionLibrary::RetrieveActorAttributeToString(
    const FString &Id,
    const TMap<FString, FActorAttribute> &Attributes,
    const FString &Default)
{
  return Attributes.Contains(Id) ? ActorAttributeToString(Attributes[Id], Default) : Default;
}

FColor UActorBlueprintFunctionLibrary::RetrieveActorAttributeToColor(
    const FString &Id,
    const TMap<FString, FActorAttribute> &Attributes,
    const FColor &Default)
{
  return Attributes.Contains(Id) ? ActorAttributeToColor(Attributes[Id], Default) : Default;
}

FVector UActorBlueprintFunctionLibrary::RetrieveActorAttributeToVector(
    const FString &Id,
    const TMap<FString, FActorAttribute> &Attributes,
    const FVector &Default)
{
  return Attributes.Contains(Id) ? ActorAttributeToVector(Attributes[Id], Default) : Default;
}

/// ============================================================================
/// -- Helpers to set Actors ---------------------------------------------------
/// ============================================================================

// Here we do different checks when we are in editor because we don't want the
// editor crashing while people are testing new actor definitions.
#if WITH_EDITOR
#define CARLA_ABFL_CHECK_ACTOR(ActorPtr)                      \
  if (!IsValid(ActorPtr))                                     \
  {                                                           \
    UE_LOG(LogCarla, Error, TEXT("Cannot set empty actor!")); \
    return;                                                   \
  }
#else
#define CARLA_ABFL_CHECK_ACTOR(ActorPtr) \
  IsValid(ActorPtr);
#endif // WITH_EDITOR

void UActorBlueprintFunctionLibrary::SetCamera(
    const FActorDescription &Description,
    ASceneCaptureSensor *Camera)
{
  CARLA_ABFL_CHECK_ACTOR(Camera);
  Camera->SetImageSize(
      RetrieveActorAttributeToInt("image_size_x", Description.Variations, 800),
      RetrieveActorAttributeToInt("image_size_y", Description.Variations, 600));
  Camera->SetFOVAngle(
      RetrieveActorAttributeToFloat("fov", Description.Variations, 90.0f));
  if (Description.Variations.Contains("use_ray_tracing"))
  {
    Camera->SetUseRayTracing(
        ActorAttributeToBool(
            Description.Variations["use_ray_tracing"],
            true));
  }
  if (Description.Variations.Contains("enable_dlss"))
  {
    Camera->SetDLSSUpscale(
        ActorAttributeToBool(Description.Variations["enable_dlss"], false),
        RetrieveActorAttributeToFloat("dlss_screen_percentage", Description.Variations, 50.0f));
  }
  if (Description.Variations.Contains("enable_postprocess_effects"))
  {
    Camera->EnablePostProcessingEffects(
        ActorAttributeToBool(
            Description.Variations["enable_postprocess_effects"],
            true));

    FString PostProcessProfileName = RetrieveActorAttributeToString(
        "post_process_profile",
        Description.Variations,
        TEXT(""));

    // Post-process profiles are camera presets (AutomotiveHDR, GoPro, ...),
    // not per-map looks. Empty or "Default" means no preference: the sensor
    // default (carla.PostProcess.Profile).
    PostProcessProfileName = UPostProcessJsonUtils::ResolveProfileName(PostProcessProfileName);

    UPostProcessJsonUtils::LoadAllPostProcessFromJsonToSceneCapture(
        Camera->GetCaptureComponent(),
        PostProcessProfileName);
  }
  SetShowOnlyFromDescription(Description, Camera);
}

void UActorBlueprintFunctionLibrary::SetCamera(
    const FActorDescription &Description,
    AShaderBasedSensor *Camera)
{
  CARLA_ABFL_CHECK_ACTOR(Camera);
  Camera->SetFloatShaderParameter(0, TEXT("CircleFalloff_NState"),
                                  RetrieveActorAttributeToFloat("lens_circle_falloff", Description.Variations, 5.0f));
  Camera->SetFloatShaderParameter(0, TEXT("CircleMultiplier_NState"),
                                  RetrieveActorAttributeToFloat("lens_circle_multiplier", Description.Variations, 0.0f));
  Camera->SetFloatShaderParameter(0, TEXT("K_NState"),
                                  RetrieveActorAttributeToFloat("lens_k", Description.Variations, -1.0f));
  Camera->SetFloatShaderParameter(0, TEXT("kcube"),
                                  RetrieveActorAttributeToFloat("lens_kcube", Description.Variations, 0.0f));
  Camera->SetFloatShaderParameter(0, TEXT("XSize_NState"),
                                  RetrieveActorAttributeToFloat("lens_x_size", Description.Variations, 0.08f));
  Camera->SetFloatShaderParameter(0, TEXT("YSize_NState"),
                                  RetrieveActorAttributeToFloat("lens_y_size", Description.Variations, 0.08f));
}

void UActorBlueprintFunctionLibrary::SetCamera(
    const FActorDescription &Desc,
    ASceneCaptureSensor_WideAngleLens *Camera)
{
  CARLA_ABFL_CHECK_ACTOR(Camera);

  const auto &Variations = Desc.Variations;

  auto CameraModelName = RetrieveActorAttributeToString(
      "camera_model", Variations, "perspective");

  // rt_lens spells it with an underscore; accept both.
  if (CameraModelName == TEXT("kannala_brandt"))
    CameraModelName = TEXT("kannala-brandt");

  static const FString Lookup[] =
  {
    TEXT("perspective"),
    TEXT("stereographic"),
    TEXT("equidistant"),
    TEXT("equisolid"),
    TEXT("orthographic"),
    TEXT("kannala-brandt"),
    TEXT("brown_conrady"),
    TEXT("lut"),
    TEXT("ftheta")
  };

  using I = std::underlying_type_t<ECameraModel>;

  static_assert(
      sizeof(Lookup) / sizeof(Lookup[0]) == (I)ECameraModel::MaxEnum,
      "CameraModel string lookup size mismatch.");

  I CameraModelID = 0;

  while (CameraModelID < (I)ECameraModel::MaxEnum && CameraModelName != Lookup[CameraModelID])
    ++CameraModelID;

  auto CameraModel =
      CameraModelID != (I)ECameraModel::MaxEnum ?
      (ECameraModel)CameraModelID :
      ECameraModel::Default;
  if (CameraModel == ECameraModel::FTheta)
  {
    // The cube-map family is deprecated and has no f-theta resampler; use sensor.camera.rt_lens.
    UE_LOG(LogCarla, Warning, TEXT("camera_model=ftheta is only supported by sensor.camera.rt_lens; rendering perspective."));
    CameraModel = ECameraModel::Default;
  }

  Camera->SetImageSize(
      RetrieveActorAttributeToInt("image_size_x", Variations, 800),
      RetrieveActorAttributeToInt("image_size_y", Variations, 600));

  Camera->SetFaceSize(RetrieveActorAttributeToInt("face_size", Variations, 0));

  Camera->SetCameraModel(CameraModel);

  if (CameraModel == ECameraModel::KannalaBrandt)
  {
    const float Coefficients[] =
    {
      RetrieveActorAttributeToFloat("k0", Variations, 0.08309221636708493f),
      RetrieveActorAttributeToFloat("k1", Variations, 0.01112126630599195f),
      RetrieveActorAttributeToFloat("k2", Variations, 0.008587261043925865f),
      RetrieveActorAttributeToFloat("k3", Variations, 0.0008542188930970716f)
    };

    Camera->SetCameraCoefficients(
        TArrayView<const float>(Coefficients, 4));
  }

  // Explicit calibration (shared attribute set with sensor.camera.rt_lens).
  {
    float Fx = RetrieveActorAttributeToFloat("fx", Variations, 0.0f);
    const float Fy = RetrieveActorAttributeToFloat("fy", Variations, 0.0f);
    const float Cx = RetrieveActorAttributeToFloat("cx", Variations, 0.5f);
    const float Cy = RetrieveActorAttributeToFloat("cy", Variations, 0.5f);

    if (CameraModel == ECameraModel::LUT1D)
    {
      TArray<float> Samples;
      {
        TArray<FString> Parts;
        RetrieveActorAttributeToString("lut", Variations, TEXT(""))
            .ParseIntoArray(Parts, TEXT(","), true);
        Samples.Reserve(Parts.Num());
        for (const auto &Part : Parts)
          Samples.Add(FCString::Atof(*Part));
      }
      const float ThetaMaxDeg = RetrieveActorAttributeToFloat("theta_max_deg", Variations, 0.0f);
      if (Samples.Num() < 2 || ThetaMaxDeg <= 0.0f)
      {
        UE_LOG(LogCarla, Warning,
            TEXT("%s: camera_model=lut needs a 'lut' with at least two samples and theta_max_deg > 0 (got %d samples, %.2f deg)."),
            *Camera->GetName(), Samples.Num(), ThetaMaxDeg);
      }
      if (Fx <= 0.0f)
      {
        UE_LOG(LogCarla, Warning,
            TEXT("%s: camera_model=lut needs an explicit fx; using fx=1 (lut samples in units of the image width)."),
            *Camera->GetName());
        Fx = 1.0f;
      }
      Camera->SetLensLUT(Samples, FMath::DegreesToRadians(ThetaMaxDeg));
    }

    Camera->SetLensIntrinsics(Fx, Fy, Cx, Cy);
  }

  const auto FOV = RetrieveActorAttributeToFloat("fov", Variations, 90.0f);
  const auto FocalLength = RetrieveActorAttributeToFloat("focal_length", Variations, 0.0f);

  if (FOV != 0.0f)
    Camera->SetFOVAngle(FOV);

  if (FocalLength != 0.0f)
    Camera->SetFocalLength(FocalLength);

  Camera->SetRenderPerspective(RetrieveActorAttributeToBool("perspective", Variations, false));
  Camera->SetRenderEquirectangular(RetrieveActorAttributeToBool("equirectangular", Variations, false));
  Camera->SetFOVMaskEnable(RetrieveActorAttributeToBool("fov_mask", Variations, false));

  if (Camera->GetRenderEquirectangular())
    Camera->SetRenderEquirectangularLongitudeOffset(
        RetrieveActorAttributeToFloat("longitude_offset", Variations, 0.0f));

  if (Camera->GetFOVMaskEnable())
    Camera->SetFOVFadeSize(RetrieveActorAttributeToFloat("fov_fade_size", Variations, 0.0f));

  // Apply the post-processing attributes only when advertised (the RGB
  // fisheye camera adds them); leaving them untouched preserves the
  // post-processing state each derived sensor sets in its constructor.
  if (Variations.Contains("enable_postprocess_effects"))
  {
    Camera->EnablePostProcessingEffects(
        ActorAttributeToBool(Variations["enable_postprocess_effects"], true));

    // Load the same lens preset as the pinhole cameras into every cube face.
    // Without it the faces keep the constructor's bare manual exposure at
    // Unreal's default ISO / shutter / f-stop, which saturates under CARLA's
    // photometric sun as soon as r.EyeAdaptation.MethodOverride forces manual.
    FString PostProcessProfileName = RetrieveActorAttributeToString(
        "post_process_profile", Variations, TEXT(""));
    PostProcessProfileName = UPostProcessJsonUtils::ResolveProfileName(PostProcessProfileName);
    for (auto *Face : Camera->GetCaptureComponents2D())
      UPostProcessJsonUtils::LoadAllPostProcessFromJsonToSceneCapture(
          Face, PostProcessProfileName);
  }

  if (Variations.Contains("gamma"))
    Camera->SetTargetGamma(
        RetrieveActorAttributeToFloat("gamma", Variations, 2.2f));

  SetShowOnlyFromDescription(Desc, Camera);
}

void UActorBlueprintFunctionLibrary::SetCamera(
    const FActorDescription &Description,
    AShaderBasedSensor_WideAngleLens *Camera)
{
  CARLA_ABFL_CHECK_ACTOR(Camera);
  Camera->SetFloatShaderParameter(0, TEXT("CircleFalloff_NState"),
      RetrieveActorAttributeToFloat("lens_circle_falloff", Description.Variations, 5.0f));
  Camera->SetFloatShaderParameter(0, TEXT("CircleMultiplier_NState"),
      RetrieveActorAttributeToFloat("lens_circle_multiplier", Description.Variations, 0.0f));
  Camera->SetFloatShaderParameter(0, TEXT("K_NState"),
      RetrieveActorAttributeToFloat("lens_k", Description.Variations, -1.0f));
  Camera->SetFloatShaderParameter(0, TEXT("kcube"),
      RetrieveActorAttributeToFloat("lens_kcube", Description.Variations, 0.0f));
  Camera->SetFloatShaderParameter(0, TEXT("XSize_NState"),
      RetrieveActorAttributeToFloat("lens_x_size", Description.Variations, 0.08f));
  Camera->SetFloatShaderParameter(0, TEXT("YSize_NState"),
      RetrieveActorAttributeToFloat("lens_y_size", Description.Variations, 0.08f));
}

void UActorBlueprintFunctionLibrary::SetLidar(
    const FActorDescription &Description,
    FLidarDescription &Lidar)
{
  constexpr float TO_CENTIMETERS = 1e2;
  Lidar.Channels =
      RetrieveActorAttributeToInt("channels", Description.Variations, Lidar.Channels);
  Lidar.Range =
      RetrieveActorAttributeToFloat("range", Description.Variations, 10.0f) * TO_CENTIMETERS;
  Lidar.PointsPerSecond =
      RetrieveActorAttributeToInt("points_per_second", Description.Variations, Lidar.PointsPerSecond);
  Lidar.RotationFrequency =
      RetrieveActorAttributeToFloat("rotation_frequency", Description.Variations, Lidar.RotationFrequency);
  Lidar.UpperFovLimit =
      RetrieveActorAttributeToFloat("upper_fov", Description.Variations, Lidar.UpperFovLimit);
  Lidar.LowerFovLimit =
      RetrieveActorAttributeToFloat("lower_fov", Description.Variations, Lidar.LowerFovLimit);
  Lidar.HorizontalFov =
      RetrieveActorAttributeToFloat("horizontal_fov", Description.Variations, Lidar.HorizontalFov);
  Lidar.AtmospAttenRate =
      RetrieveActorAttributeToFloat("atmosphere_attenuation_rate", Description.Variations, Lidar.AtmospAttenRate);
  Lidar.RandomSeed =
      RetrieveActorAttributeToInt("noise_seed", Description.Variations, Lidar.RandomSeed);
  Lidar.DropOffGenRate =
      RetrieveActorAttributeToFloat("dropoff_general_rate", Description.Variations, Lidar.DropOffGenRate);
  Lidar.DropOffIntensityLimit =
      RetrieveActorAttributeToFloat("dropoff_intensity_limit", Description.Variations, Lidar.DropOffIntensityLimit);
  Lidar.DropOffAtZeroIntensity =
      RetrieveActorAttributeToFloat("dropoff_zero_intensity", Description.Variations, Lidar.DropOffAtZeroIntensity);
  Lidar.NoiseStdDev =
      RetrieveActorAttributeToFloat("noise_stddev", Description.Variations, Lidar.NoiseStdDev);
  Lidar.HorizontalResolution =
      RetrieveActorAttributeToFloat("horizontal_resolution", Description.Variations, Lidar.HorizontalResolution);
  Lidar.RayBackend = RetrieveActorAttributeToString("ray_backend", Description.Variations, Lidar.RayBackend);
  const FString AzimuthDirection =
      RetrieveActorAttributeToString("azimuth_direction", Description.Variations, TEXT("counterclockwise"));
  if (AzimuthDirection == TEXT("clockwise") || AzimuthDirection == TEXT("counterclockwise"))
  {
    Lidar.AzimuthClockwise = AzimuthDirection == TEXT("clockwise");
  }
  else
  {
    UE_LOG(LogCarla, Warning,
        TEXT("azimuth_direction must be 'counterclockwise' or 'clockwise', not '%s'; keeping '%s'."),
        *AzimuthDirection, Lidar.AzimuthClockwise ? TEXT("clockwise") : TEXT("counterclockwise"));
  }
  const float AzimuthRangeStart =
      RetrieveActorAttributeToFloat("azimuth_range_start", Description.Variations, Lidar.AzimuthRangeStart);
  const float AzimuthRangeEnd =
      RetrieveActorAttributeToFloat("azimuth_range_end", Description.Variations, Lidar.AzimuthRangeEnd);
  if (FMath::IsNearlyEqual(AzimuthRangeEnd - AzimuthRangeStart, 360.0f, 1e-3f))
  {
    Lidar.AzimuthRangeStart = AzimuthRangeStart;
    Lidar.AzimuthRangeEnd = AzimuthRangeEnd;
  }
  else
  {
    UE_LOG(LogCarla, Warning,
        TEXT("azimuth_range_start (%f) and azimuth_range_end (%f) must be 360 degrees apart; keeping [%f, %f]."),
        AzimuthRangeStart, AzimuthRangeEnd, Lidar.AzimuthRangeStart, Lidar.AzimuthRangeEnd);
  }
  Lidar.RosFullScan =
      RetrieveActorAttributeToBool("ros_full_scan", Description.Variations, Lidar.RosFullScan);
  Lidar.RosFullScanStartAngle =
      RetrieveActorAttributeToFloat("ros_full_scan_start_angle", Description.Variations, Lidar.RosFullScanStartAngle);
}

void UActorBlueprintFunctionLibrary::SetGnss(
    const FActorDescription &Description,
    AGnssSensor *Gnss)
{
  CARLA_ABFL_CHECK_ACTOR(Gnss);
  if (Description.Variations.Contains("noise_seed"))
  {
    Gnss->SetSeed(
        RetrieveActorAttributeToInt("noise_seed", Description.Variations, 0));
  }
  else
  {
    Gnss->SetSeed(Gnss->GetRandomEngine()->GenerateRandomSeed());
  }

  Gnss->SetLatitudeDeviation(
      RetrieveActorAttributeToFloat("noise_lat_stddev", Description.Variations, 0.0f));
  Gnss->SetLongitudeDeviation(
      RetrieveActorAttributeToFloat("noise_lon_stddev", Description.Variations, 0.0f));
  Gnss->SetAltitudeDeviation(
      RetrieveActorAttributeToFloat("noise_alt_stddev", Description.Variations, 0.0f));
  Gnss->SetLatitudeBias(
      RetrieveActorAttributeToFloat("noise_lat_bias", Description.Variations, 0.0f));
  Gnss->SetLongitudeBias(
      RetrieveActorAttributeToFloat("noise_lon_bias", Description.Variations, 0.0f));
  Gnss->SetAltitudeBias(
      RetrieveActorAttributeToFloat("noise_alt_bias", Description.Variations, 0.0f));
  Gnss->SetSatelliteModelSettings(RetrieveGnssSatelliteSettings(Description));
}

void UActorBlueprintFunctionLibrary::SetAutowareGnss(
    const FActorDescription &Description,
    AAutowareGnssSensor *Gnss)
{
  CARLA_ABFL_CHECK_ACTOR(Gnss);
  if (Description.Variations.Contains("noise_seed"))
  {
    Gnss->SetSeed(
        RetrieveActorAttributeToInt("noise_seed", Description.Variations, 0));
  }
  else
  {
    Gnss->SetSeed(Gnss->GetRandomEngine()->GenerateRandomSeed());
  }

  Gnss->SetLatitudeDeviation(
      RetrieveActorAttributeToFloat("noise_lat_stddev", Description.Variations, 0.0f));
  Gnss->SetLongitudeDeviation(
      RetrieveActorAttributeToFloat("noise_lon_stddev", Description.Variations, 0.0f));
  Gnss->SetAltitudeDeviation(
      RetrieveActorAttributeToFloat("noise_alt_stddev", Description.Variations, 0.0f));
  Gnss->SetLatitudeBias(
      RetrieveActorAttributeToFloat("noise_lat_bias", Description.Variations, 0.0f));
  Gnss->SetLongitudeBias(
      RetrieveActorAttributeToFloat("noise_lon_bias", Description.Variations, 0.0f));
  Gnss->SetAltitudeBias(
      RetrieveActorAttributeToFloat("noise_alt_bias", Description.Variations, 0.0f));
  Gnss->SetSatelliteModelSettings(RetrieveGnssSatelliteSettings(Description));
}

void UActorBlueprintFunctionLibrary::SetIMU(
    const FActorDescription &Description,
    AInertialMeasurementUnit *IMU)
{
  CARLA_ABFL_CHECK_ACTOR(IMU);
  if (Description.Variations.Contains("noise_seed"))
  {
    IMU->SetSeed(
        RetrieveActorAttributeToInt("noise_seed", Description.Variations, 0));
  }
  else
  {
    IMU->SetSeed(IMU->GetRandomEngine()->GenerateRandomSeed());
  }

  IMU->SetAccelerationStandardDeviation({RetrieveActorAttributeToFloat("noise_accel_stddev_x", Description.Variations, 0.0f),
                                         RetrieveActorAttributeToFloat("noise_accel_stddev_y", Description.Variations, 0.0f),
                                         RetrieveActorAttributeToFloat("noise_accel_stddev_z", Description.Variations, 0.0f)});

  IMU->SetGyroscopeStandardDeviation({RetrieveActorAttributeToFloat("noise_gyro_stddev_x", Description.Variations, 0.0f),
                                      RetrieveActorAttributeToFloat("noise_gyro_stddev_y", Description.Variations, 0.0f),
                                      RetrieveActorAttributeToFloat("noise_gyro_stddev_z", Description.Variations, 0.0f)});

  IMU->SetGyroscopeBias({RetrieveActorAttributeToFloat("noise_gyro_bias_x", Description.Variations, 0.0f),
                         RetrieveActorAttributeToFloat("noise_gyro_bias_y", Description.Variations, 0.0f),
                         RetrieveActorAttributeToFloat("noise_gyro_bias_z", Description.Variations, 0.0f)});
}

void UActorBlueprintFunctionLibrary::SetRadar(
    const FActorDescription &Description,
    ARadar *Radar)
{
  CARLA_ABFL_CHECK_ACTOR(Radar);
  constexpr float TO_CENTIMETERS = 1e2;

  if (Description.Variations.Contains("noise_seed"))
  {
    Radar->SetSeed(
        RetrieveActorAttributeToInt("noise_seed", Description.Variations, 0));
  }
  else
  {
    Radar->SetSeed(Radar->GetRandomEngine()->GenerateRandomSeed());
  }

  Radar->SetHorizontalFOV(
      RetrieveActorAttributeToFloat("horizontal_fov", Description.Variations, 30.0f));
  Radar->SetVerticalFOV(
      RetrieveActorAttributeToFloat("vertical_fov", Description.Variations, 30.0f));
  Radar->SetRange(
      RetrieveActorAttributeToFloat("range", Description.Variations, 100.0f) * TO_CENTIMETERS);
  Radar->SetPointsPerSecond(
      RetrieveActorAttributeToInt("points_per_second", Description.Variations, 1500));
}

// ===========================================================================
// -- V2X sensors ------------------------------------------------------------
// ===========================================================================

FActorDefinition UActorBlueprintFunctionLibrary::MakeV2XDefinition()
{
  FActorDefinition Definition;
  bool Success;
  MakeV2XDefinition(Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeV2XDefinition(
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("other"), TEXT("v2x"));
  AddVariationsForSensor(Definition);

  // - Channel id --------------------------------
  FActorVariation ChannelId;
  ChannelId.Id = TEXT("channel_id");
  ChannelId.Type = EActorAttributeType::String;
  ChannelId.RecommendedValues = { TEXT("Default") };
  ChannelId.bRestrictToRecommended = false;  

  // - Noise seed --------------------------------
  FActorVariation NoiseSeed;
  NoiseSeed.Id = TEXT("noise_seed");
  NoiseSeed.Type = EActorAttributeType::Int;
  NoiseSeed.RecommendedValues = { TEXT("0") };
  NoiseSeed.bRestrictToRecommended = false;  

  //Frequency
  FActorVariation Frequency;
  Frequency.Id = TEXT("frequency_ghz");
  Frequency.Type = EActorAttributeType::Float;
  Frequency.RecommendedValues = { TEXT("5.9")};

  //TransmitPower
  FActorVariation TransmitPower;
  TransmitPower.Id = TEXT("transmit_power");
  TransmitPower.Type = EActorAttributeType::Float;
  TransmitPower.RecommendedValues = { TEXT("21.5")};

  //ReceiveSensitivity
  FActorVariation ReceiverSensitivity;
  ReceiverSensitivity.Id = TEXT("receiver_sensitivity");
  ReceiverSensitivity.Type = EActorAttributeType::Float;
  ReceiverSensitivity.RecommendedValues = { TEXT("-99.0")};

  //Combined Antenna Gain in dBi
  FActorVariation CombinedAntennaGain;
  CombinedAntennaGain.Id = TEXT("combined_antenna_gain");
  CombinedAntennaGain.Type = EActorAttributeType::Float;
  CombinedAntennaGain.RecommendedValues = { TEXT("10.0")};  

  //Scenario
  FActorVariation Scenario;
  Scenario.Id = TEXT("scenario");
  Scenario.Type = EActorAttributeType::String;
  Scenario.RecommendedValues = { TEXT("highway"), TEXT("rural"), TEXT("urban")};
  Scenario.bRestrictToRecommended = true;

  //Path loss exponent
  FActorVariation PLE;
  PLE.Id = TEXT("path_loss_exponent");
  PLE.Type = EActorAttributeType::Float;
  PLE.RecommendedValues = { TEXT("2.7")};
  

  //FSPL reference distance for LDPL calculation
  FActorVariation FSPL_RefDistance;
  FSPL_RefDistance.Id = TEXT("d_ref");
  FSPL_RefDistance.Type = EActorAttributeType::Float;
  FSPL_RefDistance.RecommendedValues = { TEXT("1.0")};

  //filter distance to speed up calculation
  FActorVariation FilterDistance;
  FilterDistance.Id = TEXT("filter_distance");
  FilterDistance.Type = EActorAttributeType::Float;
  FilterDistance.RecommendedValues = { TEXT("500.0")};

  //etsi fading
  FActorVariation EtsiFading;
  EtsiFading.Id = TEXT("use_etsi_fading");
  EtsiFading.Type = EActorAttributeType::Bool;
  EtsiFading.RecommendedValues = { TEXT("true")};

  //custom fading std deviation
  FActorVariation CustomFadingStddev;
  CustomFadingStddev.Id = TEXT("custom_fading_stddev");
  CustomFadingStddev.Type = EActorAttributeType::Float;
  CustomFadingStddev.RecommendedValues = { TEXT("0.0")};

  // Min Cam Generation
  FActorVariation GenCamMin;
  GenCamMin.Id = TEXT("gen_cam_min");
  GenCamMin.Type = EActorAttributeType::Float;
  GenCamMin.RecommendedValues = { TEXT("0.1")};

  // Max Cam Generation
  FActorVariation GenCamMax;
  GenCamMax.Id = TEXT("gen_cam_max");
  GenCamMax.Type = EActorAttributeType::Float;
  GenCamMax.RecommendedValues = { TEXT("1.0")};

  //Fixed Rate
  FActorVariation FixedRate;
  FixedRate.Id = TEXT("fixed_rate");
  FixedRate.Type = EActorAttributeType::Bool;
  FixedRate.RecommendedValues = { TEXT("false")};

  //path loss model
  FActorVariation PLModel;
  PLModel.Id = TEXT("path_loss_model");
  PLModel.Type = EActorAttributeType::String;
  PLModel.RecommendedValues = { TEXT("winner"), TEXT("geometric")};
  PLModel.bRestrictToRecommended = true;

  //V2x Sensor sends GNSS position in CAM messages
  // - Latitude ----------------------------------
  FActorVariation StdDevLat;
  StdDevLat.Id = TEXT("noise_lat_stddev");
  StdDevLat.Type = EActorAttributeType::Float;
  StdDevLat.RecommendedValues = { TEXT("0.0") };
  StdDevLat.bRestrictToRecommended = false;
  FActorVariation BiasLat;
  BiasLat.Id = TEXT("noise_lat_bias");
  BiasLat.Type = EActorAttributeType::Float;
  BiasLat.RecommendedValues = { TEXT("0.0") };
  BiasLat.bRestrictToRecommended = false;

  // - Longitude ---------------------------------
  FActorVariation StdDevLong;
  StdDevLong.Id = TEXT("noise_lon_stddev");
  StdDevLong.Type = EActorAttributeType::Float;
  StdDevLong.RecommendedValues = { TEXT("0.0") };
  StdDevLong.bRestrictToRecommended = false;
  FActorVariation BiasLong;
  BiasLong.Id = TEXT("noise_lon_bias");
  BiasLong.Type = EActorAttributeType::Float;
  BiasLong.RecommendedValues = { TEXT("0.0") };
  BiasLong.bRestrictToRecommended = false;

  // - Altitude ----------------------------------
  FActorVariation StdDevAlt;
  StdDevAlt.Id = TEXT("noise_alt_stddev");
  StdDevAlt.Type = EActorAttributeType::Float;
  StdDevAlt.RecommendedValues = { TEXT("0.0") };
  StdDevAlt.bRestrictToRecommended = false;
  FActorVariation BiasAlt;
  BiasAlt.Id = TEXT("noise_alt_bias");
  BiasAlt.Type = EActorAttributeType::Float;
  BiasAlt.RecommendedValues = { TEXT("0.0") };
  BiasAlt.bRestrictToRecommended = false;

    // - Heading ----------------------------------
  FActorVariation StdDevHeading;
  StdDevHeading.Id = TEXT("noise_head_stddev");
  StdDevHeading.Type = EActorAttributeType::Float;
  StdDevHeading.RecommendedValues = { TEXT("0.0") };
  StdDevHeading.bRestrictToRecommended = false;
  FActorVariation BiasHeading;
  BiasHeading.Id = TEXT("noise_head_bias");
  BiasHeading.Type = EActorAttributeType::Float;
  BiasHeading.RecommendedValues = { TEXT("0.0") };
  BiasHeading.bRestrictToRecommended = false;
  
  //V2x Sensor sends acceleration in CAM messages
  // - Accelerometer Standard Deviation ----------
  // X Component
  FActorVariation StdDevAccelX;
  StdDevAccelX.Id = TEXT("noise_accel_stddev_x");
  StdDevAccelX.Type = EActorAttributeType::Float;
  StdDevAccelX.RecommendedValues = { TEXT("0.0") };
  StdDevAccelX.bRestrictToRecommended = false;
  // Y Component
  FActorVariation StdDevAccelY;
  StdDevAccelY.Id = TEXT("noise_accel_stddev_y");
  StdDevAccelY.Type = EActorAttributeType::Float;
  StdDevAccelY.RecommendedValues = { TEXT("0.0") };
  StdDevAccelY.bRestrictToRecommended = false;
  // Z Component
  FActorVariation StdDevAccelZ;
  StdDevAccelZ.Id = TEXT("noise_accel_stddev_z");
  StdDevAccelZ.Type = EActorAttributeType::Float;
  StdDevAccelZ.RecommendedValues = { TEXT("0.0") };
  StdDevAccelZ.bRestrictToRecommended = false;

  // Yaw rate
  FActorVariation StdDevYawrate;
  StdDevYawrate.Id = TEXT("noise_yawrate_stddev");
  StdDevYawrate.Type = EActorAttributeType::Float;
  StdDevYawrate.RecommendedValues = { TEXT("0.0") };
  StdDevYawrate.bRestrictToRecommended = false;
  FActorVariation BiasYawrate;
  BiasYawrate.Id = TEXT("noise_yawrate_bias");
  BiasYawrate.Type = EActorAttributeType::Float;
  BiasYawrate.RecommendedValues = { TEXT("0.0") };
  BiasYawrate.bRestrictToRecommended = false; 

  //V2x Sensor sends speed in CAM messages
  // X Component
  FActorVariation StdDevVelX;
  StdDevVelX.Id = TEXT("noise_vel_stddev_x");
  StdDevVelX.Type = EActorAttributeType::Float;
  StdDevVelX.RecommendedValues = { TEXT("0.0") };
  StdDevVelX.bRestrictToRecommended = false;

  Definition.Variations.Append({
    ChannelId,
    NoiseSeed,
    TransmitPower,
    ReceiverSensitivity,
    Frequency,
    CombinedAntennaGain,
    Scenario,
    PLModel,
    PLE,
    FSPL_RefDistance,
    FilterDistance,
    EtsiFading,
    CustomFadingStddev,
    GenCamMin,
    GenCamMax,
    FixedRate,
    StdDevLat,
    BiasLat,
    StdDevLong,
    BiasLong,
    StdDevAlt,
    BiasAlt,
    StdDevHeading,
    BiasHeading,
    StdDevAccelX,
    StdDevAccelY,
    StdDevAccelZ,
    StdDevYawrate,
    BiasYawrate,
    StdDevVelX});
  Success = CheckActorDefinition(Definition);
}    

FActorDefinition UActorBlueprintFunctionLibrary::MakeCustomV2XDefinition()
{
  FActorDefinition Definition;
  bool Success;
  MakeCustomV2XDefinition(Success, Definition);
  check(Success);
  return Definition;
}

void UActorBlueprintFunctionLibrary::MakeCustomV2XDefinition(
    bool &Success,
    FActorDefinition &Definition)
{
  FillIdAndTags(Definition, TEXT("sensor"), TEXT("other"), TEXT("v2x_custom"));
  AddVariationsForSensor(Definition);

  // - Channel id --------------------------------
  FActorVariation ChannelId;
  ChannelId.Id = TEXT("channel_id");
  ChannelId.Type = EActorAttributeType::String;
  ChannelId.RecommendedValues = { TEXT("Default") };
  ChannelId.bRestrictToRecommended = false;  

  // - Noise seed --------------------------------
  FActorVariation NoiseSeed;
  NoiseSeed.Id = TEXT("noise_seed");
  NoiseSeed.Type = EActorAttributeType::Int;
  NoiseSeed.RecommendedValues = { TEXT("0") };
  NoiseSeed.bRestrictToRecommended = false;  

  //TransmitPower
  FActorVariation TransmitPower;
  TransmitPower.Id = TEXT("transmit_power");
  TransmitPower.Type = EActorAttributeType::Float;
  TransmitPower.RecommendedValues = { TEXT("21.5")};

  //ReceiveSensitivity
  FActorVariation ReceiverSensitivity;
  ReceiverSensitivity.Id = TEXT("receiver_sensitivity");
  ReceiverSensitivity.Type = EActorAttributeType::Float;
  ReceiverSensitivity.RecommendedValues = { TEXT("-99.0")};

  //Frequency
  FActorVariation Frequency;
  Frequency.Id = TEXT("frequency_ghz");
  Frequency.Type = EActorAttributeType::Float;
  Frequency.RecommendedValues = { TEXT("5.9")};

  //Combined Antenna Gain in dBi
  FActorVariation CombinedAntennaGain;
  CombinedAntennaGain.Id = TEXT("combined_antenna_gain");
  CombinedAntennaGain.Type = EActorAttributeType::Float;
  CombinedAntennaGain.RecommendedValues = { TEXT("10.0")};

  //Scenario
  FActorVariation Scenario;
  Scenario.Id = TEXT("scenario");
  Scenario.Type = EActorAttributeType::String;
  Scenario.RecommendedValues = { TEXT("highway"), TEXT("rural"), TEXT("urban")};
  Scenario.bRestrictToRecommended = true;

  //Path loss exponent
  FActorVariation PLE;
  PLE.Id = TEXT("path_loss_exponent");
  PLE.Type = EActorAttributeType::Float;
  PLE.RecommendedValues = { TEXT("2.7")};
  

  //FSPL reference distance for LDPL calculation
  FActorVariation FSPL_RefDistance;
  FSPL_RefDistance.Id = TEXT("d_ref");
  FSPL_RefDistance.Type = EActorAttributeType::Float;
  FSPL_RefDistance.RecommendedValues = { TEXT("1.0")};

  //filter distance to speed up calculation
  FActorVariation FilterDistance;
  FilterDistance.Id = TEXT("filter_distance");
  FilterDistance.Type = EActorAttributeType::Float;
  FilterDistance.RecommendedValues = { TEXT("500.0")};

  //etsi fading
  FActorVariation EtsiFading;
  EtsiFading.Id = TEXT("use_etsi_fading");
  EtsiFading.Type = EActorAttributeType::Bool;
  EtsiFading.RecommendedValues = { TEXT("true")};

  //custom fading std deviation
  FActorVariation CustomFadingStddev;
  CustomFadingStddev.Id = TEXT("custom_fading_stddev");
  CustomFadingStddev.Type = EActorAttributeType::Float;
  CustomFadingStddev.RecommendedValues = { TEXT("0.0")};

  //path loss model
  FActorVariation PLModel;
  PLModel.Id = TEXT("path_loss_model");
  PLModel.Type = EActorAttributeType::String;
  PLModel.RecommendedValues = { TEXT("winner"), TEXT("geometric")};
  PLModel.bRestrictToRecommended = true;
  
  
  Definition.Variations.Append({
    ChannelId,
    NoiseSeed,
    TransmitPower,
    ReceiverSensitivity,
    Frequency,
    CombinedAntennaGain,
    Scenario,
    PLModel,
    PLE,
    FSPL_RefDistance,
    FilterDistance,
    EtsiFading,
    CustomFadingStddev
});

  Success = CheckActorDefinition(Definition);
}


void UActorBlueprintFunctionLibrary::SetV2X(
    const FActorDescription &Description,
    AV2XSensor* V2X)
{
  CARLA_ABFL_CHECK_ACTOR(V2X);
  if (Description.Variations.Contains("noise_seed"))
  {
    V2X->SetSeed(
      RetrieveActorAttributeToInt("noise_seed", Description.Variations, 0));
  }
  else
  {
    V2X->SetSeed(V2X->GetRandomEngine()->GenerateRandomSeed());
  }

  V2X->SetPropagationParams(
    RetrieveActorAttributeToFloat("transmit_power", Description.Variations, 21.5),
    RetrieveActorAttributeToFloat("receiver_sensitivity", Description.Variations, -99.0),
    RetrieveActorAttributeToFloat("frequency_ghz", Description.Variations, 5.9),
    RetrieveActorAttributeToFloat("combined_antenna_gain", Description.Variations, 10.0),
    RetrieveActorAttributeToFloat("path_loss_exponent", Description.Variations, 2.7),
    RetrieveActorAttributeToFloat("d_ref", Description.Variations, 1.0),
    RetrieveActorAttributeToFloat("filter_distance", Description.Variations, 500.0),
    RetrieveActorAttributeToBool("use_etsi_fading", Description.Variations, true),
    RetrieveActorAttributeToFloat("custom_fading_stddev", Description.Variations, 0.0f)
    );

    if (RetrieveActorAttributeToString("scenario", Description.Variations, "urban") == "urban")
    {
        V2X->SetScenario(EScenario::Urban);
    }
    else if (RetrieveActorAttributeToString("scenario", Description.Variations, "urban") == "rural")
    {
        V2X->SetScenario(EScenario::Rural);
    }
    else
    {
      V2X->SetScenario(EScenario::Highway);
    }    

    V2X->SetCaServiceParams(
        RetrieveActorAttributeToFloat("gen_cam_min", Description.Variations, 0.1), 
        RetrieveActorAttributeToFloat("gen_cam_max", Description.Variations, 1.0),
        RetrieveActorAttributeToBool("fixed_rate", Description.Variations, false));

    V2X->SetAccelerationStandardDeviation({
        RetrieveActorAttributeToFloat("noise_accel_stddev_x", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_accel_stddev_y", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_accel_stddev_z", Description.Variations, 0.0f)});    

    V2X->SetGNSSDeviation(
        RetrieveActorAttributeToFloat("noise_lat_stddev", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_lon_stddev", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_alt_stddev", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_head_stddev", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_lat_bias", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_lon_bias", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_alt_bias", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_head_bias", Description.Variations, 0.0f)); 

    V2X->SetVelDeviation(
        RetrieveActorAttributeToFloat("noise_vel_stddev_x", Description.Variations, 0.0f)
    );
    V2X->SetYawrateDeviation(
        RetrieveActorAttributeToFloat("noise_yawrate_stddev", Description.Variations, 0.0f),
        RetrieveActorAttributeToFloat("noise_yawrate_bias", Description.Variations, 0.0f)
    );

    if (RetrieveActorAttributeToString("path_loss_model", Description.Variations, "geometric") == "winner")
    {
        V2X->SetPathLossModel(EPathLossModel::Winner);
    }
    else if(RetrieveActorAttributeToString("path_loss_model", Description.Variations, "geometric") == "geometric")
    {
        V2X->SetPathLossModel(EPathLossModel::Geometric);
    }


}

void UActorBlueprintFunctionLibrary::SetCustomV2X(
    const FActorDescription &Description,
    ACustomV2XSensor* V2X)
{
  CARLA_ABFL_CHECK_ACTOR(V2X);
  if (Description.Variations.Contains("noise_seed"))
  {
    V2X->SetSeed(
      RetrieveActorAttributeToInt("noise_seed", Description.Variations, 0));
  }
  else
  {
    V2X->SetSeed(V2X->GetRandomEngine()->GenerateRandomSeed());
  }

  V2X->SetPropagationParams(
    RetrieveActorAttributeToFloat("transmit_power", Description.Variations, 21.5),
    RetrieveActorAttributeToFloat("receiver_sensitivity", Description.Variations, -99.0),
    RetrieveActorAttributeToFloat("frequency_ghz", Description.Variations, 5.9),
    RetrieveActorAttributeToFloat("combined_antenna_gain", Description.Variations, 10.0),
    RetrieveActorAttributeToFloat("path_loss_exponent", Description.Variations, 2.7),
    RetrieveActorAttributeToFloat("d_ref", Description.Variations, 1.0),
    RetrieveActorAttributeToFloat("filter_distance", Description.Variations, 500.0),
    RetrieveActorAttributeToBool("use_etsi_fading", Description.Variations, true),
    RetrieveActorAttributeToFloat("custom_fading_stddev", Description.Variations, 0.0f)
    );

    if (RetrieveActorAttributeToString("scenario", Description.Variations, "urban") == "urban")
    {
        V2X->SetScenario(EScenario::Urban);
    }
    else if (RetrieveActorAttributeToString("scenario", Description.Variations, "urban") == "rural")
    {
        V2X->SetScenario(EScenario::Rural);
    }
    else
    {
      V2X->SetScenario(EScenario::Highway);
    }    


    if (RetrieveActorAttributeToString("path_loss_model", Description.Variations, "geometric") == "winner")
    {
        V2X->SetPathLossModel(EPathLossModel::Winner);
    }
    else if(RetrieveActorAttributeToString("path_loss_model", Description.Variations, "geometric") == "geometric")
    {
        V2X->SetPathLossModel(EPathLossModel::Geometric);
    }
}

#undef CARLA_ABFL_CHECK_ACTOR
