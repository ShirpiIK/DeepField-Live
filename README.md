# DeepField Live

**An experimental Windows audio bridge that runs an older, unmodified Vivo VAFX headphone-processing library in an isolated ARM64 userspace.** Play audio or movies in VLC and listen through your selected Windows stereo device.

> The open-source component is the bridge and its adapter, not Vivo's engine. No OEM binaries, APKs, firmware, recordings, or drivers are included. You must obtain authorized copies of the required runtime files separately. This is not an official Vivo product or the exact current Android 15 DeepField build.

## Why this project exists

Vivo's DeepField effect is an Android audio effect. A Windows laptop with an Intel CPU cannot load an Android ARM ELF shared library as a native x64 Windows DLL. Rather than approximate the sound with only an EQ, DeepField Live runs the older actual processing library unchanged and streams PCM through it.

## Architecture

```text
VLC (CABLE Input)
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

ON streams the engine output. OFF sends delayed dry audio through the same
playback route without the effect. The level slider changes volume, not effect
intensity. A persistent subprocess processes blocks instead of starting a new
emulator for each block.

## What was investigated

1. Connected a Vivo T2x 5G to Android Debug Bridge (ADB), with USB debugging enabled. Read-only file and audio-service inspection; no rooting or flashing.
2. Inspected the preinstalled AudioEffect APK: an Android controller/UI with no embedded native audio library.
3. Located the active hardware/audio-service effect descriptor and UUID `40050b20-6999-11e0-b0d8-0002a5d5c520` (VAFX HP Library). Vendor-library access was restricted; did not bypass the restrictions.
4. Tested a native Windows approximation by recording synthetic input with the phone effect ON/OFF, measuring stereo crossfeed and filter response, and applying FIR filters with Equalizer APO. It worked, but was not the original engine.
5. Inspected an older Android 12 ARM64 VAFX library build. The thin `libvafx_hp.so` effect wrapper depends on `libvafx_proc_hal.so`, which exports the processing entry points. The older engine is not the same build as the phone's Android 15 firmware.
6. Built an independent ARM64 adapter, using matching Android Bionic runtime dependencies. Ran it with QEMU user-mode under Linux/WSL 2, first with a synthetic offline test.
7. Created the Windows real-time bridge using virtual audio routing, adding correct COM initialization on the audio stream thread. Tested live playback and effect switching through a wired USB headset in VLC. Added a desktop shortcut and automatic device selection.

## Verified results

| Test | Result |
|---|---|
| 31-second synthetic WAV, Intel Core i5 laptop / WSL 2 | 4.17 seconds (7.43x real-time); byte-identical to the reference PCM output |
| Reference PCM SHA-256 | `d0b04621627d90c5a2b98d9dca7a33080c7726d9130ae77a323fca5a30cbf7eb` |
| Continuous streaming through the emulator adapter | 400 blocks, sample-for-sample identical to offline reference |
| VLC with original engine + wired USB audio | Audible effect confirmed and ON/OFF tested by the developer |
| One-click app startup | Confirmed on Windows 11 |

Bluetooth and other stereo endpoints are selectable, but have not all been
tested. The offline throughput test is not an end-to-end latency benchmark.
Perceived similarity to the phone is a subjective listening result, not a
claim of exact fidelity across every device or content.

## Prerequisites

- Windows 11 x64 with virtualization enabled, WSL 2 and Ubuntu 24.04.
- Python 3 for Windows, including Tkinter; VLC for the demonstrated playback flow.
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

Or double-click `Create-Shortcut.cmd` once. It creates a DeepField Live desktop
shortcut, copying only the Python bridge to your local app-data folder.
No administrator permission is needed for this shortcut. Close any older bridge
instance before using the new one.

### Daily use

1. Connect the desired USB or Bluetooth stereo device (or use laptop speakers)
   and select it as the usual Windows output.
2. Open **DeepField Live** from the desktop. If the current default physical
   WASAPI device is available, the bridge starts automatically. Otherwise
   select the physical output and click Start.
3. In VLC choose **Audio > Audio Device > CABLE Input (VB-Audio Virtual Cable)**.
   Do not choose the 16-channel input. Alternatively set VLC's individual output
   through **Windows Settings > System > Sound > Volume mixer**.
4. Play the movie/audio. Start at low volume. Minimize the bridge rather than
   close it. Toggle **DeepField ON** to hear the difference; OFF forwards dry audio.
5. After listening, click Stop or close the bridge. Restore VLC's ordinary
   playback device if playing without the bridge. The Windows default output
   is not automatically modified by this app.

If VLC remembers CABLE Input, daily use is just launching the desktop shortcut
and playing the movie. If VLC resets its device, select CABLE Input again.
For other connected outputs, stop, select the new device and start; reopen
the bridge if device enumeration is stale. This is an app-level bridge, not a
registered native Windows APO or a fully automatic audio endpoint switcher.

## Troubleshooting

- **No sound after closing the bridge:** VLC is still outputting to the
  virtual cable. Restore the physical device in VLC or reopen the bridge.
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
- **Normal sound:** uncheck DeepField ON for dry audio at the selected bridge
  volume while it is running; for ordinary Windows audio without the bridge,
  restore the app's normal output device and close it.

## Source layout

- `bridge.py` – Windows UI, PCM streaming, buffering, device selection, A/B and output gain.
- `Create-Shortcut.cmd` – desktop shortcut setup.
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
can drift, which may require improved adaptive buffering. Packaging as a
signed standalone Windows service/driver, system-wide auto-routing, hotplug
handling and a larger independent latency/device compatibility test remain
future work.

## License

Original bridge/adapter/scripts/documentation: [MIT](LICENSE). See
[THIRD_PARTY.md](THIRD_PARTY.md) for licenses that are not granted by this
repository. Vivo and DeepField names identify the technology investigated;
this is not an official or endorsed product.
