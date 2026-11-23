# Animacy 的 Skyrim 游戏端

MO2 安装与游戏内用法见[项目首页](../../README.md#安装)。一个压缩包包括 SKSE 插件、对话和法术用的 `Animacy.esp`，以及退出游戏时会一同关闭的本地服务。

## 配置

`SKSE\Plugins\Animacy.ini` 里可以改服务端口、输入键、音量和空间音频。`[TextInput]` 下的 `Enabled=0` 可以隐藏文字输入。语音键和角色音色在 [Animacy 设置](http://127.0.0.1:4998/ui/) 中。插件日志在 `文档\My Games\Skyrim Special Edition\SKSE\Animacy.log`。

## 编译和打包

安装 Visual Studio 2022 Build Tools 的 C++ 桌面开发组件、CMake、Ninja 和 vcpkg。以下命令在仓库根目录运行。

### Build and package

Install Visual Studio 2022 Build Tools with **Desktop development with C++**, CMake, Ninja, and vcpkg. Run these commands from the repository root. Set `VCPKG_ROOT` to your vcpkg folder.

```bat
set VCPKG_ROOT=D:\vcpkg
clients\skyrim\build.cmd
ctest --test-dir clients\skyrim\build\release --output-on-failure
```

用独立的 Python 环境打包，在环境中安装项目的音频依赖和 PyInstaller。

Use a separate Python environment for packaging. Install Animacy's audio dependencies and PyInstaller there, then run the packaging command. Use `--language en` and an English output filename for the English mod archive.

```bat
python -m pip install ".[audio]" pyinstaller
python -m clients.skyrim.tools.package --dll clients/skyrim/build/release/Animacy.dll --installed clients/skyrim/build/release/vcpkg_installed/x64-windows-static-md --work-dir .build/package --output .build/Animacy-Skyrim-zh.zip --language zh
```

`--language en` 生成英文版。游戏端只向模型开放自己实现的动作，并在一句台词播完后确认交付。接口字段见[原生协议](../../docs/protocol.md)。
