# DeepField Live

**An experimental Windows audio bridge that runs an older, unmodified Vivo VAFX headphone-processing library in an isolated ARM64 userspace.** Automatically apply the effect to Windows default-output audio, including browser playback, Media Player and VLC, using external stereo devices.

> The open-source component is the bridge and its adapter, not Vivo's engine. No OEM binaries, APKs, firmware, recordings, or drivers are included. You must obtain authorized copies of the required runtime files separately. This is not an official Vivo product or the exact current Android 15 DeepField build.

## Why this project exists

Vivo's DeepField effect is an Android audio effect. A Windows laptop with an Intel CPU cannot load an Android ARM ELF shared library as a native x64 Windows DLL. Rather than approximate the sound with only an EQ, DeepField Live runs the older actual processing library unchanged and streams PCM through it.

## Architecture

```text
Default-output apps (YouTube, Media Player, VLC)
          |
          v
VB-CABLE virtual playback -> CABLE Output recording endpoint
          |
          v
Windows Python bridge (WASAPI / PortAudio, 48 kHz stereo PCM16)
          |
          v
WSL 2 -> QEMU ARM64 user-mode -> Android Bionic linker
          |
          v
libvafx_proc_hal.so (unchanged) -> processed stereo PCM
          |
          v
Windows playback device (USB earphone / Bluetooth stereo / speaker)
```

ON starts the engine and redirects Windows' console and multimedia default
playback roles to stereo CABLE Input only after the bridge is running. OFF
restores a physical endpoint for ordinary Windows audio, without routing it
through the engine or applying the bridge volume. The level slider changes
processed output volume, not effect intensity. When volume sync is enabled, Windows media/keyboard volume and mute controls are synchronized with the selected physical endpoint while the virtual cable is active. A persistent subprocess processes
blocks instead of starting a new emulator for each block. The communications
role is deliberately left unchanged.

## What was investigated

1. Connected a Vivo T2x 5G to Android Debug Bridge (ADB), with USB debugging enabled. Read-only file and audio-service inspection; no rooting or flashing.
2. Inspected the preinstalled AudioEffect APK: an Android controller/UI with no embedded native audio library.
3. Located the active hardware/audio-service effect descriptor and UUID `40050b20-6999-11e0-b0d8-0002a5d5c520` (VAFX HP Library). Vendor-library access was restricted; did not bypass the restrictions.
4. Tested a native Windows approximation by recording synthetic input with the phone effect ON/OFF, measuring stereo crossfeed and filter response, and applying FIR filters with Equalizer APO. It worked, but was not the original engine.
5. Inspected an older Android 12 ARM64 VAFX library build. The thin `libvafx_hp.so` effect wrapper depends on `libvafx_proc_hal.so`, which exports the processing entry points. The older engine is not the same build as the phone's Android 15 firmware.
6. Built an independent ARM64 adapter, using matching Android Bionic runtime dependencies. Ran it with QEMU user-mode under Linux/WSL 2, first with a synthetic offline test.
7. Created the Windows real-time bridge using virtual audio routing, adding correct COM initialization on the audio stream thread. Tested live playback and effect switching through a wired USB headset in VLC. Added a desktop shortcut and automatic device selection.
8. Added automatic system-wide default-output routing, external-device detection, direct speaker fallback, manual CABLE Input re-enable, Bluetooth endpoint-name matching, optional startup at login and a route-restoration journal/watchdog.

## Verified results

| Test | Result |
|---|---|
| 31-second synthetic WAV, Intel Core i5 laptop / WSL 2 | 4.17 seconds (7.43x real-time); byte-identical to the reference PCM output |
| Reference PCM SHA-256 | `d0b04621627d90c5a2b98d9dca7a33080c7726d9130ae77a323fca5a30cbf7eb` |
| Continuous streaming through the emulator adapter | 400 blocks, sample-for-sample identical to offline reference |
| VLC with original engine + wired USB audio | Audible effect confirmed and ON/OFF tested by the developer |
| One-click app startup | Confirmed on Windows 11 |
| System-wide default audio | Developer confirmed YouTube (Chrome), Windows Media Player and VLC playback |
| Bluetooth stereo (HP Torque) | Automatic effect ON on connect; OFF on disconnect; normal physical playback restored |
| Manual output switching | Headphones for direct sound, then CABLE Input to restart the effect; confirmed by developer |
| USB stereo hotplug (AB13X) | Automatic connect → CABLE Input; disconnect → Realtek speakers; reconnection confirmed (~2 s startup) |
| Keyboard volume | Actual wired headset sound level changes when using Windows keyboard volume controls; confirmed by developer |

The system-wide mode was tested on one Windows 11 laptop with a Realtek built-in
speaker and a Bluetooth stereo headset. Other output devices and Windows builds
have not all been tested. Startup shortcut installation was verified; a full
reboot and crash recovery test were not separately performed. The offline throughput test is not an end-to-end latency benchmark.
Perceived similarity to the phone is a subjective listening result, not a
claim of exact fidelity across every device or content.

## Prerequisites

- Windows 11 x64 with virtualization enabled, WSL 2 and Ubuntu 24.04.
- Python 3 for Windows, including Tkinter; applications configured to use the Windows default playback device.
- [VB-CABLE official installer](https://vb-audio.com/Cable/) (install separately, reboot afterwards).
- Authorized matching **ARM64 Android 12** vendor/runtime files (see next section).
- Stereo 48 kHz playback and capture endpoints. Bluetooth hands-free mono is not supported.

## Set up the original engine

Open PowerShell and run as Administrator if WSL is not installed:

```powershell
wsl --install -d Ubuntu-24.04
```

Restart if prompted, launch Ubuntu, create a Linux username/password, then
check in PowerShell with `wsl -l -v` (Version 2). All subsequent commands can
run from normal PowerShell.

Obtain the seven matching files yourself, from a source you are authorized to
use. The version investigated was an older Vivo Android 12 build from the
publicly indexed [firmware archive](https://github.com/r0rt1z2-dumpyard/vivo_2120_dump/tree/full_k65v1_64_bsp-user-12-SP1A.210812.003-compiler04262006-release-keys); that reference is for provenance, not a grant of rights or an official download. Do not bypass device access controls or redistribute vendor files.

Place the matching files in a local folder named `vendor-files` in the
repository root; it is ignored by Git.

| File | Role in the reference firmware |
|---|---|
| libvafx_proc_hal.so | Vendor ARM64 processing engine |
| libvtinyxml.so | Vendor XML dependency |
| liblog.so | Android logging |
| libcutils.so | Android utility library |
| libbase.so | Android base dependency |
| libc++.so | C++ runtime |
| com.android.runtime.apex | Matching Android runtime / linker |

The installer checks the [reference SHA-256 manifest](engine/vendor-sha256.txt),
extracts the matching Bionic linker and libraries locally, installs Ubuntu QEMU
and cross-compilation packages, then compiles the **original adapter source**.
It does not flash a phone or modify Windows system audio drivers.

```powershell
wsl bash engine/setup.sh vendor-files
```

If you use different authorized firmware binaries, do not simply bypass the
checks: the adapter ABI, mode, and dependencies need to be re-validated.

## Benchmark before live playback

Generate the non-musical test signal and run the offline engine test:

```powershell
py -m pip install numpy
py engine/generate_test.py
wsl python3 engine/test_engine.py
```

Look for PASS, throughput, and the SHA-256. The reference hash above corresponds
to the original 31-second deterministic synthetic signal. Compiler/runtime
differences can affect bit-exactness; investigate differences rather than
assuming a hash failure is safe. The output WAV is local and ignored by Git.
Use low volume if listening.

## Install the one-click Windows bridge

From Windows PowerShell in the repository root:

```powershell
py -m pip install -r requirements.txt
py bridge.py
```

Or double-click `Create-Shortcut.cmd` once. It copies the Python bridge and
Windows routing helper into your local app-data folder and creates a desktop
shortcut. No administrator permission is needed. To opt in to automatic launch at Windows sign-in, check **Start with Windows (minimized)** in the app (or run `Enable-Autostart.cmd` after creating the shortcut). This creates a separate startup shortcut that launches the app minimized. Uncheck the option to remove that shortcut. Exit the previous version before upgrading.

### Daily use

1. Open **DeepField Live** (or let the optional startup shortcut open it).
   Leave **Auto switch when external stereo device connects** checked.
2. In VLC, choose **Audio > Audio Device > Default** once, rather than pinning
   VLC to the virtual cable. Other apps should also follow the Windows default
   output. Clear any previous app-specific audio overrides in Windows Volume mixer.
3. Connect a compatible USB headset or Bluetooth stereo device. The app detects
   it, selects the physical output while the engine starts, and then automatically selects **CABLE Input
   (VB-Audio Virtual Cable)** as the Windows default console/multimedia output.
   Playback in default-output apps passes through the effect. A newly connected external device takes priority in automatic mode; Windows endpoint provisioning and engine startup can take a few seconds. Transient startup failures are retried up to three times.
4. Disconnect the external output: the app turns the effect off, stops the engine
   and restores direct physical audio (Realtek speakers on the tested laptop).
   No bridge-volume reduction is applied to direct audio.
5. For manual A/B comparison, select the physical output in Windows Sound output
   for ordinary sound, then select the plain stereo **CABLE Input** again to
   restart the effect while the app is running. Do not use **CABLE In 16ch**.
   Alternatively select a physical device in the app and use Start/Stop or
   the DeepField ON checkbox.
6. X/Minimize keeps the app waiting for device changes; **Exit** stops it and
   restores normal output. Uncheck automatic mode to pause automatic activation.
   Use Stop to disable the effect for that connection until reconnected or
   manually re-enabled.

### Settings and status

- **Auto switch when external stereo device connects:** automatically route compatible external stereo devices through DeepField; turn off for manual control.
- **Sync Windows keyboard volume and mute:** independently enable or disable synchronization between the stereo cable and physical device.
- **Start with Windows (minimized):** enable or disable the per-user startup shortcut.
- **DeepField ON (manual control):** manually start or stop processing.
- **Effect output level:** processed-signal gain, shown as a percentage; starts at 50% for safety.
- **Windows volume:** shows the synchronized level/mute state or direct-output status.
- **Recent events:** view the latest routing/status events from this app session, locally.

The automatic switching and volume sync preferences are saved locally in `preferences.json`; startup state follows the startup shortcut. No additional code changes are necessary to configure these controls. The settings UI and checkbox state changes were verified on the developer's Windows laptop; full reboot behavior and all toggle combinations have not been separately tested.

Apps that explicitly select another audio endpoint (including exclusive-mode
software) can bypass the default route. This is a user-mode bridge, not a
native Windows APO, service or driver. Automatic switching uses Windows'
desktop audio policy interface; that interface is not a documented public
API and compatibility may vary across Windows builds.

## Troubleshooting

- **No sound after exit:** choose your physical headphones/speakers in Windows
  Sound output; ensure VLC and other players use Default instead of a pinned cable.
  The bridge journals its own route and attempts recovery on exit or crash;
  if Windows rejects the restore, selecting the physical device manually is safe.
- **Bluetooth not auto-detected:** use stereo Headphones rather than the
  hands-free profile; select the endpoint in the bridge and press Start if
  multiple external devices are active. Reconnect if the stereo endpoint is missing.
- **Keyboard volume:** Windows volume keys affect the active CABLE Input; the bridge mirrors volume and mute between that endpoint and the physical output. The app's Effect output level remains a separate processed-signal gain. Starting the bridge preserves the physical device's existing volume.
- **No CABLE Output:** ensure VB-CABLE is installed and restart Windows.
- **WASAPI error -9999 / WdmSyncIoctl:** the original prototype lacked COM
  initialization in the audio thread; this version initializes COM before it
  opens streams. If still failing, check stereo/48 kHz format and recording
  access to the cable, close conflicting audio apps and report the exact error.
- **Crackling or dropouts:** check bridge status counters, ensure CPU load
  and output rate are suitable, and disable unrelated sound effects. If you
  previously installed an Equalizer APO prototype, disable its filters.
- **Audio/video sync:** the virtual routing, buffering and engine add latency.
  Use VLC's audio delay adjustment if needed. Latency varies by endpoint,
  especially Bluetooth. Never claim the offline processing speed measures
  the complete audio/video delay.
- **Engine not found:** finish the engine benchmark and confirm WSL 2 works.
- **Stop background Linux processing:** `wsl --shutdown` stops all running WSL
  distributions; avoid it if another WSL task is active.
- **Normal sound:** uncheck DeepField ON, press Stop, or select the physical
  output in Windows. Direct playback uses normal Windows volume.

## Source layout

- `bridge.py` – Windows UI, PCM streaming, buffering, automatic hotplug and manual control.
- `windows_route.py` – Windows endpoint discovery, default-role routing and restoration.
- `Create-Shortcut.cmd` – desktop shortcut setup.
- `Enable-Autostart.cmd` – optional minimized sign-in startup shortcut.
- `engine/process_preset.c` – independently written ARM64 PCM adapter.
- `engine/setup.sh` – local runtime preparation and cross-compilation.
- `engine/generate_test.py` – deterministic synthetic benchmark generator.
- `engine/test_engine.py` – offline benchmark and reference hash check.
- `engine/vendor-sha256.txt` – expected hashes, not proprietary files.
- `LICENSE`, `THIRD_PARTY.md` – licensing and dependency boundaries.

## Limitations and next steps

The engine is an older binary and only one matched candidate preset has been
tested. This bridge does not grant a license to that engine. The effect currently
uses PCM16 stereo; six-channel movies may be downmixed by VLC and no HRTF
or surround-channel fidelity guarantee is made. The external-device clocks
can drift, which may require improved adaptive buffering. Automatic external-device detection uses endpoint names and availability; a
3.5 mm connector that shares the same Windows endpoint as the internal speakers
cannot be distinguished reliably by this version. Detection of internal speakers
is tuned to the tested Realtek laptop. Bluetooth hands-free/mono, all audio
formats, multiple concurrent external devices, every Windows build and reboot/crash
recovery have not been exhaustively tested. A signed native Windows service or
APO and broader independent latency/device tests remain future work.

## License

Original bridge/adapter/scripts/documentation: [MIT](LICENSE). See
[THIRD_PARTY.md](THIRD_PARTY.md) for licenses that are not granted by this
repository. Vivo and DeepField names identify the technology investigated;
this is not an official or endorsed product.
