# Changes

## 0.1.0

- Added Mantella-compatible HTTP, the Fallout 4 VR file bridge and a native session API with HTTP and WebSocket output.
- Added profile-specific subtitle sizes and voice delivery, character-table lookup, and read-only import of Mantella characters and memories.
- Connected the Parley speech providers, voice mapping, push-to-talk, microphone input and game-window screenshots.
- Added a bilingual local settings page with model and speech tests, per-action controls and live turn timings.
- Added local comparison scenarios for model stalls, TTS failures, interrupted input and repeated turns.
- Kept consecutive push-to-talk recordings in press order, stopped queued NPC speech on interruption, and rebuilt pending replies from the game's latest scene.
- Resumed local audio after an abandoned push-to-talk press, bounded each game poll by a single deadline, and showed the active turn stage in the settings UI.
- Added optional offline Windows speech and recognition, and switched away promptly when a realtime recognition session closed before commit.
- Treated a pause in “等我，回来” as part of a wait request and guarded against conflicting moves for the same NPC.
