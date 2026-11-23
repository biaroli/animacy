<p align="center">
  <img src="assets/logo.png" width="96" height="96" alt="">
</p>
<h1 align="center">Animacy</h1>
<p align="center">在 Skyrim 里，用自己的话和 NPC 聊天。</p>
<p align="center">
  <a href="#安装"><strong>安装</strong></a> ·
  <a href="#游戏里的对话">游戏里的对话</a> ·
  <a href="docs/features.md">功能手册</a> ·
  <a href="docs/features.md#排查问题">排查问题</a> ·
  <a href="README.en.md" lang="en">English</a>
</p>

在路上问随从刚才看见了什么，进城后再叫一个人加入聊天。NPC 的回话显示在 Skyrim 的原生字幕里，声音从说话的角色那里传来。下次见面，还可以接着聊上次的事。

<p align="center">
  <a href="docs/screenshots/animacy-console.png"><img src="docs/screenshots/animacy-console.png" alt="Animacy 运行概览，显示四轮演示对话的模型、语音合成和交付耗时"></a>
  <br><sub>运行概览中的演示会话。每条横条显示一轮回话从模型到游戏的耗时。</sub>
</p>

## 安装

目前的实机安装与游玩记录使用 **Windows 版 Skyrim Special Edition 1.5.97 和 Mod Organizer 2**。安装前准备与游戏版本配套的 [SKSE](https://skse.silverlock.org/) 和 [Address Library](https://www.nexusmods.com/skyrimspecialedition/mods/32444)。

从仓库[打包 Animacy ZIP](clients/skyrim/README.md#编译和打包)。一个 ZIP 里有 SKSE 插件、`Animacy.esp` 和本机服务，直接作为一个模组安装。

1. 在 MO2 用「从压缩包安装模组」打开 Animacy ZIP。左侧启用 Animacy，右侧勾选 `Animacy.esp`。
2. 选 MO2 右上角的 **SKSE** 启动游戏。如果弹出 Steam 提示，可以选 **Skip Steam** 继续。Animacy 服务会随游戏启动和关闭。
3. 保持游戏运行，打开 [Animacy 设置](http://127.0.0.1:4998/ui/)。在「对话模型」填服务地址、模型和所需密钥，保存后点「测试每个模型」。
4. 回到游戏，看着一位 NPC，按 <kbd>Enter</kbd> 输入一句话。先确认能看到回话字幕，再到「语音」配置麦克风和配音。[服务与音色设置](docs/features.md#模型与识别)

## 游戏里的对话

| 想做什么 | 怎么操作 |
| --- | --- |
| 开始聊天 | 在 NPC 的对话选项里选「我想和你聊聊。」也可以朝 NPC 施放「交谈」能力或「交谈术」。 |
| 说话或插话 | 对话中按住 <kbd>V</kbd>，说完松手。NPC 正在说话时，也可以按住键插话。 |
| 打字 | 看着 NPC 按 <kbd>Enter</kbd> 开启一行输入。回车发送，<kbd>Esc</kbd> 收起。 |
| 邀人或告别 | 找另一位 NPC 选「一起聊聊吧。」和谈话中的 NPC 告别时选「先聊到这儿。」 |

按住 <kbd>V</kbd> 又改变主意时，松手就能让 NPC 继续说。已经说完的句子会留在记录里。

回话按句播放，第一句准备好就能开口。附近有剧情对白时，Animacy 暂停自己的语音和字幕，等游戏台词播完再接上。

## 怎么运行

```mermaid
flowchart TD
    Game["Skyrim<br/>Animacy SKSE 插件"] <-->|"场景 · 台词"| Local["AnimacyService<br/>本机服务"]
    Browser["浏览器设置"] <--> Local
    Local <-->|"模型 · 识别 · 合成"| Providers["本地或在线服务"]
    classDef component fill:#1b1d25,stroke:#686873,color:#f5eee2
    classDef service fill:#edb45a,stroke:#9b662b,color:#251912
    class Game,Browser,Providers component
    class Local service
```

游戏端读取当前场景，负责原生字幕、角色发声、口型和动作。随游戏启动的本机服务处理录音、对话和记忆，按设置连接模型和语音服务。游戏端会回报台词的播放进度，插话时据此保留你已经听到的内容。

## 功能手册

| 想了解什么 | 查哪里 |
| --- | --- |
| 松开 V、连续插话、多人接话时会发生什么 | [开始和打断对话](docs/features.md#开始和打断对话) |
| NPC 知道什么、怎么修改角色背景和记忆 | [场景和画面](docs/features.md#场景和画面) · [角色与记忆](docs/features.md#角色与记忆) |
| 接入模型、配置麦克风和角色音色 | [模型与识别](docs/features.md#模型与识别) · [角色音色](docs/features.md#角色音色) |
| 开关 NPC 动作、找出哪一段在等 | [NPC 动作](docs/features.md#npc-动作) · [运行概览](docs/features.md#运行概览) |

<p align="center">
  <a href="docs/screenshots/voice-settings.png"><img src="docs/screenshots/voice-settings.png" alt="Animacy 语音输出设置，显示默认音色和按角色名设置的音色映射"></a>
  <br><sub>可以按游戏里的名字或声音类型为角色指定音色。</sub>
</p>

## 许可

[GNU AGPL v3.0](LICENSE)
