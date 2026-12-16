// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "Carla/Sensor/SceneCaptureSensor.h"
#include "Carla/Sensor/PostProcessConfig.h"
#include "Carla.h"
#include "Carla/Game/CarlaStatics.h"

#include <util/ue-header-guard-begin.h>
#include "Actor/ActorBlueprintFunctionLibrary.h"
#include "ContentStreaming.h"
#include "Engine/PostProcessVolume.h"
#include "EngineUtils.h"
#include "GameFramework/SpectatorPawn.h"
#include "Misc/App.h"
#include "SceneManagement.h"
#include <util/ue-header-guard-end.h>

#include <mutex>
#include <atomic>
#include <thread>

// Monotonic across the process lifetime so subobject names assigned to
// CaptureRenderTarget / USceneCaptureComponent2D never collide on respawn.
// Atomic so concurrent sensor construction (rare but possible during world
// load) cannot hand out the same index twice.
static std::atomic<int> SCENE_CAPTURE_COUNTER{0};

// Registered by CarlaDeviceProfileSelectorModule, which loads first and sets it
// per quality tier. -1 follows each sensor's bUseRayTracing, 0 forces ray
// tracing off and 1 forces it on for every camera.
static int32 GetCameraRayTracingOverride()
{
  static std::atomic<const TConsoleVariableData<int32> *> CVar{nullptr};
  const TConsoleVariableData<int32> *Cached = CVar.load(std::memory_order_relaxed);
  if (Cached == nullptr)
  {
    Cached = IConsoleManager::Get().FindTConsoleVariableDataInt(TEXT("carla.Camera.UseRayTracing"));
    CVar.store(Cached, std::memory_order_relaxed);
  }
  return (Cached != nullptr) ? Cached->GetValueOnAnyThread() : -1;
}

// Rollback / debug switch for the lazy GBuffer capture path. GBuffer captures
// are only allocated when a client subscribes via listen_to_gbuffer(); setting
// this to 1 forces every frame to request the full GBuffer set regardless of
// subscription, matching the pre-refactor behavior.
static TAutoConsoleVariable<int32> CVarCarlaCameraForceAllGBuffers(
    TEXT("carla.Camera.ForceAllGBuffers"),
    0,
    TEXT("Force CARLA scene-capture cameras to request every GBuffer texture\n")
    TEXT("each frame, irrespective of client subscription. Intended as a\n")
    TEXT("one-release rollback path; default is 0 (lazy, by subscription)."),
    ECVF_Default);

// Exposure-linked motion blur for the RGB cameras. A real camera blurs what
// moves during its exposure time, which its auto exposure lengthens in the
// dark (a machine-vision AV camera: ~0.1 ms by day, capped around 20 ms at
// night, gain above that). Every capture reads the exposure the sensor's own
// eye adaptation settled on (EV100 = log2(1 / (1.2 * Exposure))), turns it into
// an exposure time t = N^2 / 2^EV100 for an f/N lens at base ISO, clamps it and
// sets MotionBlurAmount = t / capture interval (1 = 360 degree shutter). Night
// lamps then streak along their motion instead of twinkling between pixels.
static TAutoConsoleVariable<int32> CVarCarlaCameraExposureMotionBlur(
    TEXT("carla.Camera.ExposureMotionBlur"),
    1,
    TEXT("1: RGB cameras derive their motion blur from the auto exposure time (overrides motion_blur_intensity).\n")
    TEXT("0: use the motion_blur_* attributes / post-process profile as they are."),
    ECVF_Default);

static TAutoConsoleVariable<float> CVarCarlaCameraFNumber(
    TEXT("carla.Camera.FNumber"),
    2.0f,
    TEXT("Lens f-number used to turn the auto exposure into an exposure time (carla.Camera.ExposureMotionBlur)."),
    ECVF_Default);

static TAutoConsoleVariable<float> CVarCarlaCameraMinExposureMs(
    TEXT("carla.Camera.MinExposureMs"),
    0.05f,
    TEXT("Shortest exposure time in ms (carla.Camera.ExposureMotionBlur)."),
    ECVF_Default);

static TAutoConsoleVariable<float> CVarCarlaCameraMaxExposureMs(
    TEXT("carla.Camera.MaxExposureMs"),
    20.0f,
    TEXT("Longest exposure time in ms; darker scenes raise the gain instead (carla.Camera.ExposureMotionBlur)."),
    ECVF_Default);

// Exposure-linked bloom for the RGB cameras. A camera's glare comes from light
// far brighter than what its exposure maps to white. By day the exposure is
// short and only the sun gets there; at night it is long, and lamps, headlights
// and lit windows flare. CARLA's emissives keep their night-time radiance by
// day, so a profile's bloom tuned for night glare made every emissive glow in
// daylight. Each capture scales the profile's bloom and lens flare intensities
// by its exposure: the full value at or below BloomNightEV100, BloomDayScale of
// it at or above BloomDayEV100, smoothly in between.
static TAutoConsoleVariable<int32> CVarCarlaCameraExposureBloom(
    TEXT("carla.Camera.ExposureBloom"),
    1,
    TEXT("1: RGB cameras scale their bloom and lens flare with the auto exposure (less by day).\n")
    TEXT("0: use the bloom and lens flare of the post-process profile as they are."),
    ECVF_Default);

static TAutoConsoleVariable<float> CVarCarlaCameraBloomDayScale(
    TEXT("carla.Camera.BloomDayScale"),
    0.25f,
    TEXT("Fraction of the profile's bloom and lens flare kept in daylight (carla.Camera.ExposureBloom)."),
    ECVF_Default);

static TAutoConsoleVariable<float> CVarCarlaCameraBloomNightEV100(
    TEXT("carla.Camera.BloomNightEV100"),
    5.0f,
    TEXT("EV100 at or below which the profile's full bloom is used (carla.Camera.ExposureBloom)."),
    ECVF_Default);

static TAutoConsoleVariable<float> CVarCarlaCameraBloomDayEV100(
    TEXT("carla.Camera.BloomDayEV100"),
    10.0f,
    TEXT("EV100 at or above which only BloomDayScale of the bloom is used (carla.Camera.ExposureBloom)."),
    ECVF_Default);

// A new camera has no eye adaptation history: left alone it starts from a
// default exposure and takes seconds to adapt (a white sky flash every time a
// client respawns a camera, e.g. manual_control's TAB). Its first captures are
// rendered as camera cuts, which makes the eye adaptation jump to its target:
// the first image is still metered from scratch, the second one is settled.
// (Extra unsent captures in the same tick do not help: the exposure a capture
// computes only reaches the captures of later ticks.)
static TAutoConsoleVariable<int32> CVarCarlaCameraSpawnCameraCuts(
    TEXT("carla.Camera.SpawnCameraCuts"),
    2,
    TEXT("Number of first captures of a new camera rendered as camera cuts, so its auto exposure settles ")
    TEXT("from the second image on instead of adapting for seconds from a default exposure (0 disables)."),
    ECVF_Default);

static TAutoConsoleVariable<int32> CVarCarlaCameraExposureLog(
    TEXT("carla.Camera.ExposureLog"),
    0,
    TEXT("1: log each RGB capture's exposure, exposure time and motion blur amount."),
    ECVF_Default);

// =============================================================================
// -- Local static methods -----------------------------------------------------
// =============================================================================

// Local namespace to avoid name collisions on unit builds.
namespace SceneCaptureSensor_local_ns
{

  static void SetCameraDefaultOverrides(USceneCaptureComponent2D &CaptureComponent2D);

  static auto GetQualitySettings(UWorld *World)
  {
    auto Settings = UCarlaStatics::GetCarlaSettings(World);
    check(Settings != nullptr);
    return Settings->GetQualityLevel();
  }

} // namespace SceneCaptureSensor_local_ns

// =============================================================================
// -- ASceneCaptureSensor ------------------------------------------------------
// =============================================================================

ASceneCaptureSensor::ASceneCaptureSensor(const FObjectInitializer &ObjectInitializer)
    : Super(ObjectInitializer)
{
  PrimaryActorTick.bCanEverTick = true;
  PrimaryActorTick.TickGroup = TG_PrePhysics;

  // Snapshot the counter once so the render target and capture component
  // share the same suffix on this instance.
  const int Index = SCENE_CAPTURE_COUNTER.fetch_add(1, std::memory_order_relaxed);

  CaptureRenderTarget = CreateDefaultSubobject<UTextureRenderTarget2D>(
      FName(*FString::Printf(TEXT("CaptureRenderTarget_d%d"), Index)));
  CaptureRenderTarget->CompressionSettings = TextureCompressionSettings::TC_Default;
  CaptureRenderTarget->SRGB = false;
  CaptureRenderTarget->bAutoGenerateMips = false;
  CaptureRenderTarget->AddressX = TextureAddress::TA_Clamp;
  CaptureRenderTarget->AddressY = TextureAddress::TA_Clamp;

  CaptureComponent2D = CreateDefaultSubobject<USceneCaptureComponent2D_CARLA>(
      FName(*FString::Printf(TEXT("USceneCaptureComponent2D%d"), Index)));
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->ViewActor = this;
  CaptureComponent2D->SetupAttachment(RootComponent);
  CaptureComponent2D->PrimitiveRenderMode = ESceneCapturePrimitiveRenderMode::PRM_RenderScenePrimitives;
  CaptureComponent2D->bCaptureOnMovement = false;
  CaptureComponent2D->bCaptureEveryFrame = false;
  // Persistent rendering state is the baseline for every scene-capture
  // subclass. The encoding cameras (depth, semantic / instance
  // segmentation, normals, DVS) require it for their post-process
  // material pipeline; RGB and optical-flow inherit it without needing
  // to re-assert in their own ctors.
  CaptureComponent2D->bAlwaysPersistRenderingState = true;
  ApplyRayTracingSetting();

  SceneCaptureSensor_local_ns::SetCameraDefaultOverrides(*CaptureComponent2D);
}

void ASceneCaptureSensor::Set(const FActorDescription &Description)
{
  Super::Set(Description);
  UActorBlueprintFunctionLibrary::SetCamera(Description, this);
}

void ASceneCaptureSensor::SetImageSize(uint32 InWidth, uint32 InHeight)
{
  ImageWidth = InWidth;
  ImageHeight = InHeight;
}

void ASceneCaptureSensor::SetUseRayTracing(bool Enable)
{
  bUseRayTracing = Enable;
  ApplyRayTracingSetting();
}

void ASceneCaptureSensor::ApplyRayTracingSetting()
{
  if (CaptureComponent2D == nullptr)
  {
    return;
  }
  CaptureComponent2D->bUseRayTracingIfEnabled = ResolveCameraRayTracing(bUseRayTracing, RequiresRayTracing());
}

bool ASceneCaptureSensor::ResolveCameraRayTracing(const bool bSensorEnabled, const bool bRequired)
{
  if (bRequired)
  {
    return true;
  }
  const int32 CVarOverride = GetCameraRayTracingOverride();
  return (CVarOverride < 0) ? bSensorEnabled : (CVarOverride > 0);
}

void ASceneCaptureSensor::SetFOVAngle(const float FOVAngle)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->FOVAngle = FOVAngle;
}

float ASceneCaptureSensor::GetFOVAngle() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->FOVAngle;
}

float ASceneCaptureSensor::GetDirtMaskIntensity() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.BloomDirtMaskIntensity;
}

void ASceneCaptureSensor::SetExposureMethod(EAutoExposureMethod Method)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.AutoExposureMethod = Method;
}

void ASceneCaptureSensor::SetLocalExposureMethod(ELocalExposureMethod Method)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.LocalExposureMethod = Method;
}

ELocalExposureMethod ASceneCaptureSensor::GetLocalExposureMethod() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.LocalExposureMethod;
}

void ASceneCaptureSensor::SetBloomConvolutionTexture(UTexture2D *Texture)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.BloomConvolutionTexture = Texture;
}

void ASceneCaptureSensor::SetDirtMaskIntensity(float Intensity)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.BloomDirtMaskIntensity = Intensity;
}

EBloomMethod ASceneCaptureSensor::GetBloomMethod() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.BloomMethod;
}

UTexture2D *ASceneCaptureSensor::GetBloomKernelTexture() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.BloomConvolutionTexture;
}

EAutoExposureMethod ASceneCaptureSensor::GetExposureMethod() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AutoExposureMethod;
}

void ASceneCaptureSensor::SetExposureCompensation(float Compensation)
{
  check(CaptureComponent2D != nullptr);
#if PLATFORM_LINUX
  // Looks like Windows and Linux have different outputs with the
  // same exposure compensation, this fixes it.
  CaptureComponent2D->PostProcessSettings.AutoExposureBias = Compensation + 0.0f;
#else
  CaptureComponent2D->PostProcessSettings.AutoExposureBias = Compensation;
#endif
}

float ASceneCaptureSensor::GetExposureCompensation() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AutoExposureBias;
}

void ASceneCaptureSensor::SetShutterSpeed(float Speed)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.CameraShutterSpeed = Speed;
}

float ASceneCaptureSensor::GetShutterSpeed() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.CameraShutterSpeed;
}

void ASceneCaptureSensor::SetISO(float ISO)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.CameraISO = ISO;
}

float ASceneCaptureSensor::GetISO() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.CameraISO;
}

void ASceneCaptureSensor::SetAperture(float Aperture)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.DepthOfFieldFstop = Aperture;
}

float ASceneCaptureSensor::GetAperture() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.DepthOfFieldFstop;
}

void ASceneCaptureSensor::SetSensorWidth(float Width)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.DepthOfFieldSensorWidth = Width;
}

float ASceneCaptureSensor::GetSensorWidth() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.DepthOfFieldSensorWidth;
}

void ASceneCaptureSensor::SetFocalDistance(float Distance)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.DepthOfFieldFocalDistance = Distance;
}

float ASceneCaptureSensor::GetFocalDistance() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.DepthOfFieldFocalDistance;
}

void ASceneCaptureSensor::SetDepthBlurAmount(float Amount)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.DepthOfFieldDepthBlurAmount = Amount;
}

float ASceneCaptureSensor::GetDepthBlurAmount() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.DepthOfFieldDepthBlurAmount;
}

void ASceneCaptureSensor::SetDepthBlurRadius(float Radius)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.DepthOfFieldDepthBlurRadius = Radius;
}

float ASceneCaptureSensor::GetDepthBlurRadius() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.DepthOfFieldDepthBlurRadius;
}

void ASceneCaptureSensor::SetDepthOfFieldMinFstop(float MinFstop)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.DepthOfFieldMinFstop = MinFstop;
}

float ASceneCaptureSensor::GetDepthOfFieldMinFstop() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.DepthOfFieldMinFstop;
}

void ASceneCaptureSensor::SetBladeCount(int Count)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.DepthOfFieldBladeCount = Count;
}

int ASceneCaptureSensor::GetBladeCount() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.DepthOfFieldBladeCount;
}

void ASceneCaptureSensor::SetFilmSlope(float Slope)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.FilmSlope = Slope;
}

float ASceneCaptureSensor::GetFilmSlope() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.FilmSlope;
}

void ASceneCaptureSensor::SetFilmToe(float Toe)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.FilmToe = Toe; // FilmToeAmount?
}

float ASceneCaptureSensor::GetFilmToe() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.FilmToe;
}

void ASceneCaptureSensor::SetFilmShoulder(float Shoulder)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.FilmShoulder = Shoulder;
}

float ASceneCaptureSensor::GetFilmShoulder() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.FilmShoulder;
}

void ASceneCaptureSensor::SetFilmBlackClip(float BlackClip)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.FilmBlackClip = BlackClip;
}

float ASceneCaptureSensor::GetFilmBlackClip() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.FilmBlackClip;
}

void ASceneCaptureSensor::SetFilmWhiteClip(float WhiteClip)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.FilmWhiteClip = WhiteClip;
}

float ASceneCaptureSensor::GetFilmWhiteClip() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.FilmWhiteClip;
}

void ASceneCaptureSensor::SetExposureMinBrightness(float Brightness)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.AutoExposureMinBrightness = Brightness;
}

float ASceneCaptureSensor::GetExposureMinBrightness() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AutoExposureMinBrightness;
}

void ASceneCaptureSensor::SetExposureMaxBrightness(float Brightness)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.AutoExposureMaxBrightness = Brightness;
}

float ASceneCaptureSensor::GetExposureMaxBrightness() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AutoExposureMaxBrightness;
}

void ASceneCaptureSensor::SetExposureSpeedDown(float Speed)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.AutoExposureSpeedDown = Speed;
}

float ASceneCaptureSensor::GetExposureSpeedDown() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AutoExposureSpeedDown;
}

void ASceneCaptureSensor::SetExposureSpeedUp(float Speed)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.AutoExposureSpeedUp = Speed;
}

float ASceneCaptureSensor::GetExposureSpeedUp() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AutoExposureSpeedUp;
}

void ASceneCaptureSensor::SetExposureCalibrationConstant(float Constant)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.AutoExposureCalibrationConstant_DEPRECATED = Constant;
}

float ASceneCaptureSensor::GetExposureCalibrationConstant() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AutoExposureCalibrationConstant_DEPRECATED;
}

void ASceneCaptureSensor::SetMotionBlurIntensity(float Intensity)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.MotionBlurAmount = Intensity;
}

float ASceneCaptureSensor::GetMotionBlurIntensity() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.MotionBlurAmount;
}

void ASceneCaptureSensor::SetMotionBlurMaxDistortion(float MaxDistortion)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.MotionBlurMax = MaxDistortion;
}

float ASceneCaptureSensor::GetMotionBlurMaxDistortion() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.MotionBlurMax;
}

void ASceneCaptureSensor::SetMotionBlurMinObjectScreenSize(float ScreenSize)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.MotionBlurPerObjectSize = ScreenSize;
}

float ASceneCaptureSensor::GetMotionBlurMinObjectScreenSize() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.MotionBlurPerObjectSize;
}

void ASceneCaptureSensor::SetLensFlareIntensity(float Intensity)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.LensFlareIntensity = Intensity;
}

float ASceneCaptureSensor::GetLensFlareIntensity() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.LensFlareIntensity;
}

void ASceneCaptureSensor::SetBloomMethod(EBloomMethod Method)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.BloomMethod = Method;
}

void ASceneCaptureSensor::SetBloomIntensity(float Intensity)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.BloomIntensity = Intensity;
}

float ASceneCaptureSensor::GetBloomIntensity() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.BloomIntensity;
}

void ASceneCaptureSensor::SetWhiteTemp(float Temp)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.WhiteTemp = Temp;
}

float ASceneCaptureSensor::GetWhiteTemp() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.WhiteTemp;
}

void ASceneCaptureSensor::SetWhiteTint(float Tint)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.WhiteTint = Tint;
}

float ASceneCaptureSensor::GetWhiteTint() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.WhiteTint;
}

void ASceneCaptureSensor::SetChromAberrIntensity(float Intensity)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.SceneFringeIntensity = Intensity;
}

float ASceneCaptureSensor::GetChromAberrIntensity() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.SceneFringeIntensity;
}

void ASceneCaptureSensor::SetChromAberrOffset(float ChromAberrOffset)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ChromaticAberrationStartOffset = ChromAberrOffset;
}

float ASceneCaptureSensor::GetChromAberrOffset() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ChromaticAberrationStartOffset;
}

void ASceneCaptureSensor::SetColorSaturation(FVector4 ColorSaturation)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorSaturation = ColorSaturation;
}

FVector4 ASceneCaptureSensor::GetColorSaturation() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorSaturation;
}

void ASceneCaptureSensor::SetColorSaturationMidtones(FVector4 ColorSaturation)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorSaturationMidtones = ColorSaturation;
}

FVector4 ASceneCaptureSensor::GetColorSaturationMidtones() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorSaturationMidtones;
}

void ASceneCaptureSensor::SetColorSaturationHighlights(FVector4 ColorSaturation)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorSaturationHighlights = ColorSaturation;
}

FVector4 ASceneCaptureSensor::GetColorSaturationHighlights() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorSaturationHighlights;
}

void ASceneCaptureSensor::SetColorContrast(FVector4 ColorContrast)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorContrast = ColorContrast;
}

FVector4 ASceneCaptureSensor::GetColorContrast() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorContrast;
}

void ASceneCaptureSensor::SetColorContrastMidtones(FVector4 ColorContrast)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorContrastMidtones = ColorContrast;
}

FVector4 ASceneCaptureSensor::GetColorContrastMidtones() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorContrastMidtones;
}

void ASceneCaptureSensor::SetColorContrastHighlights(FVector4 ColorContrast)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorContrastHighlights = ColorContrast;
}

FVector4 ASceneCaptureSensor::GetColorContrastHighlights() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorContrastHighlights;
}

void ASceneCaptureSensor::SetColorGamma(FVector4 ColorGamma)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorGamma = ColorGamma;
}

FVector4 ASceneCaptureSensor::GetColorGamma() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorGamma;
}

void ASceneCaptureSensor::SetHighlightsGamma(FVector4 HighlightsGamma)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorGammaHighlights = HighlightsGamma;
}

FVector4 ASceneCaptureSensor::GetHighlightsGamma() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorGammaHighlights;
}

void ASceneCaptureSensor::SetToneCurveAmount(float ToneCurveAmount)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ToneCurveAmount = ToneCurveAmount;
}

float ASceneCaptureSensor::GetToneCurveAmount() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ToneCurveAmount;
}

void ASceneCaptureSensor::SetSceneColorTint(FLinearColor SceneColorTint)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.SceneColorTint = SceneColorTint;
}

FLinearColor ASceneCaptureSensor::GetSceneColorTint() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.SceneColorTint;
}

void ASceneCaptureSensor::SetVignetteIntensity(float VignetteIntensity)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.VignetteIntensity = VignetteIntensity;
}

float ASceneCaptureSensor::GetVignetteIntensity() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.VignetteIntensity;
}

void ASceneCaptureSensor::SetGlobalGain(FVector4 Gain)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.ColorGain = Gain;
}

FVector4 ASceneCaptureSensor::GetGlobalGain() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.ColorGain;
}

void ASceneCaptureSensor::SetBlueCorrection(float Val)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.BlueCorrection = Val;
}

float ASceneCaptureSensor::GetBlueCorrection() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.BlueCorrection;
}

void ASceneCaptureSensor::SetDetailStrength(float Val)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.LocalExposureDetailStrength = Val;
}

float ASceneCaptureSensor::GetDetailStrength() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.LocalExposureDetailStrength;
}

void ASceneCaptureSensor::SetFilmGrainIntensity(float Val)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.FilmGrainIntensity = Val;
}

float ASceneCaptureSensor::GetFilmGrainIntensity() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.FilmGrainIntensity;
}

void ASceneCaptureSensor::SetAOIntensity(float Intensity)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.AmbientOcclusionIntensity = Intensity;
}

float ASceneCaptureSensor::GetAOIntensity() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AmbientOcclusionIntensity;
}

void ASceneCaptureSensor::SetAORadius(float Radius)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.AmbientOcclusionRadius = Radius;
}

float ASceneCaptureSensor::GetAORadius() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.AmbientOcclusionRadius;
}

void ASceneCaptureSensor::SetHighlightContrastScale(float HighlightContrastScale)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.LocalExposureHighlightContrastScale = HighlightContrastScale;
}

float ASceneCaptureSensor::GetHighlightContrastScale() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.LocalExposureHighlightContrastScale;
}

void ASceneCaptureSensor::SetShadowContrastScale(float ShadowContrastScale)
{
  check(CaptureComponent2D != nullptr);
  CaptureComponent2D->PostProcessSettings.LocalExposureShadowContrastScale = ShadowContrastScale;
}

float ASceneCaptureSensor::GetShadowContrastScale() const
{
  check(CaptureComponent2D != nullptr);
  return CaptureComponent2D->PostProcessSettings.LocalExposureShadowContrastScale;
}

void ASceneCaptureSensor::UpdatePostProcessConfig(
    FPostProcessConfig &InOutPostProcessConfig)
{
}

bool ASceneCaptureSensor::ApplyPostProcessVolumeToSensor(APostProcessVolume *Origin, ASceneCaptureSensor *Dest, bool bOverrideCurrentCamera)
{
  if (!IsValid(Origin) || !IsValid(Dest))
  {
    return false;
  }

  if (!bOverrideCurrentCamera)
  {
    // Cache postprocesssettings
    float CacheGamma = Dest->GetTargetGamma();
    EAutoExposureMethod CacheAutoExposureMethod = Dest->GetExposureMethod();
    EBloomMethod CacheBloomMethod = Dest->GetBloomMethod();
    UTexture2D *CacheBloomConvolutionTexture = Dest->GetBloomKernelTexture();
    ELocalExposureMethod CacheLocalExposureMethod = Dest->GetLocalExposureMethod();
    FVector4 CacheColorSaturation = Dest->GetColorSaturation();
    FVector4 CacheColorSaturationMidtones = Dest->GetColorSaturationMidtones();
    FVector4 CacheColorSaturationHighlights = Dest->GetColorSaturationHighlights();
    FVector4 CacheColorContrast = Dest->GetColorContrast();
    FVector4 CacheColorContrastMidtones = Dest->GetColorContrastMidtones();
    FVector4 CacheColorContrastHighlights = Dest->GetColorContrastHighlights();
    float CacheDetailStrength = Dest->GetDetailStrength();
    float CacheBlueCorrection = Dest->GetBlueCorrection();
    float CacheAmbientOcclusionIntensity = Dest->GetAOIntensity();
    float CacheAmbientOcclusionRadius = Dest->GetAORadius();
    float CacheFilmGrainIntensity = Dest->GetFilmGrainIntensity();
    float CacheDirtIntensity = Dest->GetDirtMaskIntensity();
    FVector4 CacheGain = Dest->GetGlobalGain();
    float CacheEC = Dest->GetExposureCompensation();
    float CacheSS = Dest->GetShutterSpeed();
    float CacheISO = Dest->GetISO();
    float CacheA = Dest->GetAperture();
    float CacheFD = Dest->GetFocalDistance();
    float CacheDBA = Dest->GetDepthBlurAmount();
    float CacheDBR = Dest->GetDepthBlurRadius();
    float CacheBC = Dest->GetBladeCount();
    float CacheDFMinFStop = Dest->GetDepthOfFieldMinFstop();
    float CacheFS = Dest->GetFilmSlope();
    float CacheFT = Dest->GetFilmToe();
    float CacheFShoulder = Dest->GetFilmShoulder();
    float CacheFBC = Dest->GetFilmBlackClip();
    float CacheFWC = Dest->GetFilmWhiteClip();
    float CacheEMinB = Dest->GetExposureMinBrightness();
    float CacheEMaxB = Dest->GetExposureMaxBrightness();
    float CacheESDown = Dest->GetExposureSpeedDown();
    float CacheESUp = Dest->GetExposureSpeedUp();
    float CacheCC = Dest->GetExposureCalibrationConstant();
    float CacheMBI = Dest->GetMotionBlurIntensity();
    float CacheMBMaxD = Dest->GetMotionBlurMaxDistortion();
    float CacheMBMinOSS = Dest->GetMotionBlurMinObjectScreenSize();
    float CacheLFI = Dest->GetLensFlareIntensity();
    float CacheBI = Dest->GetBloomIntensity();
    float CacheWTemp = Dest->GetWhiteTemp();
    float CacheWTint = Dest->GetWhiteTint();
    float CacheCAI = Dest->GetChromAberrIntensity();
    float CacheCAO = Dest->GetChromAberrOffset();

    Dest->CaptureComponent2D->PostProcessSettings = Origin->Settings;

    Dest->SetLocalExposureMethod(CacheLocalExposureMethod);
    Dest->SetColorSaturation(CacheColorSaturation);
    Dest->SetColorSaturationMidtones(CacheColorSaturationMidtones);
    Dest->SetColorSaturationHighlights(CacheColorSaturationHighlights);
    Dest->SetColorContrast(CacheColorContrast);
    Dest->SetColorContrastMidtones(CacheColorContrastMidtones);
    Dest->SetColorContrastHighlights(CacheColorContrastHighlights);
    Dest->SetAOIntensity(CacheAmbientOcclusionIntensity);
    Dest->SetAORadius(CacheAmbientOcclusionRadius);
    Dest->SetBloomMethod(CacheBloomMethod);
    Dest->SetBloomConvolutionTexture(CacheBloomConvolutionTexture);
    Dest->SetDetailStrength(CacheDetailStrength);
    Dest->SetBlueCorrection(CacheBlueCorrection);
    Dest->SetFilmGrainIntensity(CacheFilmGrainIntensity);
    Dest->SetDirtMaskIntensity(CacheDirtIntensity);
    Dest->SetGlobalGain(CacheGain);
    Dest->SetTargetGamma(CacheGamma);
    Dest->SetExposureMethod(CacheAutoExposureMethod);
    Dest->SetExposureCompensation(CacheEC);
    Dest->SetShutterSpeed(CacheSS);
    Dest->SetISO(CacheISO);
    Dest->SetAperture(CacheA);
    Dest->SetFocalDistance(CacheFD);
    Dest->SetDepthBlurAmount(CacheDBA);
    Dest->SetDepthBlurRadius(CacheDBR);
    Dest->SetBladeCount(CacheBC);
    Dest->SetDepthOfFieldMinFstop(CacheDFMinFStop);
    Dest->SetFilmSlope(CacheFS);
    Dest->SetFilmToe(CacheFT);
    Dest->SetFilmShoulder(CacheFShoulder);
    Dest->SetFilmBlackClip(CacheFBC);
    Dest->SetFilmWhiteClip(CacheFWC);
    Dest->SetExposureMinBrightness(CacheEMinB);
    Dest->SetExposureMaxBrightness(CacheEMaxB);
    Dest->SetExposureSpeedDown(CacheESDown);
    Dest->SetExposureSpeedUp(CacheESUp);
    Dest->SetExposureCalibrationConstant(CacheCC);
    Dest->SetMotionBlurIntensity(CacheMBI);
    Dest->SetMotionBlurMaxDistortion(CacheMBMaxD);
    Dest->SetMotionBlurMinObjectScreenSize(CacheMBMinOSS);
    Dest->SetLensFlareIntensity(CacheLFI);
    Dest->SetBloomIntensity(CacheBI);
    Dest->SetWhiteTemp(CacheWTemp);
    Dest->SetWhiteTint(CacheWTint);
    Dest->SetChromAberrIntensity(CacheCAI);
    Dest->SetChromAberrOffset(CacheCAO);
  }
  else
  {
    Dest->CaptureComponent2D->PostProcessSettings = Origin->Settings;
  }

  return true;
}

void ASceneCaptureSensor::EnqueueRenderSceneImmediate()
{
  TRACE_CPUPROFILER_EVENT_SCOPE(ASceneCaptureSensor::EnqueueRenderSceneImmediate);
  // Show-only mode: refresh the actor list (only rescans when the world's
  // actor count changed) and push it into the capture component so actors
  // spawned since the last capture are included.
  if (ShowOnlyFilter.IsEnabled())
  {
    ShowOnlyFilter.Refresh(GetWorld(), &GetEpisode());
    ShowOnlyFilter.ApplyTo(*CaptureComponent2D);
  }
  if (NumCaptures < CVarCarlaCameraSpawnCameraCuts.GetValueOnGameThread())
  {
    // Reset by the renderer after the capture.
    CaptureComponent2D->bCameraCutThisFrame = true;
    ++NumCaptures;
  }
  // Creates an snapshot of the scene, requieres bCaptureEveryFrame = false.
#ifdef CARLA_HAS_GBUFFER_API
  CaptureSceneExtended();
#else
  GetCaptureComponent2D()->CaptureScene();
#endif
}

void ASceneCaptureSensor::BeginPlay()
{
  using namespace SceneCaptureSensor_local_ns;

  // Determine the gamma of the player.
  const bool bInForceLinearGamma = !bEnablePostProcessingEffects;

  CaptureRenderTarget->InitCustomFormat(
      ImageWidth,
      ImageHeight,
      bEnable16BitFormat ? PF_FloatRGBA : PF_B8G8R8A8,
      bInForceLinearGamma);

  if (bEnablePostProcessingEffects)
  {
    CaptureRenderTarget->TargetGamma = TargetGamma;
  }

  check(IsValid(CaptureComponent2D) && IsValidChecked(CaptureComponent2D));

  CaptureComponent2D->Deactivate();
  CaptureComponent2D->TextureTarget = CaptureRenderTarget;

  // Optional DLSS upscaling: render the capture at a fraction of the target
  // resolution and let the engine's scene-capture temporal upscaler (DLSS
  // Super Resolution, bilinear fallback on non-NVIDIA hardware) fill the
  // render target. The render target itself stays at ImageWidth x ImageHeight,
  // so client-visible output resolution is unchanged.
  // Without temporal AA this falls back to spatial interpolation, which
  // corrupts packed depth and label bytes. Keep those captures native.
  CaptureComponent2D->CaptureScreenPercentage =
      bEnableDLSSUpscale && bEnablePostProcessingEffects
          ? FMath::Clamp(DLSSScreenPercentage, 25.0f, 100.0f)
          : 100.0f;
  if (bEnableDLSSUpscale && !bEnablePostProcessingEffects && DLSSScreenPercentage < 100.0f)
  {
    UE_LOG(LogCarla, Warning, TEXT(
        "%s: ignoring DLSS scaling without post-processing to preserve native sensor values."),
        *GetName());
  }

  // Call derived classes to set up their things.
  SetUpSceneCaptureComponent(*CaptureComponent2D);

  // The capture component's own settings assert bOverride_ on every camera
  // field (SetCameraDefaultOverrides), so map post-process volumes never blend
  // into sensor renders and sensors don't match the main viewport. Absorb the
  // map's enabled unbound PostProcessVolume here; the cache logic inside
  // ApplyPostProcessVolumeToSensor keeps the camera attributes configured
  // through the sensor API (exposure, film curve, DoF, ...) authoritative.
  {
    int32 VolumeCount = 0;
    bool bApplied = false;
    for (TActorIterator<APostProcessVolume> It(GetWorld()); It; ++It)
    {
      APostProcessVolume *Volume = *It;
      ++VolumeCount;
      if (!bApplied && bEnablePostProcessingEffects &&
          IsValid(Volume) && Volume->bEnabled && Volume->bUnbound)
      {
        ApplyPostProcessVolumeToSensor(Volume, this, false);
        UE_LOG(LogCarla, Log, TEXT("%s: absorbed map post-process volume %s"),
            *GetName(), *Volume->GetName());
        bApplied = true;
      }
    }
    if (!bApplied && VolumeCount > 0)
    {
      UE_LOG(LogCarla, Verbose, TEXT(
          "%s: no map post-process volume absorbed (bEnablePP=%d, volumes in world=%d)"),
          *GetName(), bEnablePostProcessingEffects ? 1 : 0, VolumeCount);
    }
  }

  CaptureComponent2D->CaptureSource = ESceneCaptureSource::SCS_FinalToneCurveHDR;

  CaptureComponent2D->UpdateContent();
  CaptureComponent2D->Activate();

  // Nudge texture streaming priority at the new sensor's location so
  // a freshly attached camera does not stall the first few captures
  // waiting for its local region to reach full mip. One-shot 2-second
  // duration fades out naturally; permanent hints would widen the
  // priority surface on multi-camera dataset runs (N sensors = N
  // permanent streaming sources).
  IStreamingManager::Get().AddViewLocation(
      GetActorLocation(),
      /*BoostFactor=*/ 1.5f,
      /*bOverrideLocation=*/ true,
      /*Duration=*/ 2.0f);

  auto PostProcessConfig = FPostProcessConfig(
      CaptureComponent2D->PostProcessSettings,
      CaptureComponent2D->ShowFlags);
  PostProcessConfig.UpdateFromSceneCaptureComponent2D(*CaptureComponent2D);
  PostProcessConfig.EnablePostProcessingEffects(ArePostProcessingEffectsEnabled());
  UpdatePostProcessConfig(PostProcessConfig);
  CaptureComponent2D->ShowFlags = PostProcessConfig.EngineShowFlags;
  CaptureComponent2D->PostProcessSettings = PostProcessConfig.PostProcessSettings;
#ifndef CARLA_HAS_GBUFFER_API
  // Clouds (up to ~14 ms of GPU per 1080p camera) only reach scene colour; with SkyLighting on, this view would capture a cloud-less sky light for every camera.
  if (!ReadsSceneColor() && !CaptureComponent2D->ShowFlags.SkyLighting)
    CaptureComponent2D->ShowFlags.SetCloud(false);
#endif

  // Exposure-linked motion blur (UpdateExposureMotionBlur) manages the flag
  // itself; otherwise motion blur stays off below 1080p as before.
  if ((ImageWidth < 1920 || ImageHeight < 1080) &&
      (CVarCarlaCameraExposureMotionBlur.GetValueOnGameThread() == 0 || !ArePostProcessingEffectsEnabled()))
    CaptureComponent2D->ShowFlags.SetMotionBlur(false);

  // This ensures the camera is always spawning the raindrops in case the
  // weather was previously set to have rain.
  auto Weather = GetEpisode().GetWeather();
  if (Weather != nullptr)
    Weather->NotifyWeather(this);

  ReadbackPool = MakeShared<FRHIGPUReadbackPool, ESPMode::ThreadSafe>(
      TEXT("SceneCaptureReadback"));

  Super::BeginPlay();
}

bool ASceneCaptureSensor::IsAnyGBufferClientListening() const
{
#ifdef CARLA_HAS_GBUFFER_API
  const auto HasListener = [](const auto &GBufferEntry)
  {
    return GBufferEntry.Stream.AreClientsListening();
  };
  const auto &GBuffers = CameraGBuffers;
  return
      HasListener(GBuffers.SceneColor) ||
      HasListener(GBuffers.SceneDepth) ||
      HasListener(GBuffers.SceneStencil) ||
      HasListener(GBuffers.GBufferA) ||
      HasListener(GBuffers.GBufferB) ||
      HasListener(GBuffers.GBufferC) ||
      HasListener(GBuffers.GBufferD) ||
      HasListener(GBuffers.GBufferE) ||
      HasListener(GBuffers.GBufferF) ||
      HasListener(GBuffers.Velocity) ||
      HasListener(GBuffers.SSAO) ||
      HasListener(GBuffers.CustomDepth) ||
      HasListener(GBuffers.CustomStencil);
#else
  return false;
#endif
}

bool ASceneCaptureSensor::ShouldCaptureThisFrame()
{
  // A process without an RHI (-nullrhi) never creates the capture render
  // target. Its cameras are rendered by a Multi-GPU secondary, so skip the
  // capture even when a local listener (for example ROS 2) is active.
  if (!FApp::CanEverRender())
  {
    return false;
  }
  if (CVarCarlaCameraForceAllGBuffers.GetValueOnAnyThread() > 0)
  {
    return true;
  }
  return AreClientsListening() || IsAnyGBufferClientListening();
}

void ASceneCaptureSensor::PrePhysTick(float DeltaSeconds)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(ASceneCaptureSensor::PrePhysTick);
  Super::PrePhysTick(DeltaSeconds);

  if (!ShouldCaptureThisFrame())
  {
    return;
  }

  const float FOVRadians = FMath::DegreesToRadians(CaptureComponent2D->FOVAngle);
  const float HalfTan = FMath::Tan(0.5f * FOVRadians);
  const float StreamingBoundingRadius =
      HalfTan > 0.0f ? ImageWidth / HalfTan : static_cast<float>(ImageWidth);
  IStreamingManager::Get().AddViewInformation(
      CaptureComponent2D->GetComponentLocation(),
      ImageWidth,
      StreamingBoundingRadius);
}

void ASceneCaptureSensor::PostPhysTick(UWorld *World, ELevelTick TickType, float DeltaTime)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(ASceneCaptureSensor::PostPhysTick);
  Super::PostPhysTick(World, TickType, DeltaTime);

  if (!ShouldCaptureThisFrame())
  {
    return;
  }
  UpdateExposureMotionBlur(World, DeltaTime);
  UpdateExposureBloom();
  EnqueueRenderSceneImmediate();
}

void ASceneCaptureSensor::UpdateExposureMotionBlur(UWorld *World, float DeltaTime)
{
  // Simulation time between two captures of this sensor: the motion vectors
  // span it (the view state keeps the previous capture's matrices).
  const double Now = World != nullptr ? World->GetTimeSeconds() : 0.0;
  const float Interval = LastCaptureTime >= 0.0 && Now > LastCaptureTime
      ? static_cast<float>(Now - LastCaptureTime)
      : FMath::Max(DeltaTime, 1e-3f);
  LastCaptureTime = Now;

  if (!ArePostProcessingEffectsEnabled() || CVarCarlaCameraExposureMotionBlur.GetValueOnGameThread() == 0)
  {
    return;
  }
  FSceneViewStateInterface *ViewState = CaptureComponent2D->GetViewState(0);
  const float Exposure = ViewState != nullptr ? ViewState->GetLastEyeAdaptationExposure() : 0.0f;
  if (!(Exposure > 0.0f) || !FMath::IsFinite(Exposure))
  {
    return;  // no eye adaptation readback yet (first frames)
  }
  const float FNumber = FMath::Max(CVarCarlaCameraFNumber.GetValueOnGameThread(), 0.5f);
  const float MinSeconds = FMath::Max(CVarCarlaCameraMinExposureMs.GetValueOnGameThread(), 0.0f) * 1e-3f;
  const float MaxSeconds = FMath::Max(CVarCarlaCameraMaxExposureMs.GetValueOnGameThread() * 1e-3f, MinSeconds);
  ExposureSeconds = FMath::Clamp(FNumber * FNumber * 1.2f * Exposure, MinSeconds, MaxSeconds);

  FPostProcessSettings &Settings = CaptureComponent2D->PostProcessSettings;
  Settings.bOverride_MotionBlurAmount = true;
  Settings.MotionBlurAmount = FMath::Clamp(ExposureSeconds / FMath::Max(Interval, 1e-3f), 0.0f, 1.0f);
  // 0 = follow the render rate, so the blur length does not depend on how
  // fast the simulator runs in wall-clock time (a fixed target FPS scales it
  // by target / real delta, wrong in synchronous mode).
  Settings.bOverride_MotionBlurTargetFPS = true;
  Settings.MotionBlurTargetFPS = 0;
  CaptureComponent2D->ShowFlags.SetMotionBlur(Settings.MotionBlurAmount > 0.001f);

  if (CVarCarlaCameraExposureLog.GetValueOnGameThread() != 0)
  {
    UE_LOG(LogCarla, Log, TEXT("%s exposure %.4g (EV100 %.2f) -> %.3f ms, interval %.1f ms, motion blur %.3f"),
        *GetName(), Exposure, FMath::Log2(1.0f / (1.2f * Exposure)), ExposureSeconds * 1e3f, Interval * 1e3f,
        Settings.MotionBlurAmount);
  }
}

void ASceneCaptureSensor::UpdateExposureBloom()
{
  FPostProcessSettings &Settings = CaptureComponent2D->PostProcessSettings;

  // Anything that set the intensities since the last capture (a profile, an
  // attribute, set_bloom_intensity) becomes the new base.
  if (Settings.BloomIntensity != BloomIntensityApplied)
  {
    BloomIntensityBase = Settings.BloomIntensity;
  }
  if (Settings.LensFlareIntensity != LensFlareIntensityApplied)
  {
    LensFlareIntensityBase = Settings.LensFlareIntensity;
  }

  float Scale = 1.0f;
  float EV100 = 0.0f;
  if (ArePostProcessingEffectsEnabled() && CVarCarlaCameraExposureBloom.GetValueOnGameThread() != 0)
  {
    FSceneViewStateInterface *ViewState = CaptureComponent2D->GetViewState(0);
    const float Exposure = ViewState != nullptr ? ViewState->GetLastEyeAdaptationExposure() : 0.0f;
    if (Exposure > 0.0f && FMath::IsFinite(Exposure))
    {
      EV100 = FMath::Log2(1.0f / (1.2f * Exposure));
      const float NightEV = CVarCarlaCameraBloomNightEV100.GetValueOnGameThread();
      const float DayEV = FMath::Max(CVarCarlaCameraBloomDayEV100.GetValueOnGameThread(), NightEV + 0.01f);
      const float Day = FMath::SmoothStep(0.0f, 1.0f, (EV100 - NightEV) / (DayEV - NightEV));
      const float DayScale = FMath::Clamp(CVarCarlaCameraBloomDayScale.GetValueOnGameThread(), 0.0f, 1.0f);
      Scale = FMath::Lerp(1.0f, DayScale, Day);
    }
  }

  Settings.BloomIntensity = BloomIntensityBase * Scale;
  Settings.LensFlareIntensity = LensFlareIntensityBase * Scale;
  BloomIntensityApplied = Settings.BloomIntensity;
  LensFlareIntensityApplied = Settings.LensFlareIntensity;

  if (CVarCarlaCameraExposureLog.GetValueOnGameThread() != 0)
  {
    UE_LOG(LogCarla, Log, TEXT("%s EV100 %.2f -> bloom %.3f (base %.3f), lens flare %.3f"),
        *GetName(), EV100, Settings.BloomIntensity, BloomIntensityBase, Settings.LensFlareIntensity);
  }
}

void ASceneCaptureSensor::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
  Super::EndPlay(EndPlayReason);

  if (CaptureRenderTarget)
  {
    CaptureRenderTarget->ReleaseResource();
  }
  // Free the persistent view state (Lumen scene, TSR history...) now instead
  // of at the next garbage collection; see USceneCaptureComponent2D_CARLA.
  if (CaptureComponent2D)
  {
    FlushRenderingCommands();
    CaptureComponent2D->Deactivate();
    CaptureComponent2D->ReleaseViewStates();
  }
  // Drop the sensor's strong ref. Any in-flight AsyncTask still holds a copy
  // of the shared_ptr, so the pool dies with the last consuming task.
  ReadbackPool.Reset();
  // SCENE_CAPTURE_COUNTER intentionally not reset: monotonic across the
  // process lifetime so subobject names assigned to the next sensor do not
  // collide with any sibling sensor still alive on that suffix.
}

#ifdef CARLA_HAS_GBUFFER_API

constexpr const TCHAR *GBufferNames[] =
    {
        TEXT("SceneColor"),
        TEXT("SceneDepth"),
        TEXT("SceneStencil"),
        TEXT("GBufferA"),
        TEXT("GBufferB"),
        TEXT("GBufferC"),
        TEXT("GBufferD"),
        TEXT("GBufferE"),
        TEXT("GBufferF"),
        TEXT("Velocity"),
        TEXT("SSAO"),
        TEXT("CustomDepth"),
        TEXT("CustomStencil"),
};

template <EGBufferTextureID ID, typename T>
static void CheckGBufferStream(T &GBufferStream, FGBufferRequest &GBuffer)
{
  const bool bForceAll = CVarCarlaCameraForceAllGBuffers.GetValueOnAnyThread() > 0;
  GBufferStream.bIsUsed = bForceAll || GBufferStream.Stream.AreClientsListening();
  if (GBufferStream.bIsUsed)
    GBuffer.MarkAsRequested(ID);
}

static uint64 Prior = 0;

void ASceneCaptureSensor::CaptureSceneExtended()
{
  // Fast path: no GBuffer client subscribed (and the force-all CVar off)
  // means every CheckGBufferStream below would no-op and we would fall
  // through to CaptureScene() anyway. Skip the per-frame FGBufferRequest
  // allocation and the 13 stream-listener checks.
  if (!IsAnyGBufferClientListening() &&
      CVarCarlaCameraForceAllGBuffers.GetValueOnAnyThread() <= 0)
  {
    CaptureComponent2D->CaptureScene();
    return;
  }

  auto GBufferPtr = MakeUnique<FGBufferRequest>();
  auto &GBuffer = *GBufferPtr;

  CheckGBufferStream<EGBufferTextureID::SceneColor>(CameraGBuffers.SceneColor, GBuffer);
  CheckGBufferStream<EGBufferTextureID::SceneDepth>(CameraGBuffers.SceneDepth, GBuffer);
  CheckGBufferStream<EGBufferTextureID::SceneStencil>(CameraGBuffers.SceneStencil, GBuffer);
  CheckGBufferStream<EGBufferTextureID::GBufferA>(CameraGBuffers.GBufferA, GBuffer);
  CheckGBufferStream<EGBufferTextureID::GBufferB>(CameraGBuffers.GBufferB, GBuffer);
  CheckGBufferStream<EGBufferTextureID::GBufferC>(CameraGBuffers.GBufferC, GBuffer);
  CheckGBufferStream<EGBufferTextureID::GBufferD>(CameraGBuffers.GBufferD, GBuffer);
  CheckGBufferStream<EGBufferTextureID::GBufferE>(CameraGBuffers.GBufferE, GBuffer);
  CheckGBufferStream<EGBufferTextureID::GBufferF>(CameraGBuffers.GBufferF, GBuffer);
  CheckGBufferStream<EGBufferTextureID::Velocity>(CameraGBuffers.Velocity, GBuffer);
  CheckGBufferStream<EGBufferTextureID::SSAO>(CameraGBuffers.SSAO, GBuffer);
  CheckGBufferStream<EGBufferTextureID::CustomDepth>(CameraGBuffers.CustomDepth, GBuffer);
  CheckGBufferStream<EGBufferTextureID::CustomStencil>(CameraGBuffers.CustomStencil, GBuffer);

  if (GBufferPtr->DesiredTexturesMask == 0)
  {
    // Creates an snapshot of the scene, requieres bCaptureEveryFrame = false.
    CaptureComponent2D->CaptureScene();
    return;
  }

  if (Prior != GBufferPtr->DesiredTexturesMask)
    UE_LOG(LogCarla, Verbose, TEXT("GBuffer selection changed (%llu)."), GBufferPtr->DesiredTexturesMask);

  Prior = GBufferPtr->DesiredTexturesMask;
  GBufferPtr->OwningActor = CaptureComponent2D->GetViewOwner();

  // Flipping ShowFlags.TemporalAA per-frame (pre-UE5 workaround) destroys the
  // TSR history every capture. Leave temporal state alone; users needing
  // jitter-free GBuffer output can set r.AntiAliasingMethod 2 (FXAA) globally.
  CaptureComponent2D->CaptureSceneWithGBuffer(GBuffer);

  AsyncTask(ENamedThreads::AnyHiPriThreadNormalTask, [this, GBuffer = MoveTemp(GBufferPtr)]() mutable
            { SendGBufferTextures(*GBuffer); });
}

void ASceneCaptureSensor::SendGBufferTextures(FGBufferRequest &GBuffer)
{
  SendGBufferTexturesInternal(*this, GBuffer);
}

#endif

// =============================================================================
// -- Local static functions implementations -----------------------------------
// =============================================================================

namespace SceneCaptureSensor_local_ns
{

  static void SetCameraDefaultOverrides(USceneCaptureComponent2D &CaptureComponent2D)
  {
    auto &PostProcessSettings = CaptureComponent2D.PostProcessSettings;

    PostProcessSettings.bOverride_ColorSaturationMidtones = true;
    PostProcessSettings.bOverride_ColorContrastMidtones = true;
    PostProcessSettings.bOverride_ColorSaturationHighlights = true;
    PostProcessSettings.bOverride_ColorContrastHighlights = true;
    PostProcessSettings.bOverride_AutoExposureMethod = true;
    PostProcessSettings.bOverride_ColorGain = true;
    PostProcessSettings.bOverride_LocalExposureMethod = true;
    PostProcessSettings.bOverride_BlueCorrection = true;
    PostProcessSettings.bOverride_FilmGrainIntensity = true;
    PostProcessSettings.bOverride_AmbientOcclusionIntensity = true;
    PostProcessSettings.bOverride_AmbientOcclusionRadius = true;
    PostProcessSettings.bOverride_BloomMethod = true;
    PostProcessSettings.bOverride_BloomDirtMaskIntensity = true;
    PostProcessSettings.bOverride_BloomConvolutionTexture = true;
    PostProcessSettings.bOverride_AutoExposureBias = true;
    PostProcessSettings.bOverride_CameraShutterSpeed = true;
    PostProcessSettings.bOverride_CameraISO = true;
    PostProcessSettings.bOverride_DepthOfFieldFstop = true;
    PostProcessSettings.bOverride_DepthOfFieldFocalDistance = true;
    PostProcessSettings.bOverride_DepthOfFieldDepthBlurAmount = true;
    PostProcessSettings.bOverride_DepthOfFieldDepthBlurRadius = true;
    PostProcessSettings.bOverride_DepthOfFieldMinFstop = true;
    PostProcessSettings.bOverride_DepthOfFieldBladeCount = true;
    PostProcessSettings.bOverride_DepthOfFieldSensorWidth = true;
    PostProcessSettings.bOverride_FilmSlope = true;
    PostProcessSettings.bOverride_FilmToe = true;
    PostProcessSettings.bOverride_FilmShoulder = true;
    PostProcessSettings.bOverride_FilmBlackClip = true;
    PostProcessSettings.bOverride_FilmWhiteClip = true;
    PostProcessSettings.bOverride_AutoExposureMinBrightness = true;
    PostProcessSettings.bOverride_AutoExposureMaxBrightness = true;
    PostProcessSettings.bOverride_AutoExposureSpeedDown = true;
    PostProcessSettings.bOverride_AutoExposureSpeedUp = true;
    PostProcessSettings.bOverride_AutoExposureCalibrationConstant_DEPRECATED = true;
    PostProcessSettings.bOverride_TemperatureType = true;
    PostProcessSettings.bOverride_MotionBlurAmount = true;
    PostProcessSettings.bOverride_MotionBlurMax = true;
    PostProcessSettings.bOverride_MotionBlurPerObjectSize = true;
    PostProcessSettings.bOverride_LensFlareIntensity = true;
    PostProcessSettings.bOverride_BloomIntensity = true;
    PostProcessSettings.bOverride_WhiteTemp = true;
    PostProcessSettings.bOverride_WhiteTint = true;
    PostProcessSettings.bOverride_SceneFringeIntensity = true;
    PostProcessSettings.bOverride_ChromaticAberrationStartOffset = true;
    PostProcessSettings.bOverride_ColorSaturation = true;
    PostProcessSettings.bOverride_ColorContrast = true;
    PostProcessSettings.bOverride_ColorGamma = true;
    PostProcessSettings.bOverride_ColorGammaHighlights = true;
    PostProcessSettings.bOverride_ToneCurveAmount = true;
    PostProcessSettings.bOverride_SceneColorTint = true;
    PostProcessSettings.bOverride_VignetteIntensity = true;
    PostProcessSettings.bOverride_LocalExposureHighlightContrastScale = true;
    PostProcessSettings.bOverride_LocalExposureShadowContrastScale = true;

    PostProcessSettings.bOverride_DynamicGlobalIlluminationMethod = true;
    PostProcessSettings.DynamicGlobalIlluminationMethod = EDynamicGlobalIlluminationMethod::Lumen;
    PostProcessSettings.bOverride_LumenSceneLightingQuality = true;
    PostProcessSettings.LumenSceneLightingQuality = 1.0f;
    PostProcessSettings.bOverride_LumenSceneDetail = true;
    PostProcessSettings.LumenSceneDetail = 1.0f;
    PostProcessSettings.bOverride_LumenSceneViewDistance = true;
    PostProcessSettings.LumenSceneViewDistance = 20000.0f;
    PostProcessSettings.bOverride_LumenFinalGatherQuality = true;
    PostProcessSettings.LumenFinalGatherQuality = 1.0f;
    PostProcessSettings.bOverride_LumenMaxTraceDistance = true;
    PostProcessSettings.LumenMaxTraceDistance = 20000.0f;
    PostProcessSettings.bOverride_LumenSurfaceCacheResolution = true;
    PostProcessSettings.LumenSurfaceCacheResolution = 1.0f;
    PostProcessSettings.bOverride_LumenSceneLightingUpdateSpeed = true;
    PostProcessSettings.LumenSceneLightingUpdateSpeed = 1.0f;
    PostProcessSettings.bOverride_LumenFinalGatherLightingUpdateSpeed = true;
    PostProcessSettings.LumenFinalGatherLightingUpdateSpeed = 1.0f;
    PostProcessSettings.bOverride_LumenDiffuseColorBoost = true;
    PostProcessSettings.LumenDiffuseColorBoost = 1.0f;
    PostProcessSettings.bOverride_LumenSkylightLeaking = true;
    PostProcessSettings.LumenSkylightLeaking = 0.1f;
    PostProcessSettings.bOverride_LumenFullSkylightLeakingDistance = true;
    PostProcessSettings.LumenFullSkylightLeakingDistance = 1000.0f;
    PostProcessSettings.bOverride_ReflectionMethod = true;
    PostProcessSettings.ReflectionMethod = EReflectionMethod::Lumen;
    PostProcessSettings.bOverride_LumenReflectionQuality = true;
    PostProcessSettings.LumenReflectionQuality = 1.0f;
    PostProcessSettings.bOverride_LumenRayLightingMode = true;
    PostProcessSettings.LumenRayLightingMode = ELumenRayLightingModeOverride::Default;
    PostProcessSettings.bOverride_LumenFrontLayerTranslucencyReflections = true;
    PostProcessSettings.LumenFrontLayerTranslucencyReflections = true;
    PostProcessSettings.bOverride_LumenMaxReflectionBounces = true;
    PostProcessSettings.LumenMaxReflectionBounces = 3;
  }
} // namespace SceneCaptureSensor_local_ns
