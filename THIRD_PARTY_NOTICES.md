# Attribution / 来源

## Offline recording support (0.2.107)

Recording uses the installed WUJI SDK. Offline reading supports the
[MCAP format](https://mcap.dev/) and the SDK's JSON topics. The build
uses [python-lz4](https://github.com/python-lz4/python-lz4) and
[python-zstandard](https://github.com/indygreg/python-zstandard) for compressed
chunks. Their distribution notices are bundled under third-party-licenses.
Offline replay uses [Foxglove MCAP for Python](https://github.com/foxglove/mcap)
for record decoding. Copyright (c) Foxglove Technologies Inc. The MIT terms
and warranty disclaimer in the accompanying LICENSE apply to this library.

## Official calibration references (0.2.31)

The six pose reference images are linked from the official Wuji CLI calibration
documentation. Only exact source URLs, content hashes and attribution ship in
`official_calibration_guides.json`; image bytes are fetched into the user's
private cache and are not redistributed in this repository or installer.
Image rights remain with their respective holders. The CLI source's MIT license
is not represented as a license for these documentation images. References are
not measured device poses and are never mirrored or redrawn.

## Original Windows CLI bundle (0.2.29)

The Windows installer includes the unmodified official Wuji CLI
2026.10.12 x86_64 release archive, originally obtained from
[the official release asset](https://github.com/wuji-technology/wuji-cli/releases/download/v2026.10.12/wuji_2026.10.12_x86_64-pc-windows-msvc.zip).
The source repository contains the preparation script and pinned manifest;
the binary build includes the verified archive for offline first use.
The ZIP SHA-256 is
`1c9a902386432c9afda160c28a438f4710e74f3c0329f2b9d52216456747bfe0`;
the extracted `wuji.exe` SHA-256 is
`5a2325310040085bb3cb93d3711738eb2fbf456f33426f498aa0b6b6f3826b01`.
The original archive, release metadata and local preparation manifest remain in
the per-user `WujiStudio/official-cli-native/versions/2026.10.12` store.
Upstream code, embedded Viewer resources, names and any applicable license terms
remain the upstream authors' property and are not relicensed by Workbench's MIT
grant. The native pin is separate from the Linux CLI updater. This does not
install Studio or establish device/calibration acceptance. See
[Windows glove networking](docs/Windows-glove-network.md).

## Original terminal components (0.2.29)

The original interactive CLI is displayed with unmodified
[@xterm/xterm 5.5.0](https://www.npmjs.com/package/@xterm/xterm) and
[@xterm/addon-fit 0.10.0](https://www.npmjs.com/package/@xterm/addon-fit),
both MIT licensed. Their upstream license texts are included in
`web/vendor/terminal/`. Exact source archives, integrity values, sizes and
file hashes are recorded in `official_terminal_manifest.json` in the binary
and `src/official_terminal_manifest.json` in the source tree. The preparation
script verifies those pinned resources; no CDN script is loaded at runtime.
Windows ConPTY transport uses [pywinpty 3.1.0](https://pypi.org/project/pywinpty/),
MIT licensed, with its installed distribution license retained under
`third-party-licenses`. Workbench's transport and theme adapters are separate
from these original dependencies. Terminal output remains the original CLI's
output and is not evidence that a real calibration has been completed.

## Device-free original Viewer (0.2.21)

The local empty Viewer uses the original Rerun 0.36.0 JavaScript and WebAssembly
from https://app.rerun.io/version/0.36.0/, under MIT / Apache-2.0. Both upstream
license texts are bundled with the static resources. Pinned URLs, sizes and
SHA-256 hashes are in src/official_viewer_manifest.json; use
prepare_official_viewer.py to reproduce the payload before building. Renderer
JavaScript and WASM are unmodified. The HTML host removes external Google Fonts
links so it can open without an Internet connection. It runs on a separate
static-only loopback origin whose storage is cleared on each HTML load; this
does not clear Workbench preferences. It contains no simulated device recording.
Live Wuji visualization still runs the selected official CLI independently.
The CDN WASM is a Rerun release build, not byte-identical to the build embedded
in the Wuji CLI; HTML and JavaScript were compared and matched.

## Optional original Ubuntu Studio component (0.2.18)

Wuji Studio is a separately licensed vendor application. Workbench downloads the unmodified `wuji-studio_2026.9.22_amd64.deb` from the official GitHub release on demand, verifies its SHA-256 and extracts it to a dedicated directory. The binary is not redistributed by this repository or installer. Its UI, names and assets remain the vendor's property and are not covered by Workbench's MIT license. The final release is no longer maintained. See [component guide](docs/OFFICIAL_STUDIO.md).

TigerVNC, Openbox, Websockify, noVNC, WebKitGTK, GTK and fonts are separately installed from Ubuntu's sources, retaining copyright files under `/usr/share/doc`. noVNC is MPL-2.0 licensed; its unmodified local client includes `/studio-assets/COPYRIGHT.txt`. TigerVNC/Openbox include GPL-licensed components; applicable notices and corresponding package sources remain available through Ubuntu. These optional graphical packages are not bundled in the Workbench installer.

This is an unofficial personal tool. Original application code is MIT licensed; third-party components retain their own licenses. Trademarks/logos are not licensed by the application's MIT grant and do not imply vendor endorsement.

- Official retargeting YAML templates: [wuji-retargeting](https://github.com/wuji-technology/wuji-retargeting), commit `531f6ed4250b475d2e9231f54e988fc9b1c5b4ea`. Four upstream configurations remain unmodified under `src/official_data/retarget`, with their manifest/checksums and original MIT LICENSE. The Workbench editor exports selected field changes; version 0.2.12 also embeds the optional optimizer described below. PyYAML is MIT licensed; its distribution notice is included in packaged dependency notices.

- Native left-hand geometry: [wuji-technology/wuji-description](https://github.com/wuji-technology/wuji-description), hand2/hand2_beta2/body. Original MIT notice retained at `src/assets/LICENSE`.
- Hand 2 example adaptations and the original `left.replay` and `right.replay`: [wuji-technology/wuji-sdk](https://github.com/wuji-technology/wuji-sdk), example commit `b0e48652dd94f4bc33df61cdc23a6d5dc598f93d`. Original MIT notice retained at `src/official_data/LICENSE-wuji-sdk.txt`. Local changes include start/return transitions, scaling, explicit selection and the web control session. The sample is not claimed to be an independently learned policy.
- [Wuji SDK v2026.12.21 Python Hand 2 opposition data](https://github.com/wuji-technology/wuji-sdk/tree/57f7412b2c99e6a1ee0aeef1524c0668062b98d5/examples/python/wuji_hand_2/6_opposition/data), copyright (c) 2026 Wuji Technology. Both recordings in `src/official_data/opposition_202612/` and the adjoining MIT `LICENSE` are unmodified files from `wuji-sdk-examples-2026.12.21.zip` (SHA-256 `1e1e9e530bb1ce5c9a65b393d403971b4cea81c48f3b684f664fe0152a1203e3`). The Workbench validates each file separately, scales and retimes the targets and adds entry and return transitions.
- WUJI logo: owner-supplied official complete wordmark, aspect ratio preserved. Original SHA256 `e44fe4f7c0ae125d594b0f6f40fa6f90f5b9a12cf79cfb1a567230453c10dbee`. Name/logo remain the property of Wuji Technology. No Apple imagery or marks are included.
- Runtime dependencies: MuJoCo (Apache-2.0), NumPy (BSD), Pillow (HPND), GLFW (zlib), Paramiko (LGPL-2.1), and their dependencies; installed distribution notices are collected into each binary bundle by the build tooling. PyInstaller is GPL with a bootloader distribution exception. See each upstream package for its terms; those terms are not replaced by the application license.
- Claude `claude-fable-5-1`, effort `max`, assisted with generic user-data-directory code, its tests, and bilingual documentation. Output was reviewed. No private model weights, device data or credentials were sent as part of this assistance.
# Windows desktop additions (0.1.4)

The Windows shell uses [pywebview](https://github.com/r0x0r/pywebview) (BSD-3-Clause),
[Python.NET](https://github.com/pythonnet/pythonnet) and clr-loader (MIT).
Packaged dependency license files are under `third-party-licenses`.
Microsoft WebView2 Runtime is a separately licensed Microsoft runtime; the installer
embeds Microsoft's signed Evergreen bootstrapper and runs it only if the runtime is absent.
The installation executable is built using Inno Setup 6.4.3; its generated installer
license applies. The Simplified Chinese translation is from that version's official
source repository, `Files/Languages/Unofficial/ChineseSimplified.isl`.
The original Wuji logo and the existing attribution below are retained.
Liquid Glass is an Apple design concept; this software uses its own Windows/WebView2
CSS material implementation and is not an Apple product or native Apple framework.


## Windows native frost and managed runtime (0.2.17)

The current window uses native Windows DWM frost; the earlier desktop-capture/refraction experiment is not used. Historical dependency license notices may remain under third-party-licenses. The optional WSL user-space image is based on Canonical Ubuntu Base 24.04.5 and preserves package copyright/license files under /usr/share/doc. Official Wuji SDK/CLI 2026.10.12 are included without modification. Microsoft WSL itself is obtained separately from Microsoft if missing. See docs/BUILT_IN_CONTROLLER.md for sources and scope. No private models, account credentials or personal device records are included.

## macOS preview additions (0.1.9)

The Cocoa host uses pywebview (BSD-3-Clause) and PyObjC (MIT), with public Apple AppKit/WebKit/Virtualization APIs supplied by macOS. macOS 26 glass and older-system vibrancy are distinct runtime paths; visual fidelity is not claimed from source inspection.

The macOS preparation workflow bundles [Lima 2.2.0](https://github.com/lima-vm/lima/releases/tag/v2.2.0) (Apache-2.0; distribution notices retained), an unmodified [Canonical Ubuntu 24.04 ARM64 cloud image](https://cloud-images.ubuntu.com/releases/noble/release-20260705/), converted losslessly from QCOW2 to raw, and targets official Wuji CLI 2026.10.12 ARM64. Older packages retain the versions pinned in their own manifests; no new macOS binary was built for 0.2.17. Ubuntu component licenses remain in `/usr/share/doc` inside the disk; source packages are available through Ubuntu's package sources. First setup installs the official SDK and declared Python dependencies into that guest. The build-only qemu-img conversion tool is not redistributed. Pinned upstream and final file hashes are recorded in the bundled manifest. No personal VM, private weights, credentials or hardware identity is included.

## Embedded optional retargeter (0.2.12)

The unmodified public optimizer core from wuji-technology/wuji-retargeting at
531f6ed4250b475d2e9231f54e988fc9b1c5b4ea is bundled under src/official_data/solver
with its MIT license and a SHA-256 manifest. Matching Hand 1/Hand 2 Beta 2 URDFs
come from wuji-description at c2cd7f8d1ef8b6dc8cb907c17daa5a88b4442d95;
their upstream license is included as MODELS_LICENSE. Workbench adapters live
outside this unmodified source. Pinocchio, NLopt, SciPy and associated libraries
are downloaded into an isolated environment on first use, with exact versions
and wheel hashes in requirements-linux-x86_64-py312.txt; their licenses remain
in their installed distributions. No proprietary Wuji Studio application code
is included.

## Windows camera worker (0.2.112)

The optional Windows worker uses [MediaPipe Tasks 0.10.35](https://pypi.org/project/mediapipe/0.10.35/)
(Apache-2.0) for hand detection and [OpenCV](https://opencv.org/license/) 4.13
(Apache-2.0, Python bindings MIT) with [cv2-enumerate-cameras](https://github.com/lukehugh/cv2_enumerate_cameras)
1.3.4 (MIT) for DirectShow input. The WUJI SDK computes joint targets in the
existing Linux control environment. The detector uses the camera image's
original orientation. Only the preview image and its 2D overlay are mirrored.

The local build retrieves Google's [Hand Landmarker float16 model bundle, version 1](https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task)
from the [MediaPipe Hand Landmarker project](https://developers.google.com/edge/mediapipe/solutions/vision/hand_landmarker).
The builder and the worker check SHA-256
`fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1`.
The model, images and binaries stay out of source control. Camera operation
requires no network download. Wheel license files, including MediaPipe's
Apache-2.0 terms and OpenCV's third-party notices, are in
`vision/third-party-licenses`. FlatBuffers 25.12.19 also uses Apache-2.0.

To prepare the component independently on Windows x64 in a fresh build directory,
run these commands from the repository root using PowerShell.

```powershell
$envRoot = Join-Path $env:TEMP ('VisionBuild-' + [guid]::NewGuid())
py -3.12 -m venv $envRoot
$python = Join-Path $envRoot 'Scripts\python.exe'
& $python -IB -m pip install --require-hashes --only-binary=:all: -r scripts/requirements-vision.txt
& $python -IB scripts/prepare_vision.py --output runtime_payload/vision
```

The output directory must be new. Use `--model PATH` with a previously retrieved
model for an offline build. The optional `--fixture PATH` runs a single local
test photo through the frozen worker without opening a camera. Preserve the
complete component folder, including its own `_internal` subdirectory, when
copying it to `HandWorkbench/_internal/vision`. The component's
`vision-manifest.json` records the source, dependency lock and packaged file hashes.
