# Animacy protocol

The Skyrim package uses `http://127.0.0.1:4998`, and the Fallout 4 package uses `http://127.0.0.1:4997`. A standalone service defaults to port `4999`. Non-loopback listeners require `Authorization: Bearer <access_token>` on HTTP requests and WebSocket handshakes. Use `GET /health` to see if the process is reachable and `GET /v1/info` for profiles and capabilities.

## Native v1

Send a JSON object to `POST /v1/sessions`. Use eight-digit hexadecimal strings or integers for form IDs. Use the returned `session_id` for subsequent requests.

```json
{
  "game": "skyrim",
  "world_id": "my-save",
  "actors": [
    {"name": "Traveller", "is_player": true, "ref_id": "00000014"},
    {"name": "Smith", "ref_id": "00001234", "race": "NordRace", "gender": 0}
  ],
  "context": {"location": "Dragonsreach", "hour": 15},
  "options": {"playback_ack": true, "stream_preview": true}
}
```

With `options.listen` set to `"ptt"`, the server records while its push-to-talk key is held, transcribes and answers; the game client only shows and plays lines. During the player's turn, `next` with `hold_turn=1` waits until the turn changes (at most `wait` seconds), so a polling client does not spin.

| Route | Use |
| --- | --- |
| `POST /v1/sessions/{id}/input` | Submit `{"text":"Where does the road go?","request_id":"input-42"}` or `audio_wav_base64`. The session remembers the latest 128 request IDs to deduplicate inputs. |
| `POST /v1/sessions/{id}/context` | Update `context`, with an optional full `actors` roster, `events` and `reply`. |
| `GET /v1/sessions/{id}/next?wait=20` | Get one `line`, `action`, `player_turn`, `end` or `keepalive` event. Use one reader per session. |
| `POST /v1/sessions/{id}/playback` | Acknowledge a played line with `{"line_id":"1:0"}` and optional `played_ms`. |
| `POST /v1/sessions/{id}/interrupt` | Cut the current NPC turn. Send `line_id` and `played_ms` to keep the heard portion. |
| `POST /v1/sessions/{id}/heartbeat` | Report `{"paused":true}` and refresh the idle clock. |
| `GET /v1/audio/{clip_id}.wav` | Download the `audio_url` on a line. The server keeps recent clips in memory. |
| `DELETE /v1/sessions/{id}` | End a session and save its transcript. |

`playback_ack` defaults to true. Animacy holds the current line for acknowledgement before advancing. Retrieve an unacknowledged line with `next?replay=1`. Deduplicate playback by `line_id`. Interrupted text is estimated from the reported playback duration and marked with an ellipsis. Set `playback_ack:false` if your client treats delivery as playback.

Events can be strings or objects such as `{"text":"The snow stopped","key":"weather","context_only":true}`. A newer event replaces an unread event with the same key. Context-only events update what the NPC knows. Use `"reply":true` with a regular event to start a reply from the player turn. Clients can submit action results as events.

Context may also include `game_days`, `weather`, `weather_id`, `weather_classification`, `nearby`, `custom` and `flags`. Use a stable, distinct `world_id` for each save. Actors may also include `base_id`, `voice_type`, `relationship_rank`, `in_combat`, `is_enemy`, `equipment` and `custom_values`. Optional `is_animal`, `is_mannequin`, `can_speak`, `same_floor`, `same_cell` and `distance` fields support participation and hearing filters.

### WebSocket

`GET /v1/sessions/{id}/stream` streams deliveries. `line_ready` is the WebSocket form of `line`. Send messages whose `type` is `input`, `playback`, `interrupt` or `heartbeat`. With `stream_preview` enabled, the server can send parsed sentences as `text_delta` and streaming PCM as `audio_chunk` before the completed clip. Each event carries a `line_id`. PCM chunks are Base64-encoded mono `pcm_s16le` and carry a `sample_rate`. Synthesis may run ahead, so buffer chunks by line and play in order. On reconnection the server replays an outstanding line with its original ID.

Request errors contain `ok:false`, `code` and `error`. A `409` means the session already has an output reader or the requested line expired or was cancelled.

## Skyrim / Fallout 4 game route

The installed Skyrim and Fallout 4 game scripts send requests to `POST /Mantella`. The route and the field names starting with `mantella_` are fixed by those scripts, so Animacy accepts them as they are. Route matching is case-insensitive. Use `mantella_initialize`, `mantella_start_conversation`, `mantella_continue_conversation`, `mantella_player_input` and `mantella_end_conversation` in the request's `mantella_request_type` field. The game client chooses the voice slot through `mantella_topicinfofile`.

```json
{"mantella_request_type":"mantella_initialize"}
```

```json
{"mantella_reply_type":"mantella_init_completed"}
```

A continue request that times out returns `mantella_reply_type: mantella_npc_talk` so the game can poll again. A completed line has a nested `mantella_npc_talk` object. The game ends the conversation on any `mantella_reply_type: error`, so the server never sends one in the middle of a conversation. Unreadable actor or context fields are skipped and the rest of the request applies. A failed poll is answered with an empty `mantella_npc_talk` so the game polls again, and a failed player input with `mantella_player_talk` so the player can say it again. Five failures in a row end the conversation. After a server restart, a player input still carries the participants and the context, so the server rebuilds the conversation from them and answers without a greeting. Only an unusable start request or an unknown request type returns `error`.

Skyrim uses WAV files and optional LIP files. Fallout 4 needs `xWMAEncode.exe` and `Fuz_extractor.exe` to pack FUZ audio. For Fallout 4 VR, set `fo4vr_bridge_folder`. The bridge reads JSON from `_mantella_communication.txt`, accepts requests containing `mantella_route` and replaces the file with a reply.

## Game profiles

Put profile JSON under `games/` in your data directory. Set an existing `id` to override built-in values, or add `extends` to inherit a profile. Fields include `family`, `sample_rate`, `text_limit`, `text_limit_unit`, `voice_delivery`, `topic_files`, `voice_folder`, `window_title`, `world`, `weather_texts` and `hearing_distance`. With `file_drop`, the profile and local settings determine the output directory and voice filenames.

ElevenLabs realtime recognition and multi-context speech use optional WebSocket paths. [Realtime recognition reference](https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime) · [Multi-context speech reference](https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-multi-stream-input)
