# Animacy for Fallout 4

此包面向 Windows 版 Fallout 4 **1.10.163**。已在 Windows 编译，游戏内行为待实机验证。安装与该版本对应的 [F4SE](https://f4se.silverlock.org/) 和 [Address Library](https://www.nexusmods.com/fallout4/mods/47327)，然后用 MO2 安装 Animacy 压缩包。包内只有 F4SE 插件和本机服务，无需勾选 ESP。

1. 从 MO2 运行 F4SE，和一位 NPC 打开原版对话菜单。按 **F8** 选中当前说话人并启动服务。
2. 第一次使用时，保持游戏运行，打开 [Animacy 设置](http://127.0.0.1:4997/ui/)，设置并测试对话模型、语音识别和语音合成。如果首次连接时没有配置识别服务，配置好后再开始交谈。
3. 退出原版对话菜单，按住 **V** 说话，松开后等待回复。NPC 的文字显示在 HUD 通知区，配音从 Windows 默认音频设备播放。打开另一位 NPC 的对话菜单并按 **F8** 可邀他加入，对已加入的人重复操作可让他离开。在原版对话菜单外按 **F8** 结束整场交谈。服务设置可以更换麦克风键，插件 INI 中的 `TalkScanCode` 可以更换开始键。
4. 对已招募的同伴可以说「在这里等我」或「跟上我」。原生客户端支持八个动作：等待、恢复跟随、解除跟随、走向指定对象、攻击、停手、打开队友物品栏，以及邀请附近的人加入。涉及目标时要能从现场的人名中唯一确定对方。招募仍走原版对话。如果当前谈话里已经有一位同名角色，先让他离开，再邀请另一位。

想问派珀周围有什么，直接问就行。插件会更新当前地点、时间、天气、附近人物、装备的武器和战斗状态。想让她辨认屏幕上的某个东西，在「游戏与画面」将截图改成 `on_request`，把东西放到镜头里，再说「看看那个」。这次截图会随问题交给你配置的视觉模型。进入室内后，环境信息会清掉室外天气。

服务默认监听 4997，Skyrim 包默认监听 4998。两者默认读取同一份 Animacy 模型与音色设置。Fallout 4 原生客户端以 `fallout4-角色名` 区分玩家世界。同名的两个玩家角色会共享这个世界。概览页可以直接打开最近 200 行服务日志或游戏插件日志。插件日志在「文档/My Games/Fallout4/F4SE/AnimacyFallout4.log」。

## 编译与打包

在仓库根目录的 x64 Visual Studio 开发者终端运行，使用支持 C++23 的 MSVC、CMake、Git 和 vcpkg。首次配置会下载指定提交的 CommonLibF4。

```powershell
cmake -S clients/fallout4 -B .build/fo4 -G Ninja -DCMAKE_BUILD_TYPE=Release "-DCMAKE_TOOLCHAIN_FILE=$env:VCPKG_ROOT/scripts/buildsystems/vcpkg.cmake" -DVCPKG_TARGET_TRIPLET=x64-windows-static-md
cmake --build .build/fo4
python -m clients.fallout4.package --dll .build/fo4/AnimacyFallout4.dll --installed .build/fo4/vcpkg_installed/x64-windows-static-md --commonlib .build/fo4/_deps/commonlib-src --output .build/dist/Animacy-Fallout4-1.10.163.zip
```

打包命令使用安装了本项目及 PyInstaller 的 Python。可用 `--backend` 传入本次源码已构建的 AnimacyService 目录。

## 与 Skyrim 版的差异

Skyrim 有原生字幕、空间音频、嘴型、交谈术和文字输入。此 Fallout 4 客户端提供多人语音对话、HUD 文字、菜单暂停、语音打断和上述八个动作。下一代版、周年版和 VR 需要独立的运行时适配。已有游戏脚本使用的 HTTP 和 VR 文件协议仍由通用 Python 服务提供。

| 使用场景 | Animacy Skyrim | Animacy Fallout 4 | SkyrimNet |
| --- | --- | --- | --- |
| 和指定角色说话 | 选原版对话项、施法或打开单行输入；可用 V 插话 | 在原版对话里按 F8，可邀其他人加入；用 V 插话 | 支持语音、打字、群聊和打断 |
| 问 NPC 周围有什么 | 地点、时间、附近人物、手持装备、天气，可按需截图 | 同类场景数据、装备的武器，可按需截图 | 提供装备与物品感知，能根据角色所见所闻回应 |
| 回看一次卡顿 | 概览显示松键到语音交付的分段耗时，可打开服务日志 | 使用相同概览，另有 F4SE 插件日志 | 提供日志、调用追踪和按类型过滤的事件监视器 |
| 让世界里的 NPC 自行互动 | 原生客户端由玩家开场 | 原生客户端由玩家开场 | GameMaster 可以主动发起 NPC 场景 |
| 接第三方模组 | HTTP 和 WebSocket；会话声明可执行的动作 | 同一接口，游戏端实现八个动作 | 提供 Papyrus 和 C++ 模组接口 |

SkyrimNet 一栏依据该项目的 [功能说明](https://github.com/MinLL/SkyrimNet-GamePlugin/blob/main/docs/FEATURES.md) 和 [事件监视器文档](https://goncalo22.github.io/SkyrimNet-GamePlugin/Features/event-manager/)。
