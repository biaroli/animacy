# Animacy 协议

默认服务地址为 `http://127.0.0.1:4999`。监听非环回地址时，每个 HTTP 请求和 WebSocket 握手使用 `Authorization: Bearer <access_token>`。`GET /health` 检查进程是否可访问，`GET /v1/info` 列出游戏配置和接口能力。

## 原生 v1

向 `POST /v1/sessions` 发送 JSON。ID 字符串用八位十六进制，游戏也可直接发送整数。客户端以返回的 `session_id` 访问后续路由。

```json
{
  "game": "skyrim",
  "world_id": "my-save",
  "actors": [
    {"name": "旅人", "is_player": true, "ref_id": "00000014"},
    {"name": "铁匠", "ref_id": "00001234", "race": "NordRace", "gender": 0}
  ],
  "context": {"location": "龙堡", "hour": 15},
  "options": {"playback_ack": true, "stream_preview": true}
}
```

`options.listen` 设为 `"ptt"` 时，由服务按住按键录音、识别并回答，游戏端只负责显示和播放。轮到玩家时，`next` 加上 `hold_turn=1` 会一直等到轮次变化（最多 `wait` 秒）再返回，轮询的客户端不会空转。

| 路由 | 用法 |
| --- | --- |
| `POST /v1/sessions/{id}/input` | `{"text":"你知道这扇门吗？","request_id":"input-42"}`。也支持 Base64 编码的 `audio_wav_base64`。最近 128 个输入 ID 在该对话内去重。 |
| `POST /v1/sessions/{id}/context` | 更新 `context`，可选 `actors` 全量名单、`events` 和 `reply`。 |
| `GET /v1/sessions/{id}/next?wait=20` | 读取下一项。类型为 `line`、`action`、`player_turn`、`end` 或 `keepalive`。每场对话使用一个读取端。 |
| `POST /v1/sessions/{id}/playback` | 一句播完后发 `{"line_id":"1:0"}`。可选 `played_ms`。 |
| `POST /v1/sessions/{id}/interrupt` | 结束当前 NPC 轮次。可带 `line_id` 和 `played_ms`，保留已播部分。 |
| `POST /v1/sessions/{id}/heartbeat` | `{"paused":true}` 报告游戏暂停，并刷新会话活动时间。 |
| `GET /v1/audio/{clip_id}.wav` | 下载 `line` 返回的 `audio_url`。音频缓存在内存里，用完即可丢弃。 |
| `DELETE /v1/sessions/{id}` | 结束对话并保存记录。 |

`playback_ack` 默认开启。确认之前，服务保留当前台词用于重发，并等待确认再推进。连接丢失后，可用 `next?replay=1` 重新取回同一 `line_id`。播放器用这个 ID 去重。打断时按时长估算已播文字，截断处用省略号表示。若客户端只能报告交付，可用 `playback_ack:false`，台词交付时就进入记录。

事件接受字符串或对象 `{"text":"雪停了","key":"weather","context_only":true}`。同键的新事件替代未读的旧事件。`context_only` 事件不发起回复。希望某个普通事件在玩家轮次启动回复时，和它一起提交 `"reply":true`。动作结果也可按事件回传。

上下文还可提供 `game_days`、`weather`、`weather_id`、`weather_classification`、`nearby`、`custom`、`flags`。同一玩家的每个存档应使用稳定且独立的 `world_id`。角色可提供 `base_id`、`voice_type`、`relationship_rank`、`in_combat`、`is_enemy`、`equipment` 和 `custom_values`。带有 `is_animal`、`is_mannequin`、`can_speak`、`same_floor`、`same_cell` 或 `distance` 的数据可用于听距与参与者过滤。

### WebSocket

`GET /v1/sessions/{id}/stream` 接收输出。`line_ready` 对应 HTTP 的 `line`。客户端可发送带 `type` 的 `input`、`playback`、`interrupt` 或 `heartbeat` 消息。开启 `stream_preview` 后，已解析的语句可先发为 `text_delta`，流式 PCM 音频发为 `audio_chunk`。这些事件携带对应的 `line_id`。音频是 Base64 编码的单声道 `pcm_s16le`，采样率见 `sample_rate`。预生成可能并行，按台词顺序播放，使用最终的 `line_ready` 校对。重连时，未确认的台词会用原 ID 重发。

请求错误包含 `ok:false`、`code` 和 `error`。`409` 表示该会话的输出正在由另一客户端读取，或台词已取消或过期。

## Skyrim / Fallout 4 游戏端路由

已装好的 Skyrim、Fallout 4 游戏端脚本向 `POST /Mantella` 发送 `mantella_request_type`。路由名和 `mantella_` 开头的字段名由游戏端脚本写死，Animacy 原样接收。路由名称大小写均可。调用顺序为 `mantella_initialize`、`mantella_start_conversation`、轮询 `mantella_continue_conversation`、提交 `mantella_player_input`，最后 `mantella_end_conversation`。请求轮询时交替告诉服务使用哪个 `mantella_topicinfofile`。

```json
{"mantella_request_type":"mantella_initialize"}
```

```json
{"mantella_reply_type":"mantella_init_completed"}
```

没有台词准备好时，轮询会返回只含 `mantella_reply_type: mantella_npc_talk` 的对象，客户端再轮询一次。带台词的回复包含 `mantella_npc_talk` 嵌套对象。游戏端收到 `mantella_reply_type: error` 会直接结束对话，所以对话进行中服务不发这种回复：读不了的人物或环境字段跳过，其余照常处理；轮询失败时回复空的 `mantella_npc_talk` 让游戏再问一次，玩家输入失败时回复 `mantella_player_talk` 让玩家再说一次；连续失败 5 次才结束对话。服务重启后游戏发来的玩家输入带着人物和环境，服务据此重建对话，不打招呼，直接回答。只有开始对话的请求无效或类型未知时返回 `error`。

Skyrim 的服务端交付是 WAV 和可选的 LIP。Fallout 4 需要 `xWMAEncode.exe` 和 `Fuz_extractor.exe` 来生成 FUZ。Fallout 4 VR 文件桥通过 `fo4vr_bridge_folder/_mantella_communication.txt` 接收含 `mantella_route` 的 JSON 请求，再将同一文件原子替换为回复。

## 游戏配置

数据目录下的 `games/*.json` 可添加配置或用同名 ID 覆盖内置项。新配置可设 `extends`。常用字段包括 `family`、`sample_rate`、`text_limit`、`text_limit_unit`、`voice_delivery`、`topic_files`、`voice_folder`、`window_title`、`world`、`weather_texts` 和 `hearing_distance`。选择 `file_drop` 时，输出路径与话题名由配置和本地设置共同决定。

ElevenLabs 的实时识别和多上下文语音由可选 WebSocket 路径实现。[实时识别协议](https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime) · [多上下文语音协议](https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-multi-stream-input)
