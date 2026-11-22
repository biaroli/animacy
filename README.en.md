<p align="center"><img src="assets/logo.png" width="144" alt=""></p>
<h1 align="center">Animacy</h1>
<p align="center">NPCs in open-world games that hear you, see the scene, follow orders and remember what you talked about</p>
<p align="center"><a href="README.md">简体中文</a> · <a href="#install-and-run">Install</a> · <a href="docs/protocol.en.md">Protocol</a> · <a href="LICENSE">AGPL-3.0</a></p>

<img src="docs/screenshots/animacy-console.png" width="1280" alt="Animacy overview page with model, recognition, synthesis and delivery timings per turn">

Animacy is a Python service that runs on your PC. The game sends who is present, the location, time, weather and recent events. Animacy asks the language model you configured, splits the answer into lines, synthesises each line and hands the lines back to the game in order. Hold `V` to speak; on release your words are transcribed and the conversation goes on. The language model, speech synthesis and speech recognition all use endpoint URLs you enter, and API keys may be empty.

## State

| Part | State |
| --- | --- |
| Skyrim SE | Played in game for one evening on 2026-11-22. Three problems came up that evening; the Stability section lists their causes and fixes, each with a regression test. Not yet replayed in game after the fixes. |
| Skyrim VR, Fallout 4, Fallout 4 VR | Game profiles exist (subtitle length, voice file names, sample rate). Tested with simulated game requests only. |
| Starfield and other games | Native v1 API only; no game-side client yet. |
| Animacy's own Skyrim game client (SKSE plugin) | First version compiles: point the crosshair at an NPC and press `F3`; subtitles, voice played on the PC and `V` to speak all go through Animacy's own API, with no other dialogue mod needed. Not yet tested in game; voice from the NPC's position, lip sync, carrying out actions, dialogue options and spells are not done. See [clients/skyrim](clients/skyrim/README.md). |
| Installed Skyrim / Fallout 4 dialogue mods | Animacy also accepts the requests they send to port 4999 on this PC, which works until its own game client is complete. |

## What it does

**Conversation.** One-on-one, group talk with two or more NPCs, and NPC-only talk when the player is absent. In a group, the NPCs carry on after 6 seconds of your silence, at most 3 rounds in a row. A reply has at most 6 lines. If you speak while an NPC is talking, by default it finishes the current line and then answers you.

**Language models.** Any OpenAI-compatible `/v1/chat/completions` endpoint. You can list backup models as `model` or `model@URL of another service`. When the main model has not started answering after 6 seconds the next one is asked too, and the first to answer wins. A model that returns 429 (quota used up) is skipped for 10 minutes. When no model answers within 60 seconds the turn goes back to you instead of hanging. The system prompt stays the same from turn to turn and changes such as time and weather travel with your message, so services with prefix caching can reuse the whole prompt.

**Following orders.** 24 built-in actions: follow, stop following, wait, move to someone, lead the way, travel somewhere, teleport over, loot, gather ingredients, cast a spell, trade, open inventory, brawl, flee, add someone to the conversation, end the conversation and more. Short commands such as "follow me" or "teleport over" reach the game before the model answers. Tool calls are used when the endpoint supports them and keywords otherwise, chosen automatically. Each action can be switched off on the settings page.

**Awareness.** Location, in-game time, weather, people nearby with their distance, and game events (pickups, combat, gear changes). Events older than 120 seconds, events from before the last change of place, and fighting from before a fight ended are not sent to the model, so after the bear is dead and you have moved on the NPC stops talking about the bear. If the place changes before a reply is heard, the reply is written again for the new place; if it is already being spoken, it stops after the current line.

**Sight.** When you say "look at" or "take a look", Animacy captures the game window and sends the image with the next request to a model that accepts images. It can also send one every turn. Nothing is captured while the window is minimised.

**Memory.** Stored per save (world) and per character. When a conversation ends, the transcript is written to disk first and the model writes a summary in the background, so a failed summary loses nothing and is retried at the next start. The next conversation can use an excerpt of the last one while its summary is still being written. When one NPC's memories pass 4000 tokens, the oldest half is merged into one entry. Long conversations are compacted in the background at 60% of the context budget and at every change of place, without holding up replies.

**Speech.** ElevenLabs (HTTP streaming and multi-context WebSocket), OpenAI-compatible `/v1/audio/speech` (Kokoro, CosyVoice and others), a local GPT-SoVITS api_v2, and any HTTP API described by your own request template. Voices can be assigned per character name or voice type (such as FemaleNord); others get a fixed voice from the pool for their gender. If a line has no first audio byte after 2.5 seconds, a second request goes out on a new connection and the first to arrive is used. A failed line is retried 2 times and then sent to the backup speech service if one is set. Only when every path fails does the line go out as a subtitle without voice. Lip files can be made with the game's FaceFXWrapper; when that takes too long the line goes out without one. The first line can play on the PC's speakers while it downloads, with the rest handed to the game as usual.

**Listening.** Hold `V` to speak and release to send; presses shorter than 0.3 seconds get a hint to hold longer. Press again while the previous recording is still being transcribed and both reach the NPC in order. With ElevenLabs Scribe, recognition runs live while the key is held and falls back to uploading the recording on release when the live session fails. A table of misheard names fixes common recognition errors, and nicknames you use for NPCs are understood.

## Stability

The in-game problems of 2026-11-22 and their fixes:

- **The conversation closed right after it started, with "invalid game request fields".** The game sometimes sends an empty row without a name in its actor list. The server rejected the whole request with an error reply, and the game ends the conversation on any error reply. Unreadable actor rows are now skipped one by one, and a list with missing rows never removes the other NPCs.
- **After a pause, typed lines could not be sent.** A watchdog ended conversations when the game sent nothing for 600 seconds, but the game sends nothing while it waits for the player. That wait no longer counts. If the server restarted or already ended the conversation, a player input still carries the participants and context, and the server rebuilds the conversation from them and answers without a greeting.
- **NPCs forgot earlier conversations.** Earlier save folders kept only the ASCII letters and digits of the world name ("碧落琉琴1" was stored as "1"). Memories are now read under both names.

Rules that always hold:

- Every external wait has a limit: connecting, first byte, total time and the gap between two pieces of output are timed separately. A game poll waits at most 20 seconds; with no line ready by then, an empty reply lets the game ask again.
- No error reply is sent in the middle of a conversation. A failed poll gets an empty reply, a failed player input asks the player again, and only five failures in a row end the conversation, with memories saved.
- Only lines the game actually collected enter the conversation history, so the model remembers what you heard.
- Settings, memories and voice files are written to a temporary file that then replaces the old one, so a crash never leaves half a file. The voice files the game reads are written the same way.
- API keys can be stored as `file:path`, `env:NAME` or `ini:file#section.option` references, so the settings file holds only the reference. Keys that show up in logs are masked.
- No model is bundled and there is no built-in system voice to fall back to; speech comes only from services you configure.

## Install and run

Windows with Python 3.10 or later. The only required dependency is aiohttp; `[audio]` adds numpy and sounddevice for the microphone and local playback.

```powershell
python -m pip install ".[audio]"
python -m animacy serve
```

Then open <http://127.0.0.1:4999/ui/>. Data and logs live in `Documents\My Games\Animacy` by default; change it with `--data-dir` or the `ANIMACY_DATA_DIR` environment variable. The log is `logs\animacy.log` inside it.

The settings page has these pages: Overview, Language models, Voice, Game & vision, Dialogue & memory, NPC actions and Server. Every option has help text in Chinese and English. The model and the voices can be tested on their own, and a voice can be previewed before you switch to it.

## Using it in Skyrim

1. Make sure nothing else is listening on port 4999. Animacy stops with an error if the port is taken.
2. On the settings page, under Game & vision, choose `skyrim` (SE/AE) or `skyrimvr`, and set Mod voice folder to the game-side mod's voice folder, shaped like `<mod>\Sound\Voice\<plugin file name>`. With MO2, use the path inside that mod under `mods`.
3. Enter the language model and the speech service, and use the test buttons on the settings page.
4. Start Animacy first, then the game, and start a conversation the usual way.

To stop using it, close the Animacy window; port 4999 is free again.

<img src="docs/screenshots/voice-settings.png" width="1280" alt="Animacy speech output and voice settings">

## Importing earlier data

```powershell
python -m animacy import --from "C:\Users\you\Documents\My Games\<earlier user data folder>" --voice-config "<earlier config.ini>" --dry-run
```

This copies character tables, character override files and each NPC's conversation summaries; `--voice-config` also brings the ElevenLabs voice map and key settings. The source folders are only read, and keys are stored as references. Run it with `--dry-run` first to see what would be imported, then without it to write.

## Other games

The native v1 API uses HTTP and WebSocket and can run several conversations at once. A client opens a session, sends player input and game events, collects lines and audio in order, and reports each line once it has played, so only what was heard goes into the history. Events may carry a `key` (a newer event with the same key replaces the older one) and `context_only` (the NPC is told but does not reply). A new game needs one `games/*.json` profile and no code changes. Fields and examples are in [docs/protocol.en.md](docs/protocol.en.md).

## Development

```powershell
python -m pytest -q tests
python -m animacy check
```

377 tests, all against local fake services (fake language model, speech synthesis and speech recognition endpoints), with no network or API keys needed. `check` imports every module and validates the bundled JSON data.

| Folder | Contents |
| --- | --- |
| `animacy/core` | Settings registry, key references, log masking, atomic file writes |
| `animacy/llm` | OpenAI-compatible client, SSE parsing, backup model chain |
| `animacy/engine` | Conversation state machine, prompts, reply parsing, actions, memory, compaction |
| `animacy/games` | Game profiles, character tables, voice file delivery, data import |
| `animacy/protocols` | Skyrim / Fallout 4 game route, Fallout 4 VR file exchange, native v1 API |
| `clients/skyrim` | Animacy's own Skyrim game client (C++, CommonLibSSE-NG) |
| `animacy/voice`, `animacy/vision` | Speech synthesis and recognition, push-to-talk, local playback, lip files, window capture |
| `animacy/ui` | Settings page (no external URLs) |
| `tests`, `tools` | Tests and fake services, comparison scripts |

## License

[GNU Affero General Public License v3.0](LICENSE).
