# F.A.Q.

Some of the most common issues regarding CARLA installation and builds are listed here. Some more can be found in the [GitHub issues](https://github.com/carla-simulator/carla/issues?utf8=%E2%9C%93&q=label%3Aquestion+) for the project. In case you don't find your doubt listed here, have a look in [GitHub Discussions](https://github.com/carla-simulator/carla/discussions) and feel free to ask there.

<div class="build-buttons">
<p>
<a href="https://github.com/carla-simulator/carla/discussions" target="_blank" class="btn btn-neutral" title="Go to CARLA's GitHub Discussions">
GitHub Discussions</a>
</p>
</div>

- [__System requirements__](#system-requirements)
- [__Linux build__](#linux-build)
- [__Windows build__](#windows-build)
- [__Running CARLA__](#running-carla)
- [__Other__](#other)

---

## System requirements

* [Expected disk space to build CARLA.](#expected-disk-space-to-build-carla)
* [Recommended hardware to run CARLA.](#recommended-hardware-to-run-carla)

---

## Linux build

* ["CarlaUnreal.sh" script does not appear when downloading from GitHub.](#carlaunrealsh-script-does-not-appear-when-downloading-from-github)
* [The editor does not build or does not open on Linux.](#the-editor-does-not-build-or-does-not-open-on-linux)
* [Cloning the Unreal Engine repository shows an error.](#cloning-the-unreal-engine-repository-shows-an-error)

---

## Windows build

* ["CarlaUnreal.exe" does not appear when downloading from GitHub.](#carlaunrealexe-does-not-appear-when-downloading-from-github)
* [CarlaUnreal could not be compiled.](#carlaunreal-could-not-be-compiled)
* [CMake or compiler errors on Windows.](#cmake-or-compiler-errors-on-windows)
* [The editor does not build or does not open on Windows.](#the-editor-does-not-build-or-does-not-open-on-windows)
* [Modules are missing or built with a different engine version.](#modules-are-missing-or-built-with-a-different-engine-version)

---

## Running CARLA

* [Low FPS rate when running the server in Unreal Editor.](#low-fps-rate-when-running-the-server-in-unreal-editor)
* [Can't run a script.](#cant-run-a-script)
* [Connect to the simulator while running within Unreal Editor.](#connect-to-the-simulator-while-running-within-unreal-editor)
* [Can't run CARLA neither binary nor source build.](#cant-run-carla-neither-binary-nor-source-build)
* [ImportError: DLL load failed while importing libcarla: %1 is not a valid Win32 app.](#importerror-dll-load-failed-while-importing-libcarla-1-is-not-a-valid-win32-app)
* [ImportError: No module named 'carla'](#importerror-no-module-named-carla)
* [AttributeError: module 'carla' has no attribute 'Client' when running a script.](#attributeerror-module-carla-has-no-attribute-client-when-running-a-script)
* [Cannot run example scripts or "RuntimeError: rpc::rpc_error during call in function version".](#cannot-run-example-scripts-or-runtimeerror-rpcrpc_error-during-call-in-function-version)
* [CARLA server failed to start on RPC port 2000.](#carla-server-failed-to-start-on-rpc-port-2000)

---

## Other

* [Create a binary version of CARLA.](#create-a-binary-version-of-carla)
* [Packaging stops at "Reading oplog from Zen".](#packaging-stops-at-reading-oplog-from-zen)
* [Can I package CARLA for Windows on a Linux machine and vice versa?](#can-i-package-carla-for-windows-on-a-linux-machine-and-vice-versa)
* [How do I uninstall the CARLA client library?](#how-do-i-uninstall-the-carla-client-library)

---

## System requirements
<!-- ======================================================================= -->

###### Expected disk space to build CARLA.

> Plan for about 225 GB with the Unreal Engine 5.8 fork, plus about 30 GB for each package you build. Setting `CARLA_UNREAL_ENGINE_PATH` to an existing build of the engine skips the engine build and its disk space. See the [Linux](build_linux_ue5.md) and [Windows](build_windows_ue5.md) build guides.

<!-- ======================================================================= -->

###### Recommended hardware to run CARLA.

> CARLA is a performance demanding software and needs a dedicated GPU. As a reference, a server started with `-game` on Town10HD_Opt uses about 8 GB of video memory, and the Unreal Editor with the same map loaded about 15 GB, so the editor and a server do not fit together on a 24 GB card.
>
> Take a look at [Unreal Engine's hardware and software specifications](https://dev.epicgames.com/documentation/en-us/unreal-engine/hardware-and-software-specifications-for-unreal-engine).

---

## Linux build
<!-- ======================================================================= -->
###### "CarlaUnreal.sh" script does not appear when downloading from GitHub.

> There is no `CarlaUnreal.sh` script in the source version of CARLA. Follow the [build instructions](build_linux_ue5.md) to build CARLA from source.
>
> To run CARLA using `CarlaUnreal.sh`, follow the [quick start installation](start_quickstart.md), or [build a package](#create-a-binary-version-of-carla).

<!-- ======================================================================= -->

###### The editor does not build or does not open on Linux.

> Many different issues show up as a failing `cmake --build Build --target launch`. These are the most likely reasons:
>
> * __Use the CARLA fork of Unreal Engine 5.8.__ CARLA does not build against a stock engine. Check that `CARLA_UNREAL_ENGINE_PATH` points at a build of the `ue58-dev-carla` branch of the fork, and that its editor starts on its own.
> * __Set `CARLA_UNREAL_ENGINE_PATH` for every shell.__ Add `export CARLA_UNREAL_ENGINE_PATH=<path_to_the_engine>` to `~/.bashrc` or `~/.profile`, otherwise it has to be set in the terminal before configuring a new build directory.
> * __Download the content.__ The server will not run without it. The content repository has to be cloned into `Unreal/CarlaUnreal/Content/Carla`.
> * __Set the DLSS SDK.__ The CMake configure step looks for the NVIDIA DLSS SDK in `DLSS_SDK`, then in `~/SDKs/DLSS` (where `CarlaSetup.sh` fetches it), clones it there if it is missing, and stops with "Could not resolve the NVIDIA DLSS SDK" if that fails. Configure with `-DCARLA_DLSS_SDK_PATH=disabled` to build CARLA without it. A build of the project outside CARLA's CMake fails with "DLSS_SDK is not set" unless `DLSS_SDK` points at the SDK, or is `disabled` to opt out.
> * __Configure before building.__ Run `cmake -G Ninja -S . -B Build --toolchain=$PWD/CMake/Toolchain.cmake -DCMAKE_BUILD_TYPE=Release -DENABLE_ROS2=ON` once, and run every build command against that same `Build` directory. A preset (`cmake --preset <name>`) builds into `Build/<name>` instead.
> * __Check the system.__ The UE5 version of CARLA supports Ubuntu 22.04 and 24.04, and cannot be built on an external disk.
> * __Check dependencies.__ `bash Util/SetupUtils/InstallPrerequisites.sh --python-path=python3` installs the same prerequisites as `CarlaSetup.sh`.
>
> Other specific reasons for a system to show conflicts with CARLA may occur. Please post these on [GitHub Discussions](https://github.com/carla-simulator/carla/discussions) so the team can get to know more about them.

<!-- ======================================================================= -->

###### Cloning the Unreal Engine repository shows an error.

> __1. Is the Epic Games account linked to GitHub?__ The engine fork is private. To clone it, create an [Epic Games](https://www.unrealengine.com/en-US/) account and [link it to your GitHub account](https://www.unrealengine.com/en-US/ue-on-github), then accept the invitation to the Epic Games organization on GitHub.
>
> __2. Are the credentials right?__ `CarlaSetup.sh` reads them from `GIT_LOCAL_CREDENTIALS=github_username@github_token`, or, with `--interactive`, git asks for them during the clone. Use a GitHub token, not your password, and use `--interactive` if your username contains an `@`.
>
> __3. Is git properly installed?__ Sometimes an error shows incompatibilities with the `https` protocol. It can be solved by reinstalling git:
>
>      sudo apt-get remove git
>      sudo apt install git git-lfs

---

## Windows build
<!-- ======================================================================= -->

###### "CarlaUnreal.exe" does not appear when downloading from GitHub.

> There is no `CarlaUnreal.exe` executable in the source version of CARLA. Follow the [build instructions](build_windows_ue5.md) to build CARLA from source. To directly get the `CarlaUnreal.exe`, follow the [quick start instructions](start_quickstart.md).

<!-- ======================================================================= -->

###### CarlaUnreal could not be compiled.

> Something went wrong when building CARLA. Rebuild from a terminal to see the first error, which is the one that matters:
>
>      cmake --build Build
>
> If the error comes from the Unreal modules, generate the Visual Studio project files (right-click `Unreal\CarlaUnreal\CarlaUnreal.uproject` and select __Generate Visual Studio project files__), open the solution with Visual Studio 2022 and build it to see the errors in context.

<!-- ======================================================================= -->

###### CMake or compiler errors on Windows.

> CARLA builds with Visual Studio 2022, which `CarlaSetup.bat` installs. Other Visual Studio versions installed side by side can make CMake or the Unreal Build Tool pick the wrong compiler, and show errors such as C2440 or C2672.
>
> With Visual Studio 2022, Unreal Engine 5.8 needs the MSVC toolset 14.38 (14.38.33130 or later) or 14.44.35211 or later, and rejects 14.39 to 14.43 and 14.44 builds older than 14.44.35211. `CarlaSetup.bat` installs the 14.38 toolset only when it installs Visual Studio itself; if Visual Studio 2022 Community, Professional or Enterprise was already there and has neither, update it or add the 14.38 toolset (component `Microsoft.VisualStudio.Component.VC.14.38.17.8.x86.x64`) with the Visual Studio Installer.
>
> Run the build from the __x64 Native Tools Command Prompt for VS 2022__, so that the right compiler is on the path. To keep other versions installed but force Unreal to use 2022, edit `%appdata%\Unreal Engine\UnrealBuildTool\BuildConfiguration.xml`:
>
> ```
> <VCProjectFileGenerator>
>   <Version>VisualStudio2022</Version>
> </VCProjectFileGenerator>
> <WindowsPlatform>
>   <Compiler>VisualStudio2022</Compiler>
> </WindowsPlatform>
> ```

<!-- ======================================================================= -->

###### The editor does not build or does not open on Windows.

> Many different issues show up as a failing `cmake --build Build --target launch`. These are the most likely reasons:
>
> * __Restart the computer.__ There is a lot going on during the Windows setup. Restart and make sure that everything is updated properly.
> * __Use the CARLA fork of Unreal Engine 5.8.__ `CARLA_UNREAL_ENGINE_PATH` must hold the absolute path of the engine build. `CarlaSetup.bat` sets it when it downloads the engine; a setup done by other means may not have.
> * __Download the content.__ The server will not run without it.
> * __Set the DLSS SDK.__ The CMake configure step looks for the NVIDIA DLSS SDK in `DLSS_SDK`, then in `%USERPROFILE%\SDKs\DLSS`, clones it there if it is missing, and stops with "Could not resolve the NVIDIA DLSS SDK" if that fails. Configure with `-DCARLA_DLSS_SDK_PATH=disabled` to build CARLA without it. A build of the project outside CARLA's CMake, such as from Visual Studio, fails with "DLSS_SDK is not set" unless `DLSS_SDK` points at the SDK, or is `disabled` to opt out.
> * __Visual Studio 2022.__ See [CMake or compiler errors on Windows](#cmake-or-compiler-errors-on-windows).
> * __Do not build on an external disk.__ Windows does not give the required permissions there.
>
> Other specific reasons for a system to show conflicts with CARLA may occur. Please post these on [GitHub Discussions](https://github.com/carla-simulator/carla/discussions) so the team can get to know more about them.

<!-- ======================================================================= -->

###### Modules are missing or built with a different engine version.

> Click __Yes__ to rebuild them.

---

## Running CARLA
<!-- ======================================================================= -->

###### Low FPS rate when running the server in Unreal Editor.

> The Unreal Editor goes to a low performance mode when out of focus.
>
> Go to __Edit > Editor Preferences > General > Performance__, and disable the __Use Less CPU when in Background__ option.

<!-- ======================================================================= -->

###### Can't run a script.

> Some scripts have requirements. These are listed in files named `requirements.txt`, in the same path as the script itself. Be sure to check these in order to run the script. The majority of them can be installed with a simple `pip3 install -r requirements.txt` command.
>
> Sometimes on Windows, scripts cannot run with just `> script_name.py`. Try `> python script_name.py`, and make sure to be in the right directory.

<!-- ======================================================================= -->

###### Connect to the simulator while running within Unreal Editor.

> Click on __Play__ and wait until the scene is loaded. At that point, a Python client can connect to the simulator on port 2000 as with the standalone simulator.

<!-- ======================================================================= -->

###### Can't run CARLA neither binary nor source build.

> NVIDIA drivers may be outdated, or the GPU may not support Vulkan (Linux) or DirectX 12 (Windows). Update the drivers first. If the issue is still unresolved, take a look at the [GitHub Discussions](https://github.com/carla-simulator/carla/discussions) and post the specific issue.

<!-- ======================================================================= -->

###### CARLA server SIGABRTs at startup on Linux with an AMD GPU (RADV).

> The server aborts within seconds of launch, before port 2000 opens, with an error like:
>
>      ACO ERROR:
>          In file ../src/amd/compiler/instruction_selection/aco_select_nir_intrinsics.cpp
>          Unimplemented intrinsic instr: @store_deref (...)
>      Signal 6 caught.
>
> UE 5.8 compiles the shader of its ShaderPrint debug facility into SPIR-V that stores to an image object, which the Vulkan specification forbids. RADV (the Vulkan driver for AMD) rejects the invalid module, so the pipeline creation fails and the server aborts. NVIDIA's SPIR-V compiler tolerates the invalid module, which is why NVIDIA machines are unaffected. See [issue #10348](https://github.com/carla-simulator/carla/issues/10348) and the engine fix [CarlaUnreal/UnrealEngine#70](https://github.com/CarlaUnreal/UnrealEngine/pull/70), merged into `ue58-dev-carla` on 2026-12-01 (commit `30a95581f`).
>
> * From a source build: pull `ue58-dev-carla` in the engine directory and rebuild the engine, then rebuild CARLA. The fix changes engine shaders, and those are compiled when the engine builds, so pulling without rebuilding does not help.
> * From a package: the shaders are compiled when the package is built, so a package built before the fix cannot be patched locally. Use a source build until a package built with the fixed engine is released.

<!-- ======================================================================= -->

###### ImportError: DLL load failed while importing libcarla: %1 is not a valid Win32 app.

> A 32-bit Python version is creating conflicts when trying to run a script. Uninstall it and leave only the 64-bit Python 3.

<!-- ======================================================================= -->

###### ImportError: No module named 'carla'

> Python cannot find the CARLA client library. It is distributed as a wheel (`.whl`), and has to be installed into the interpreter that runs the script:
>
> * From a source build: `cmake --build Build --target carla-python-api-install` builds the client and installs `PythonAPI/carla` with pip in editable mode.
> * From a package: `pip3 install PythonAPI/carla/dist/carla-*.whl`.
>
> The wheel is built for one Python version. Check that the interpreter running the script is the one the wheel was built or installed for:
>
>      python3 --version
>      python3 -c 'import carla; print("Success")'
>
> Virtual environments and Conda can complicate this: activate the environment before installing the wheel, so that pip installs it where the script will look for it. See [Install the client library](start_quickstart.md#install-client-library) for the other ways to get it.

<!-- ======================================================================= -->

###### AttributeError: module 'carla' has no attribute 'Client' when running a script.

> Python is importing a `carla` folder that does not contain the compiled client, most often `PythonAPI/carla` itself when the script runs from inside it. Check which module is loaded:
>
>      python3 -c "import carla; print(carla.__file__)"
>
> Run the script from another directory, and install the client as in [ImportError: No module named 'carla'](#importerror-no-module-named-carla).

<!-- ======================================================================= -->

###### Cannot run example scripts or "RuntimeError: rpc::rpc_error during call in function version".

> The output looks like this:
>
>      RuntimeError: rpc::rpc_error during call in function version
>
> The client asked the server for its version, and the server answered with an error. The likely reasons are a server that is still loading a map, or a client and a server from different versions of CARLA. A server that is not running, or that listens on another port, gives a different error, `time-out of Nms while waiting for the simulator`; the client connects to `carla.Client('localhost', 2000)` by default, and the server listens on `-carla-rpc-port=N` otherwise.
>
> * Wait until the server has finished loading.
> * Use the client that matches the server, installed as in [ImportError: No module named 'carla'](#importerror-no-module-named-carla).
> * Check the installed client with `pip3 show carla`, and remove any other copy that `python3 -c "import carla; print(carla.__file__)"` finds first.

<!-- ======================================================================= -->

###### CARLA server failed to start on RPC port 2000.

> Another CARLA server is already using the port. Close it, or start this one on another port with `-carla-rpc-port=N`. The server also takes ports N+1 and N+2, so leave at least 3 between the ports of two servers.

---

## Other
<!-- ======================================================================= -->

###### Create a binary version of CARLA.

> Run `cmake --build Build --target package` from the root of the repository. The package lands in `Build/Package/`, with the server and the matching Python wheel. See [Build a package](build_linux_ue5.md#build-a-package-with-carla) for the options, such as the maps to cook.

<!-- ======================================================================= -->

###### Packaging stops at "Reading oplog from Zen".

> The `package` target and `carla-pack` let the engine start and stop the Zen server, so there is nothing to start by hand. If staging stops after `Reading oplog from Zen` and fails after 20 minutes with `HttpClient.Timeout of 1200 seconds`, the engine is older than the fix: pull `ue58-dev-carla` in the engine directory and package again. UAT recompiles its scripts on the next run, so the engine does not need a rebuild.

<!-- ======================================================================= -->

###### Can I package CARLA for Windows on a Linux machine and vice versa?

> Although this feature is available for Unreal Engine, it is not available in CARLA. We have a number of dependencies that are not supported to be cross compiled.

<!-- ======================================================================= -->

###### How do I uninstall the CARLA client library?

> If you installed the client library using pip, uninstall it by running:
>
>      pip3 uninstall carla
