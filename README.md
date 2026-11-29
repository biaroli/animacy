<p align="center"><img src="assets/logo.png" width="80" height="80" alt=""></p>
<h1 align="center">Animacy</h1>
<p align="center">在《上古卷轴 V》和《辐射 4》里，按住 V 和眼前的 NPC 说话。</p>
<p align="center">
  <a href="#安装"><strong>下载与安装</strong></a> ·
  <a href="#游戏里的对话">游戏里的对话</a> ·
  <a href="#架构">架构</a> ·
  <a href="docs/features.md">功能手册</a> ·
  <a href="README.en.md" lang="en">English</a>
</p>

在白漫城的母马横幅旅店，找胡尔达选「我想和你聊聊。」。她回答时，声音从柜台那边传来，台词出现在 Skyrim 原生字幕里。你可以按住 <kbd>V</kbd> 插话，也可以让她说完，再问下一句。

<p align="center">
  <a href="docs/screenshots/skyrim-hulda.png"><img src="docs/screenshots/skyrim-hulda.png" width="840" alt="母马横幅旅店里的胡尔达，屏幕下方显示她的中文回复"></a>
  <br><sub>Skyrim SE 1.5.97 实机截图。画面中的问候来自验收用的固定回复。</sub>
</p>

## 安装

先在游戏目录中右键 `SkyrimSE.exe` 或 `Fallout4.exe`，打开「属性 → 详细信息」查看产品版本。下列 Windows 压缩包各自带有游戏插件和 `AnimacyService.exe`，用 Mod Organizer 2（MO2）安装即可。NPC 的回复、识别和配音由你配置的本地或在线服务提供。[全部下载](https://github.com/biaroli/animacy/releases/tag/v0.2.0) · [获取 MO2](https://github.com/ModOrganizer2/modorganizer/releases)

| Windows 游戏版本 | 下载 Animacy | 对应版本的前置 |
| --- | --- | --- |
| Skyrim Special Edition **1.5.97** | [中文包](https://github.com/biaroli/animacy/releases/download/v0.2.0/Animacy-SkyrimSE-1.5.97-zh.zip) · [英文包](https://github.com/biaroli/animacy/releases/download/v0.2.0/Animacy-SkyrimSE-1.5.97-en.zip) | [SKSE64](https://skse.silverlock.org/) 和 [Address Library](https://www.nexusmods.com/skyrimspecialedition/mods/32444) |
| Fallout 4 **1.10.163** | [中文包（待实机验收）](https://github.com/biaroli/animacy/releases/download/v0.2.0/Animacy-Fallout4-1.10.163-zh.zip) | [F4SE](https://f4se.silverlock.org/) 和 [Address Library](https://www.nexusmods.com/fallout4/mods/47327) |

Skyrim 已在游戏内验证开场、字幕和播放。Fallout 4 已用编译后的客户端回放开场、语音和等待指令。[两款游戏的测试记录](docs/stability-report.md)

1. **装入 MO2。** 点左上角「从压缩包安装模组」，选择上表下载的 ZIP，在左栏勾选 Animacy。Skyrim 还要在右栏「插件」勾选 `Animacy.esp`。Fallout 4 包使用 F4SE 插件，左栏启用即可。
2. **启动并打开设置。** Skyrim 从 MO2 运行 **SKSE**，进主菜单后打开 [Skyrim 设置](http://127.0.0.1:4998/ui/)。Fallout 4 从 MO2 运行 **F4SE**，先和 NPC 打开原版对话菜单，按一次 <kbd>F8</kbd> 启动服务，再打开 [Fallout 4 设置](http://127.0.0.1:4997/ui/)。设置页由本机游戏服务提供，操作时保持游戏运行。
3. **配通对话和声音。** 在「对话模型」填 OpenAI Chat Completions 兼容地址、模型名和服务要求的密钥。保存后点「测试每个模型」。再到「语音」选麦克风、识别服务和合成服务，点「合成试听」听一句。可分别使用 ElevenLabs、OpenAI 兼容语音接口等服务，合成也支持 GPT-SoVITS。[模型与识别](docs/features.md#模型与识别) · [角色音色](docs/features.md#角色音色)
4. **说第一句。** Skyrim 找 NPC 选「我想和你聊聊。」。Fallout 4 在 NPC 原版对话菜单里用 <kbd>F8</kbd> 开场，再退出菜单。按住 <kbd>V</kbd> 问「我们现在在哪儿？」，说完松开。Skyrim 也可以看着 NPC 按 <kbd>Enter</kbd> 打字，先试通对话模型。

## 游戏里的对话

| 在游戏里试试 | NPC 会用到什么 |
| --- | --- |
| 和随从走出旅店，问「现在天气怎么样？」 | 游戏插件会更新地点、时间、室外天气、附近人物、武器和战斗状态。 |
| 对着架子说「看看上面放了什么」 | 在「游戏与画面」把截图设为 `on_request`。说到「看看」时，Animacy 把当前游戏画面随问题发给支持图片的模型。截图默认关闭。 |
| 「小帕，在这里等我。小红，跟我来。」 | 多人对话可以用角色名或已设置的昵称分别下令。常用指令在识别确认后就发给游戏。说「别跟过来」不会触发走近。等待和恢复跟随适用于已招募的同伴。 |
| 下次见面，接着聊上次的事 | 谈话结束后，各角色会留下摘要。到「角色记忆」可以按玩家和 NPC 找到条目，查看或修改。 |

**在 Skyrim**，找第二位 NPC 选「一起聊聊吧。」可以邀他加入，选「先聊到这儿。」可以告别。NPC 正在说话时按住 <kbd>V</kbd> 会暂停播放，空按后松手会续播。附近有剧情对白时，游戏台词优先。Skyrim 客户端还支持空间音频、口型、传送、施法和手势。[Skyrim 按键与配置](clients/skyrim/README.md)

**在 Fallout 4**，打开另一位 NPC 的对话菜单再按 <kbd>F8</kbd> 可以邀人，在菜单外按 <kbd>F8</kbd> 结束会话。回复显示在 HUD 通知区，配音从 Windows 默认设备播放。你可以让同伴等待、恢复跟随或离队，也可以让角色走向目标、攻击、停手、打开队友物品栏或邀请附近的人。[Fallout 4 操作与 SkyrimNet 功能对照](clients/fallout4/README.md)

## 架构

两个游戏各有一个原生插件，连到同一套本机对话服务。插件读取游戏状态、播放台词并执行动作。模型地址、人物记忆和语音服务都在游戏外管理。

```mermaid
flowchart TD
    S["Skyrim SE · SKSE64"] <-->|"场景、台词、动作"| A["AnimacyService · 本机会话"]
    F["Fallout 4 · F4SE"] <--> A
    U["浏览器设置与日志"] -.-> A
    A <-->|"转写与配音"| V["ASR / TTS 服务"]
    A <-->|"上下文、流式回复"| M["对话模型 · 可选视觉"]
    A <-->|"读取与保存"| H[("本机角色记忆")]
```

按住 <kbd>V</kbd> 时可以边录边识别。模型写完第一句，语音合成就能开始，游戏按句播放。在「运行概览」可以分辨是识别、模型首句、配音还是交给游戏的环节花了时间。[语音实测与测试条件](docs/stability-report.md) · [HTTP 与 WebSocket 接口](docs/protocol.md)

## 遇到问题

| 现象 | 先看哪里 |
| --- | --- |
| 设置页打不开 | 确认从 MO2 启动了对应的脚本扩展器。Skyrim 默认端口是 `4998`，Fallout 4 是 `4997`，后者在对话菜单里按过 F8 才会启动服务。 |
| 能打字，按 V 没有反应 | 「语音」里核对输入设备、识别服务和按键。用「识别这段录音」测试一段 WAV，然后切回游戏再按 V。 |
| 有字幕没声音，或 NPC 一直没回答 | 「合成试听」能单独测试配音。「运行概览」里有每轮耗时，以及最近 200 行服务日志和游戏插件日志。 |

<details>
<summary>查看「运行概览」的耗时图</summary>

![运行概览的示例会话，时间条分列模型首句和语音交付耗时](docs/screenshots/animacy-console.png)

</details>

[完整功能与排查手册](docs/features.md) · [编译 Skyrim 包](clients/skyrim/README.md#编译和打包) · [编译 Fallout 4 包](clients/fallout4/README.md#编译与打包) · [AGPL v3 许可](LICENSE)
