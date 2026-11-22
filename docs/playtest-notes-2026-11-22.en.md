# Play-log review

The source was the Mantella service log and Skyrim SE Papyrus log for 2026-11-22. In the 00:00–04:14 snapshot, the service logged 118 V releases, 108 recognized inputs and five short-press warnings. The median recognized input was 17 Chinese characters. The service also logged 180 silence timeouts, including repeated waits within a conversation.

## Interrupting and speaking twice

At 03:56, the player pressed V while the game was preparing an NPC line. Mantella recognized the request to teleport about 0.825 s after release and sent the action about 4.10 s after recognition. Another LLM request produced the spoken reply. The game logged the first line as ready to speak about 8.46 s after release. The audio device's actual start time is still to be measured.

In Animacy's push-to-talk mode, the second recording can start while the first one is being transcribed. Completed inputs go back to the game in press order. The game refreshes its context with the transcript. Animacy holds queued lines during that handoff and cancels the old reply when the input arrives. Holding V pauses local playback. An empty transcript or a cancellation phrase resumes the audio from the pause and preserves the delivered line. The existing game client controls the line it has already begun to play.

The regression test uses simulated key presses and microphone frames. It makes the second transcription finish first, then checks that the player's words arrive in order and the old NPC line is dropped after the scene update. The settings page shows available release-to-transcript and release-to-delivery times.

## Scene changes

One real event packet carried both Whiterun and Chillfurrow Farm as location updates. The adapter now uses the explicit location field when present and rejects older game-time snapshots. On a change of location, Animacy drops old combat events and queued lines. A reply that has yet to speak is rebuilt with fresh game notes.

## Commands, recognition and memory

- The action engine resolves addressees in the command's sentence. A group instruction to stop fighting still reaches the whole group when the next sentence mentions particular NPCs. It also deduplicates actions already delivered for input that gets merged.
- Character nicknames reach the action matcher. Configured STT corrections apply before the dialogue and action selection.
- Two ElevenLabs connection failures took about 13 seconds each. The default upload deadline is eight seconds, and a configured backup recognizer can use the same audio. The failover has a simulated-service regression test.
- Recent transcript excerpts can be recalled while a summary is pending. The conversation ID prevents duplicate recall after the summary lands.

The observed installation was Skyrim Special Edition. Its profile is `skyrim`. Real microphone, game audio and in-game interruption behavior still require a playthrough. See the [server comparison](stability-report.en.md) for the isolated replay results.
