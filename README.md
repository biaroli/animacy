<p align="center"><img src="assets/logo.png" width="112" alt=""></p>
<h1 align="center">Animacy</h1>
<p align="center">在 Skyrim 里，用自己的话和 NPC 聊天。</p>
<p align="center"><a href="README.en.md">English</a> · <a href="#安装">安装</a> · <a href="#在游戏里">在游戏里</a></p>

<img src="docs/screenshots/animacy-console.png" width="1280" alt="Animacy 设置页里的演示对话与语音耗时">

在路上问随从刚才看见了什么，进城再叫一个人加入聊天。你让随从「在这里等我」，它就会停下。Animacy 会记住你们聊过的话，下次见面可以接着说。

## 安装

先装与游戏版本对应的 [SKSE](https://skse.silverlock.org/) 和 [Address Library](https://www.nexusmods.com/skyrimspecialedition/mods/32444)。在 MO2 里用「从压缩包安装模组」打开 Animacy 的压缩包，启用 `Animacy.esp`，然后用 SKSE 启动游戏。游戏会一并启动压缩包里的 Animacy 服务。

保持游戏运行，在浏览器里打开 [Animacy 设置](http://127.0.0.1:4998/ui/)。填入你要用的对话模型、语音识别和语音合成服务，再点各页的测试按钮。你可以为几个常见的角色单独指定音色。

## 在游戏里

和 NPC 互动时选「我想和你聊聊。」也可以用魔法菜单里的「交谈」或「交谈术」。想打字时，看着 NPC 按 `Enter` 就能打开一行输入。回车发送，`Esc` 收起。

对话接通后，按住 `V` 说话，松开提交。想插话就再按一次。按住键又没说话，NPC 会接着念刚才那句。回话显示在游戏字幕的位置。附近有剧情对白时，会等那句播完。

<img src="docs/screenshots/voice-settings.png" width="1280" alt="Animacy 语音设置页，可以设置音色和语音服务">

[查看许可证](LICENSE) · GNU AGPL v3.0
