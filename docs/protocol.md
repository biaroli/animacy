# Animacy 协议

Skyrim 安装包使用 `http://127.0.0.1:4998`，Fallout 4 安装包使用 `http://127.0.0.1:4997`。单独运行服务时默认使用端口 `4999`。监听非环回地址的服务要求每个 HTTP 请求和 WebSocket 握手带 `Authorization: Bearer <access_token>`。`GET /health` 检查进程，`GET /v1/info` 列出游戏配置和接口能力。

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
  "context": {"location": "龙堡", "scene_id": "000165A6", "hour": 15},
  "options": {"playback_ack": true, "stream_preview": true, "actions": ["wait_here"]}
}
```

`options.actions` 声明客户端可以执行的动作。`options.listen` 设为 `"ptt"` 时，服务在按键期间录音并识别。再开启 `options.voice_handoff`，客户端通过 `/voice` 读取暂停状态和识别结果，把它们和当前台词的实际进度一同提交。轮到玩家时，`next?hold_turn=1` 可等到轮次改变或 `wait` 超时。

| 路由 | 用法 |
| --- | --- |
| `POST /v1/sessions/{id}/input` | `{"text":"你知道这扇门吗？","request_id":"input-42"}`。也支持 Base64 编码的 `audio_wav_base64`。最近 128 个输入 ID 在该对话内去重。 |
| `GET /v1/sessions/{id}/voice` | `paused` 为真时暂停本地播放。`input` 非空时提交 `{"voice_input_id":"<input.id>","playback":{"line_id":"1:0","played_ms":700}}`。没有台词在播时省略 `playback`，刚好播完时省略 `played_ms`。 |
| `POST /v1/sessions/{id}/context` | 更新 `context`，可选 `actors` 全量名单、`events` 和 `reply`。 |
| `GET /v1/sessions/{id}/next?wait=20` | 读取下一项。类型为 `line`、`action`、`player_turn`、`end` 或 `keepalive`。每场对话使用一个读取端。 |
| `POST /v1/sessions/{id}/playback` | 一句播完后发 `{"line_id":"1:0"}`。可选 `played_ms`。 |
| `POST /v1/sessions/{id}/interrupt` | 结束当前 NPC 轮次。可带 `line_id` 和 `played_ms`，保留已播部分。 |
| `POST /v1/sessions/{id}/heartbeat` | `{"paused":true}` 报告游戏暂停，并刷新会话活动时间。 |
| `GET /v1/audio/{clip_id}.wav` | 下载 `line` 返回的 `audio_url`。音频缓存在内存里，用完即可丢弃。 |
| `DELETE /v1/sessions/{id}` | 结束对话并保存记录。 |

`playback_ack` 默认开启。确认之前，服务保留当前台词用于重发，并等待确认再推进。连接丢失后，可用 `next?replay=1` 重新取回同一 `line_id`。播放器用这个 ID 去重。打断时按时长估算已播文字，截断处用省略号表示。若客户端只能报告交付，可用 `playback_ack:false`，台词交付时就进入记录。

事件接受字符串或对象 `{"text":"雪停了","key":"weather","context_only":true}`。同键的新事件替代未读的旧事件。`context_only` 事件不发起回复。希望某个普通事件在玩家轮次启动回复时，和它一起提交 `"reply":true`。动作结果也可按事件回传。

上下文还可提供 `game_days`、`weather`、`weather_id`、`weather_classification`、`nearby`、`custom`、`flags`。有些房间的名字相同，客户端可以用 `scene_id` 区分，换场景会清掉上一处未读的事件。同一角色的后续存档应复用稳定的 `world_id`。角色可提供 `base_id`、`voice_type`、`relationship_rank`、`in_combat`、`is_enemy`、`equipment` 和 `custom_values`。带有 `is_animal`、`is_mannequin`、`can_speak`、`same_floor`、`same_cell` 或 `distance` 的数据可用于听距与参与者过滤。

### WebSocket

`GET /v1/sessions/{id}/stream` 接收输出。`line_ready` 对应 HTTP 的 `line`。客户端可发送带 `type` 的 `input`、`playback`、`interrupt` 或 `heartbeat` 消息。开启 `stream_preview` 后，已解析的语句可先发为 `text_delta`，流式 PCM 音频发为 `audio_chunk`。这些事件携带对应的 `line_id`。音频是 Base64 编码的单声道 `pcm_s16le`，采样率见 `sample_rate`。预生成可能并行，按台词顺序播放，使用最终的 `line_ready` 校对。重连时，未确认的台词会用原 ID 重发。

请求错误包含 `ok:false`、`code` 和 `error`。`409` 表示该会话的输出正在由另一客户端读取，或台词已取消或过期。

## 游戏配置

数据目录下的 `games/*.json` 可添加配置或用同名 ID 覆盖内置项。新配置可设 `extends`。常用字段包括 `family`、`sample_rate`、`text_limit`、`text_limit_unit`、`voice_delivery`、`topic_files`、`voice_folder`、`window_title`、`world`、`weather_texts` 和 `hearing_distance`。选择 `file_drop` 时，输出路径与话题名由配置和本地设置共同决定。

ElevenLabs 的实时识别和多上下文语音由可选 WebSocket 路径实现。[实时识别协议](https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime) · [多上下文语音协议](https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-multi-stream-input)
