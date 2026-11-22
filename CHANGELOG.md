# Changes

## Unreleased

- Added Animacy's own Skyrim game client, an SKSE plugin built on CommonLibSSE-NG: talk key at the crosshair NPC, subtitles, voice played on the PC, playback reports, heartbeat, optional server start. Not yet tested in game.
- Native sessions can ask the server to listen with push-to-talk (`options.listen = "ptt"`), and a polling client can hold a poll during the player's turn (`next?hold_turn=1`) instead of spinning.
- Settings page: navigation indicator, inline help that follows the chosen option, change markers, toasts, Ctrl+S, and a per-turn waterfall on the overview.

Fixes from the 2026-11-22 Skyrim SE playtest:

- An actor row without a name no longer fails the whole game request. Unreadable rows are skipped, and an incomplete actor list never removes the other NPCs. The game ends a conversation on any error reply, so requests in the middle of a conversation no longer get one: a failed poll gets an empty reply, a failed player input asks the player again, and five failures in a row end the conversation with memories saved.
- The idle watchdog no longer ends a conversation while it waits for the player. A player input that arrives after the server restarted rebuilds the conversation from the participants and context it carries, without a greeting.
- Memories stored under the ASCII-only form of a world name ("1" for "碧落琉琴1") are read as well.
- Removed the Windows system voice and dictation. Speech comes only from configured services.
- Live speech recognition failures are logged with their reason.
- The game route on port 4999 is always on again. The data import command is now `animacy import`.

## 0.1.0

- Added the Skyrim / Fallout 4 game route on port 4999, the Fallout 4 VR file exchange and a native session API with HTTP and WebSocket output.
- Added profile-specific subtitle sizes and voice delivery, character-table lookup, and read-only import of characters, memories and voice settings from an earlier setup.
- Added speech providers, voice mapping, push-to-talk, microphone input and game-window screenshots.
- Added a bilingual local settings page with model and speech tests, per-action controls and live turn timings.
- Added local comparison scenarios for model stalls, TTS failures, interrupted input and repeated turns.
- Kept consecutive push-to-talk recordings in press order, stopped queued NPC speech on interruption, and rebuilt pending replies from the game's latest scene.
- Resumed local audio after an abandoned push-to-talk press, bounded each game poll by a single deadline, and showed the active turn stage in the settings UI.
- Treated a pause in “等我，回来” as part of a wait request and guarded against conflicting moves for the same NPC.
