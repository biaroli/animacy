# Animacy

[简体中文](README.md)

Animacy runs NPC dialogue for open-world games on your PC. Characters can use their bios, memories and current game events when they speak. The Mantella game client can start conversations, play subtitles and audio, and execute commands such as follow. Other clients can connect over native HTTP or WebSocket.

## Run it

Use Python 3.10 or later. Install the optional `audio` extra for microphone capture or PC speaker playback.

```powershell
python -m pip install .
python -m animacy check
python -m animacy serve --data-dir .\userdata --port 4999
```

Open the [local settings page](http://127.0.0.1:4999/ui). Set the OpenAI-compatible base URL and model in **Language models**. Supply a key if the endpoint requires one. With speech synthesis set to `none`, the game gets subtitles and silence WAVs with matching durations.

### Connect the Mantella game client

1. Select the profile that matches your game. The default is `skyrimvr`.
2. Set `game_mod_voice_path` to the active mod's `Sound\Voice\Mantella.esp` directory. In MO2, use the mod directory that provides those files.
3. Start a conversation in game with both sides configured for the same port. The default is `4999`.
4. For push-to-talk, enable **Use Hotkey to Start Mic** in Mantella's MCM. Bind **Open Text Prompt** to V and use the same key in Animacy.

| Game | Server support |
| --- | --- |
| Skyrim SE / VR | Mantella HTTP and the two dialogue WAV slots. Optional FaceFX lip files. |
| Fallout 4 / VR | Mantella conversation protocol and the VR file bridge. In-game voice needs FUZ packing tools. |
| Starfield / other games | Native API for dialogue, actions and audio. A game client is required. |

Opening a conversation and delivering its lines were verified in an isolated Skyrim SE save. See the [stability report](docs/stability-report.en.md) for speech and action test results. Skyrim currently uses the Mantella game client. A standalone Animacy game plugin remains to be built.

## Voice, vision and memory

- Speech synthesis supports ElevenLabs, OpenAI-compatible endpoints, GPT-SoVITS API v2 and HTTP templates. Assign voices by character name, voice type or a stable pool. Speech can retry or use a backup service.
- Speech recognition supports ElevenLabs, OpenAI-compatible endpoints and HTTP templates. If the ElevenLabs push-to-talk stream fails, the service uploads the recording.
- Select `windows` for speech and recognition with installed desktop voices and dictation languages. It can also serve as the backup when a primary voice service fails.
- A second press of V starts recording while the first recording is still being recognized. Inputs keep their original order. Holding V pauses local playback. Silence or a recognized cancellation phrase resumes it from the pause and keeps the delivered line in the transcript. The Mantella game client finishes a line it has already started.
- Skyrim uses game playback by default. You can play the first line locally, or play subsequent lines locally when the output is free. With PCM, playback can start before synthesis finishes.
- `vision_mode` can attach the game window to the current input. The configured model endpoint must accept images.
- The server writes a transcript by world and character before generating a summary in the background. If summarization fails, it can retry from the transcript. Native clients can confirm playback and report how many milliseconds played before an interruption.
- When the game reports a new location, the service drops queued lines and stale events from the old scene. Recent transcript excerpts are available while summaries are pending. See the [play-log review](docs/playtest-notes-2026-11-22.en.md).
- **Conversations & timings** shows whether the session is recording, waiting for the model, synthesizing speech or waiting for the game to pick up a line. Use **Language model** to check the primary and backup models independently.

## Import Mantella data

```powershell
python -m animacy import-mantella --from "D:\Mantella user data" --game skyrimvr --data-dir .\userdata --dry-run
python -m animacy import-mantella --from "D:\Mantella user data" --game skyrimvr --data-dir .\userdata
```

Repeat `--from` for the user data and `MantellaSoftware` directories. To use a CSV in place, add `--register-csv "D:\skyrim_characters.csv"`. Use `--world` to import one world's memories. The importer reads source files and writes to the Animacy data directory.

| Data | Location |
| --- | --- |
| Data directory | `Documents\My Games\Animacy`. Override with `--data-dir` or `ANIMACY_DATA_DIR`. |
| Settings and keys | `settings.json`. Secret fields accept `env:NAME` and `file:path`. Store cross-endpoint backup keys by URL in `secret_keys.json`. |
| Character overrides | `characters/<game>/` under the data directory. JSON or CSV. |
| Transcripts and memory | `worlds/<world>/` under the data directory. |

## Development

```powershell
python -m pytest -q tests
python -m tools.compare
```

`animacy/engine` handles conversation, context, actions and memory. `animacy/protocols` connects clients. `animacy/voice` and `animacy/vision` handle audio and screenshots. See the [protocol reference](docs/protocol.en.md) for session control, playback acknowledgements and game profiles.

The project license is undecided. The package ships without Mantella's character tables, audio or game mod.
