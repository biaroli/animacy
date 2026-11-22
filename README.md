# Animacy

[English](README.en.md)

Animacy 在本机运行，为开放世界游戏里的 NPC 提供对话。角色根据人物资料、地点、天气、游戏事件和记忆回复。现有 Mantella 游戏端可以通过本机 HTTP 发起对话、播放字幕和语音、执行跟随等动作。其他客户端可以用原生 HTTP 或 WebSocket 接入。

## 启动

需要 Python 3.10 或更新版本。本机麦克风和扬声器使用可选的 `audio` 扩展。

```powershell
python -m pip install .
python -m animacy check
python -m animacy serve --data-dir .\userdata --port 4999
```

打开[本机设置页](http://127.0.0.1:4999/ui)，在 **对话模型** 里填写 OpenAI 兼容接口地址和模型名。接口启用了认证时再填密钥。语音设为 `none` 时，服务仍会生成字幕和等长的静音 WAV，可以先走通对话。

### 接入现有 Mantella 游戏端

1. 用设置页选择游戏配置。当前默认 `skyrimvr`。
2. 把 `game_mod_voice_path` 指到模组的 `Sound\Voice\Mantella.esp` 文件夹。MO2 安装使用实际生效的模组目录。
3. 确认游戏端端口与 Animacy 一致，再从游戏里发起对话。默认端口是 `4999`。
4. 用 V 说话时，在 Mantella 的 MCM 里打开 **Use Hotkey to Start Mic**，把 **Open Text Prompt** 绑定到 V。Animacy 的收音键使用同一个键。

| 游戏 | 服务端接入 |
| --- | --- |
| Skyrim SE / VR | Mantella HTTP 协议，写入游戏的两个话题 WAV 文件。可选 FaceFX 口型。 |
| Fallout 4 / VR | Mantella 对话协议，VR 支持文件桥。游戏内语音需要 FUZ 打包工具。 |
| Starfield / 其他游戏 | 原生 API 提供台词、动作和音频，需要相应的客户端。 |

已在 Skyrim SE 的隔离存档验证开场与台词交付。语音和动作的验收进度见[稳定性对照](docs/stability-report.md)。Skyrim 游戏端目前使用 Mantella 模组，Animacy 的独立游戏插件待实现。

## 语音、画面和记忆

- 合成端点支持 ElevenLabs、OpenAI 兼容接口、GPT-SoVITS API v2 和 HTTP 请求模板。音色可以按角色、声音类型或音色池分配。请求超时或失败时可以重试或使用备用服务。
- 识别支持 ElevenLabs、OpenAI 兼容接口和自定义模板。按键说话时，ElevenLabs 实时连接失败会改为上传录音。
- Windows 下可把合成和识别服务设为 `windows`，使用系统已有的音色和听写语言包。也可以把它设为备用服务，主服务出错时接上。
- 连按 V 时，第二段收音可以和第一段识别并行，提交顺序按实际说话顺序。长按 V 会暂停本机语音，收到有效插话才切换回复。空转写或说「算了」会从暂停处接着播，原台词保留在记录里。Mantella 游戏端会念完已经开始播放的那一句。
- Skyrim 默认由游戏播放。也可让电脑播放首句，或在本机输出空闲时播放后续语音。配置 PCM 时可以边收音频边播放。
- 开启 `vision_mode` 后，游戏窗口截图可随当前输入发给支持图片的模型。
- 对话结束后按世界和角色写入记录，摘要在后台生成。摘要失败时保留待处理记录。原生客户端可以确认播放完成，并在打断时报告已播放的毫秒数。
- 游戏送来新地点或更晚的场景快照后，服务撤掉旧场景尚未交付的台词，过滤旧事件。摘要完成前可召回最近的原始对话摘录。见[游玩日志复核](docs/playtest-notes-2026-11-22.md)。
- 设置页的**对话与延迟**会显示当前在收音、等待模型、合成语音还是等待游戏取台词。**对话模型**页可单独测试主模型和备用模型的连接与首个输出。

## 导入 Mantella 数据

```powershell
python -m animacy import-mantella --from "D:\Mantella 用户文件夹" --game skyrimvr --data-dir .\userdata --dry-run
python -m animacy import-mantella --from "D:\Mantella 用户文件夹" --game skyrimvr --data-dir .\userdata
```

`--from` 可重复使用，分别指向用户数据和 `MantellaSoftware`。用 `--register-csv "D:\skyrim_characters.csv"` 引用已有角色表，用 `--world` 选择要导入记忆的世界。导入源只读。

| 数据 | 位置 |
| --- | --- |
| 数据目录 | `文档\My Games\Animacy`。由 `--data-dir` 或 `ANIMACY_DATA_DIR` 覆盖。 |
| 设置与密钥 | `settings.json`。密钥字段支持 `env:变量名` 和 `file:路径`。跨服务备用模型的密钥可按服务 URL 写入 `secret_keys.json`。 |
| 角色覆盖 | 数据目录下的 `characters/<game>/`，支持 JSON 和 CSV。 |
| 记录与记忆 | 数据目录下的 `worlds/<world>/`。 |

## 开发与验证

```powershell
python -m pytest -q tests
python -m tools.compare
```

`animacy/engine` 处理对话、上下文、动作和记忆。`animacy/protocols` 接入游戏端。`animacy/voice` 和 `animacy/vision` 负责音频和截图。端点、播放确认和游戏配置格式见[协议文档](docs/protocol.md)。

项目许可待定。软件包不含 Mantella 角色表、音频和游戏模组。
