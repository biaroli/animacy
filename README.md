<p align="center">
  <img src="assets/logo.png" width="96" height="96" alt="">
</p>
<h1 align="center">Animacy</h1>
<p align="center">在 Skyrim 里，用自己的话和 NPC 聊天。</p>
<p align="center">
  <a href="#安装"><strong>安装</strong></a> ·
  <a href="#游戏里的对话">游戏里的对话</a> ·
  <a href="#模型与音色">模型与音色</a> ·
  <a href="#常见问题">常见问题</a> ·
  <a href="README.en.md" lang="en">English</a>
</p>

在路上问随从刚才看见了什么，进城后再叫一个人加入聊天。NPC 的回话显示在 Skyrim 的原生字幕里，声音从说话的角色那里传来。下次见面，还可以接着聊上次的事。

<p align="center">
  <a href="docs/screenshots/animacy-console.png"><img src="docs/screenshots/animacy-console.png" alt="Animacy 运行概览，显示四轮演示对话的模型、语音合成和交付耗时"></a>
  <br><sub>运行概览里的演示会话。每条横条对应一轮回话。</sub>
</p>

## 安装

已在 Windows 上用 Mod Organizer 2 实测 Skyrim Special Edition 1.5.97。安装前先准备与游戏版本配套的 [SKSE](https://skse.silverlock.org/) 和 [Address Library](https://www.nexusmods.com/skyrimspecialedition/mods/32444)。

一个 ZIP 内含游戏插件、对话与法术，以及随游戏启动的本地服务。可以从仓库[生成客户端安装包](clients/skyrim/README.md#编译和打包)。

1. 在 MO2 用「从压缩包安装模组」打开 Animacy ZIP。左侧启用 Animacy，右侧勾选 `Animacy.esp`。
2. 选 MO2 右上角的 **SKSE** 启动游戏。如果弹出 Steam 提示，可以选 **Skip Steam** 继续。Animacy 服务会随游戏启动和关闭。
3. 保持游戏运行，打开 [Animacy 设置](http://127.0.0.1:4998/ui/)。在「对话模型」填服务地址、模型和服务要求的密钥，保存后点「测试每个模型」。想开口说话或听到回话，再配置「语音」。

## 游戏里的对话

| 想做什么 | 怎么操作 |
| --- | --- |
| 开始聊天 | 在 NPC 的对话选项里选「我想和你聊聊。」也可以朝 NPC 施放「交谈」能力或「交谈术」。 |
| 说话或插话 | 对话中按住 <kbd>V</kbd>，说完松手。NPC 正在说话时，也可以按住键插话。 |
| 打字 | 看着 NPC 按 <kbd>Enter</kbd> 开启一行输入。回车发送，<kbd>Esc</kbd> 收起。 |
| 邀人或告别 | 找另一位 NPC 选「一起聊聊吧。」和谈话中的 NPC 告别时选「先聊到这儿。」 |

按住 <kbd>V</kbd> 又改变主意时，松手就能让 NPC 继续说。已经说完的句子会留在记录里。

回话按句播放，第一句准备好就能开口。附近有剧情对白时，Animacy 暂停自己的语音和字幕，等游戏台词播完再接上。

### 场景、记忆和动作

NPC 会根据当前地点、时间和附近的人接话。换了场景，下一轮会用更新后的环境信息。需要让 NPC 看游戏画面时，可以在「游戏与画面」打开截图，并使用能读图的对话模型。

在「对话与记忆」可以查看和修改角色记忆，也可以补写角色背景、选择 NPC 回复的语言。想让随从停在原地，直接对她说「在这里等我」。跟随、等待等动作可以在「NPC 动作」里逐项开关。

## 模型与音色

可以混用本机和在线服务。配好对话模型，就能在游戏里打字并看到字幕。麦克风和配音可以各自开关。设了备用模型后，主模型出错或迟迟没有开口时，Animacy 会尝试备用模型。

| 要配置什么 | 去哪里设置 | 支持的接口 |
| --- | --- | --- |
| 对话模型 | 对话模型 | OpenAI Chat Completions 兼容接口 |
| 语音输入 | 语音 → 语音输入 | ElevenLabs Scribe、OpenAI 兼容转写接口、自定义 HTTP |
| 语音输出 | 语音 → 语音输出 | ElevenLabs、OpenAI 兼容语音接口、GPT-SoVITS、自定义 HTTP |

给某位 NPC 单独配音时，在「语音输出」的 **音色映射** 填写游戏里的角色名和服务里的音色。例如在 ElevenLabs 中，用角色名对应 `voice_id`。

```json
{
  "伊芮": "YOUR_VOICE_ID"
}
```

把示例换成你自己的角色名和音色 ID，再保存。也可以按 `FemaleEvenToned` 这类游戏声音类型分配。在「语音」页点「合成试听」确认服务能出声，再进游戏听指定 NPC 的音色。角色台词合成失败时会先重试，仍失败就保留这句字幕。

<p align="center">
  <a href="docs/screenshots/voice-settings.png"><img src="docs/screenshots/voice-settings.png" alt="Animacy 语音输出设置，显示默认音色和按角色名设置的音色映射"></a>
  <br><sub>语音输出里的角色音色映射示例。</sub>
</p>

## 常见问题

<details>
<summary>设置页打不开</summary>

确认游戏仍在运行，且它是从 MO2 的 SKSE 启动的。若改过 <code>Animacy.ini</code> 的 <code>Port</code>，打开设置页时也换成对应端口。

</details>

<details>
<summary>能打字，但按 V 没反应</summary>

在「语音输入」选好语音识别服务并保存。确认「麦克风」和「按键说话的键」设置正确，再切回 Skyrim 窗口按住说话。可以在「连接测试」上传一段 WAV，用「识别这段录音」检查服务。

</details>

<details>
<summary>有字幕但没有声音，或者角色音色不对</summary>

先用「合成试听」检查服务。指定角色的音色用游戏里显示的名字匹配，核对「音色映射」里的名字和音色 ID 后，回游戏开一段新对话确认。

</details>

## 许可

[GNU AGPL v3.0](LICENSE)
