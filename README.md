<p align="center"><img src="assets/logo.png" width="144" alt=""></p>
<h1 align="center">Animacy</h1>
<p align="center">在天际省和 NPC 说话。</p>
<p align="center"><a href="README.en.md">English</a> · <a href="#skyrim">安装</a> · <a href="LICENSE">AGPL-3.0</a></p>

<img src="docs/screenshots/animacy-console.png" width="1280" alt="Animacy 运行概览，显示演示对话的模型、音频和交付耗时">

Animacy 在你电脑上接收游戏事件、收音并把台词送回游戏。NPC 会用各自的音色说话，也能根据地点、在场人物和此前的对话接着聊。

按住 `V` 说话，松开就发出去。上一句还在转写时也可以再按一次。临时改主意，松手后已播出的台词会留在记录里。走到新地方时，NPC 会用当前场景继续对话。

## Skyrim

用 Python 3.10 或更新版本，在项目目录运行。

```powershell
python -m pip install ".[audio]"
python -m animacy serve
```

打开[本机设置页](http://127.0.0.1:4999/ui/)。在「对话模型」填入 OpenAI 兼容地址和模型名，在「游戏与画面」选择 Skyrim SE 或 Skyrim VR，再到「语音」选麦克风、音色和按键。

游戏内的法术、字幕和语音播放通过 Mantella 游戏模组接入。使用 Mod Organizer 2 时，按 [MO2 安装说明](tools/mo2/README.md) 装好启动桥，再用原来的 SKSE 入口进游戏。

## 设置页

「运行概览」会显示识别、模型、合成和游戏取台词各花了多久。模型和语音可以分开试，换音色时也能先试听。

<img src="docs/screenshots/voice-settings.png" width="1280" alt="Animacy 的语音输出与音色设置">

## 许可

Animacy 是独立编写的项目，采用 [GNU Affero General Public License v3.0](LICENSE)。
