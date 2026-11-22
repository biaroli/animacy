# Animacy 的 Skyrim 游戏端

一个 SKSE 插件（`Animacy.dll`），让 Skyrim SE / AE / VR 直接接 Animacy 的原生 v1 接口，不需要别的对话模组。

现在是第一版，已经能编译，**还没进游戏测过**。

## 第一版能做什么

- 准星对准一个 NPC 按 `F3` 开始对话，再按一次离开。读档或开新档时自动离开。
- 开始时把你和 NPC 的名字、编号、性别、种族、声音类型、距离，以及地点、游戏时间、天气、20 米内的人发给服务。每轮轮到你时刷新一次环境。
- 你按住 `V` 说话，由 Animacy 服务在电脑上录音和识别（`ServerPushToTalk=1`），插件不碰麦克风。
- NPC 的每句话在屏幕左上角显示字幕，语音在电脑上播放，播完一句向服务回报一句，没听到的话不进对话记录。
- 每 5 秒发一次心跳，带上游戏是否暂停。服务没开时可以按 `Animacy.ini` 里的命令自动拉起。

还没做：语音从 NPC 身上发出、口型、NPC 动作（跟随、带路这些会写进日志但不执行）、对话选项和法术、打字输入。

## 为什么不会拖垮游戏

插件里没有任何 AI 代码，只负责收发。所有网络请求都在单独的线程里，读取游戏数据时交给主线程做并且最多等 2 秒。离开对话不等网络：先停掉声音，再在后台通知服务。服务连不上、超时、返回错误时，只在屏幕上提示一句，游戏照常运行。

## 编译

需要 Visual Studio 2022 Build Tools（C++ 桌面开发）、CMake、Ninja 和 vcpkg。

```bat
set VCPKG_ROOT=D:\vcpkg
set VCPKG_DEFAULT_BINARY_CACHE=D:\vcpkg-cache
clients\skyrim\build.cmd
```

第一次会用 vcpkg 编译 CommonLibSSE-NG 6.7.1 和它的依赖，大约 8 分钟。生成的文件在 `build\release\Animacy.dll`。

## 安装到 MO2

1. 在 MO2 新建一个空模组，例如叫 Animacy。
2. 把 `Animacy.dll` 和 `Animacy.ini` 放进这个模组的 `SKSE\Plugins` 文件夹，勾选模组。
3. 先启动 Animacy 服务，再进游戏。

本机已经有别的程序占着 4999 端口时，在 Animacy 设置页把端口改掉，`Animacy.ini` 里的 `Port` 改成一样的。

日志在 `文档\My Games\Skyrim Special Edition\SKSE\Animacy.log`。
