# Animacy and Mantella+Parley comparison

2026-11-21. Animacy ran through its normal CLI. Mantella ran from an isolated copy of the installed executable. Both received the same game HTTP requests with scripted model and speech responses. The source installation's file names, sizes and modification times matched before and after. See the [raw results](stability/results-2026-11-21.json).

First-line timings run from the turn request to the first HTTP reply containing a line. They include the fake LLM, fake TTS, output parsing and protocol delivery. Game playback, live providers and human turn-taking still need game acceptance.

| Scenario | Animacy | Mantella+Parley |
| --- | --- | --- |
| S1 One NPC | Median first line 24 ms | 406 ms |
| S2 First two models hang | Third model delivered at 2.047 s. Hung requests closed. | Third model delivered at 1.109 s. |
| S3 All models silent | Returned to the player at 62.000 s with no lines | 61.094 s with no lines |
| S4 One-hour quota error | Skipped that model on the next turn | Requested the same model again on the next turn |
| S5 Stream stalls after line one | First line 0.203 s, player turn at 20.015 s | Retest first line 0.063 s, player turn at 60.047 s |
| S6 Plain JSON and broken SSE | Both turns produced lines | Both turns produced lines |
| S7 TTS hangs, then returns 500 | Third request succeeded. Line at 2.032 s. | Third request succeeded. Line at 32.079 s. |
| S8 Two consecutive inputs | Both texts appeared in one LLM request | Both texts appeared in one LLM request |
| S9 Wait 90 seconds to poll | Got a line after resuming | Got a line after resuming |
| S10 Start over during a conversation | New conversation worked | New conversation worked |
| S11 Save a summary on end | Summary in the test world | Summary in the test world |
| S12 Malformed JSON | HTTP 200 with protocol error. Next initialization succeeded. | HTTP 500. Next initialization succeeded. |
| S13 Full-width colons and speaker switches | Both NPCs had a line | Only the first NPC had a line |
| S14 50 consecutive inputs | All 51 turns had lines. First-line P50/P90 16 / 31 ms. | All 51 turns had lines. 500 / 500 ms. |
| S15 Same ten-turn script | About 9,720 message tokens. Mean consecutive prefix 1,339 characters. | About 3,518 tokens. Mean prefix 1,023 characters. |
| S16 Stepped model output, 300 ms fake TTS | 18 lines over six turns. First-line P50/P90 516 / 547 ms. | 18 lines over six turns. 500 / 500 ms. |

### First-line fix

The first test of S5 delivered its first Animacy line in 20.015 s. The parser held the sentence-ending punctuation until it could check the next chunk. A stalled stream left it waiting for the idle deadline. When a plain first sentence ends, Animacy now gives the continuation 180 ms before releasing the sentence to TTS. In the retest, delivery fell to 0.203 s. The rest of the stream still follows the idle deadline. Open quotes, unfinished action calls and abbreviations keep their normal parsing rules.

The retest used distinct replies in the stress and prompt-budget scenarios so repeat filtering could not suppress their audio. S15 counts messages from streamed requests with one estimator. Actual billing and cache hits depend on the provider. Animacy sent more prompt tokens. Its S16 median and P90 were also higher in this sample. S7 reflects each program's timeout and retry behavior under the settings used.

### Skyrim SE replay, November 22

The same 16 protocol scenarios were replayed with `--game skyrim`. Animacy passed 16 and Mantella+Parley passed 13. When speech synthesis stalled and then returned HTTP 500, first-line delivery took 2.063 seconds and 32.093 seconds respectively. In the mid-stream stall scenario, first-line delivery took 0.203 seconds in Animacy and 0.125 seconds in Mantella.

An isolated Skyrim SE save also opened a six-person conversation through the installed game client and the live model proxy. First model text took 5.92 seconds and the first line reached the game protocol in 7.48 seconds. The game received three subtitle lines. ElevenLabs returned HTTP 401 for synthesis and uploaded recognition, so the first run used silent clips. A separate run through Animacy's Windows fallback synthesized a Chinese test sentence in about 0.58 seconds and transcribed it in about 0.76 seconds. One second of silence returned an empty transcript.

A second Skyrim SE run used Windows desktop speech, fixed model replies and a replayable recording. The opening line arrived in 1.09 seconds. Holding V for one second without speaking let both original lines finish with one model request. In the first command test, recognition clipped a phrase meaning “wait for me to return” and triggered both waiting and walking over. After the fix, the same recording interrupted ongoing playback and produced one wait action. From release, transcription took 1.03 seconds and the game protocol received the action at 3.38 seconds.

A same-hardware SkyrimNet playthrough still needs to be run. Its release notes cover streamed audio, model routing and prompt-prefix caching. [SkyrimNet releases](https://github.com/MinLL/SkyrimNet-GamePlugin/releases)

### Reproduce

```powershell
python -m tools.compare --mantella-install "..\SKSE\Plugins\MantellaSoftware"
python -m tools.compare --game skyrim --mantella-install "..\SKSE\Plugins\MantellaSoftware"
```

Logs and per-turn results go under `.tmp/comparison-*`. Skyrim VR recording, in-game voice and lip sync, action execution in game and perceived conversation latency remain unverified.
