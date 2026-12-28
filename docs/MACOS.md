# 在 Apple 芯片 Mac 上使用灵巧手工作台

本版以 Hand Workbench 0.2.104 为基础，使用 WUJI 2026.12.21 版 CLI 和 SDK。界面采用 Cocoa 和 WKWebView，设备、连接与校准、灵巧手展示、遥操作、记录与回放、设置均与 Windows 共用页面。要求 **Apple 芯片和 macOS 14 或更高版本**。不支持 Intel Mac。

## 从构建包生成应用

如果拿到的是带有 `Build-Mac.command` 的 ZIP，请先在 Mac 上完整解压到一个新目录。不要直接在压缩包里操作。

1. 构建机需要 Apple Command Line Tools、ARM64 Python 3.12 和提供 `qemu-img` 的 QEMU。已有 Homebrew 的电脑可用 `brew install python@3.12 qemu` 准备后两项。构建脚本不会修改系统软件或申请管理员权限。
2. 在 Finder 中打开 `Build-Mac.command`。也可进入解压后的目录执行 `bash Build-Mac.command`。脚本会在项目内创建独立 Python 环境，校验预置资源，下载缺失的构建依赖，打包并验证签名和版本。准备期间保持联网，确保有足够空间展开 Linux 镜像和应用。
3. 成功后 Finder 会定位到 `dist/HandWorkbench.app`。同目录生成 Apple Silicon 版 ZIP、摘要和 `macos-validation.json`。如果中途失败，不要把未通过校验的应用当作成品。
4. 退出旧版，再把整个应用放进「应用程序」。首次打开可能遇到系统的本地网络授权提示。本地构建采用临时签名，未使用 Apple Developer ID 签名或公证。请核对来源并保留系统安全检查。

如果只想从源码试用页面和离线回放，可先运行 `bash scripts/run-macos.command`。没有准备内置组件时，涉及这些组件的检查和连接不可用。已拿到通过验证的完整应用时，使用者无需另外安装构建依赖。

## 接入设备

- **先看设备列表。** 选择 Mac 内置控制方式时，原生官方 CLI 可以在启动 Linux 前查找设备、检查主机和打开官方视图。点击设备卡片只选择目标。多设备时请核对序列号和左右手。第一次系统网络权限授权后可能需要重新查找。
- **需要标定或遥操作时再安装控制组件。** 打开「设置 → 连接与设备 → 控制环境」，点击「安装内置控制组件」或「更新至配套版本」。首次安装需要访问 Ubuntu 软件源和 PyPI。内置 Linux 使用 Apple 虚拟化框架和 Lima，分配 2 个 CPU、2 GiB 内存和最大 12 GiB 虚拟磁盘。在软件确认实际 CLI、SDK 版本后再使用。原来使用外部 SSH 的配置会保留。
- **检查连接。** 使用专用有线网卡连接 Hand 2 或手套。可指定灵巧手、左手套、右手套。选择正确端口后才点击配置，并核对系统授权提示。网卡索引或设备地址变化后要重新选择。接口别名是临时配置。设备在非默认网段时可填写实际地址。不要把通用上网网卡用作专用设备网卡。
- **先预览，再跟随。** 选择手套、对应档案并打开预览。支持温度上报的手套会显示主控温度和有效 IMU 中的最高温。过温提示取自官方活动告警。离线或读数过期时清空，旧固件可能无此项。Mac「打开反馈窗口」显示当前会话的只读信息，关闭此窗口不会结束跟随。
- **应用和组件分开更新。** Mac 原生 CLI 随应用更新，可在设置中再次核验。内置 Linux 的 SDK 可通过现有组件维护入口检查。工作台升级使用新的 Mac 应用包。固件写入请按[官方固件升级指南](https://docs.wuji.tech/docs/zh/wuji-cli/latest/firmware-upgrade)操作，先结束工作台对该设备的占用。Mac 界面不会调用 Windows 交互写入程序。

## 兼容范围

内置 Linux 没有实现 Hand 1 USB 透传。需使用能访问 USB 设备的外部 Linux 控制端。Mac 上优先使用官方 SDK 映射，独立开源求解器的预置依赖为 x86_64。Hand 2.3 默认 MIT_V2，现有安培制动作不能在不匹配或未确认模式下执行。工作台不会自动替你切换模式。连接中断后需重新确认设备和启动操作。

资料位于 `~/Library/Application Support/WujiStudio`，程序日志为 `desktop.log`。内置环境位于 `~/.hand-workbench-runtime`，Lima 不使用个人的 `~/.lima`，只挂载工作台自己的控制目录。不要手动覆盖正在运行的控制目录。

## 验收和来源

仓库提供手动触发的 macOS 构建工作流，默认不自动发布。签名、依赖和架构校验不能验证实体网络或动作。需要在真实 Mac 上分别验收启动、页面材质、内置 Linux 冷启动、网卡切换、官方视图、标定、遥操作和多设备退出。

[WUJI 12 月发布记录](https://docs.wuji.tech/docs/zh/release-notes) · [官方 CLI 系统支持](https://docs.wuji.tech/docs/zh/wuji-cli/latest/first-device) · [Hand 2.3 控制模式](https://docs.wuji.tech/docs/zh/wuji-hand2/v2.3/version-compatibility) · [Lima](https://lima-vm.io/docs/installation/) · [Homebrew Lima 构件](https://formulae.brew.sh/formula/lima)

## English

This is an Apple silicon source and build kit for macOS 14 or later. Install Command Line Tools, ARM64 Python 3.12 and QEMU on the build machine. Open `Build-Mac.command` or run `bash Build-Mac.command` in the extracted directory. After verification, copy `dist/HandWorkbench.app` to Applications. It is ad hoc signed and has not been notarized. Initial Linux setup requires internet access. Use the native CLI for discovery and the official viewer. Choose built-in or external Linux for SDK control. Hand 1 USB requires an external controller. Use the official CLI for firmware updates. Physical Mac, VM and hardware acceptance remains separate from simulated checks.
