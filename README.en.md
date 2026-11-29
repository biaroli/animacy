<p align="center"><img src="assets/logo.png" width="80" height="80" alt=""></p>
<h1 align="center">Animacy</h1>
<p align="center">Hold V to talk to the NPC in front of you in Skyrim or Fallout 4.</p>
<p align="center">
  <a href="#install"><strong>Download &amp; install</strong></a> ·
  <a href="#in-game">In game</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="docs/features.en.md">Player guide</a> ·
  <a href="README.md" lang="zh-Hans">简体中文</a>
</p>

At the Bannered Mare in Whiterun, choose “I'd like to talk with you” in Hulda's dialogue menu. Her reply comes from behind the counter and appears in Skyrim's subtitles. Hold <kbd>V</kbd> to interrupt, or let her finish and ask a follow-up.

<p align="center">
  <a href="docs/screenshots/skyrim-hulda.png"><img src="docs/screenshots/skyrim-hulda.png" width="840" alt="Hulda at the Bannered Mare with a Chinese reply in Skyrim's subtitle area"></a>
  <br><sub>Captured in Skyrim SE 1.5.97. The greeting shown here was a fixed response used to test in-game dialogue.</sub>
</p>

## Install

In Windows Explorer, right-click `SkyrimSE.exe` or `Fallout4.exe` and check **Properties → Details → Product version**. Each ZIP below contains a native game plugin and `AnimacyService.exe`. Install it with Mod Organizer 2 (MO2). You supply the local or hosted services that write replies, transcribe your microphone and voice the NPCs. [All downloads](https://github.com/biaroli/animacy/releases/tag/v0.2.0) · [Get MO2](https://github.com/ModOrganizer2/modorganizer/releases)

| Windows game version | Download Animacy | Get the matching dependencies |
| --- | --- | --- |
| Skyrim Special Edition **1.5.97** | [English](https://github.com/biaroli/animacy/releases/download/v0.2.0/Animacy-SkyrimSE-1.5.97-en.zip) · [Chinese](https://github.com/biaroli/animacy/releases/download/v0.2.0/Animacy-SkyrimSE-1.5.97-zh.zip) | [SKSE64](https://skse.silverlock.org/) and [Address Library](https://www.nexusmods.com/skyrimspecialedition/mods/32444) |
| Fallout 4 **1.10.163** | [Chinese client (in-game test pending)](https://github.com/biaroli/animacy/releases/download/v0.2.0/Animacy-Fallout4-1.10.163-zh.zip) | [F4SE](https://f4se.silverlock.org/) and [Address Library](https://www.nexusmods.com/fallout4/mods/47327) |

Skyrim testing covered starting a conversation, subtitles and playback in game. The compiled Fallout 4 client passed a replay of starting a session, handling speech and issuing a wait command. [Game test records](docs/stability-report.en.md)

1. **Install the ZIP in MO2.** Choose **Install a new mod from an archive**, select your download, and enable Animacy in the left pane. For Skyrim, also tick `Animacy.esp` in the **Plugins** tab. The Fallout 4 package uses an F4SE plugin and only needs the left-pane entry enabled.
2. **Open the settings page.** For Skyrim, run **SKSE** from MO2 and open [Skyrim settings](http://127.0.0.1:4998/ui/?lang=en) once you reach the main menu. For Fallout 4, run **F4SE**, open an NPC's vanilla dialogue menu, and press <kbd>F8</kbd> once to start the service. Then open [Fallout 4 settings](http://127.0.0.1:4997/ui/?lang=en). Keep the game running while you configure it.
3. **Connect your model and voice services.** Under **Language models**, enter an OpenAI Chat Completions-compatible endpoint, model ID and any required key. Save and select **Test every model**. Under **Voice**, choose your microphone, recognition service and speech provider, then select **Synthesise a preview**. ElevenLabs and OpenAI-compatible speech endpoints are supported, as is GPT-SoVITS for synthesis. For English replies, choose `en` under **Dialogue & memory → Language NPCs speak**. [Models and recognition](docs/features.en.md#models-and-recognition) · [Character voices](docs/features.en.md#character-voices)
4. **Try a first conversation.** In Skyrim, choose “I'd like to talk with you.” In Fallout 4, use <kbd>F8</kbd> in the NPC's dialogue menu to start the conversation, then leave the menu. Hold <kbd>V</kbd>, ask “Where are we?”, and release the key. In Skyrim you can also look at an NPC and press <kbd>Enter</kbd> to test the model by typing.

## In game

| Try this | What the NPC can use |
| --- | --- |
| Step outside the inn and ask about the weather. | The game reports your location, the time, outdoor weather, nearby people, equipped weapons and combat state. |
| Look at a shelf and say “Take a look at that.” | Set screenshots to `on_request` under **Game & vision**. “Take a look” sends a game-window screenshot with the question to a model that accepts images. Screenshots are off by default. |
| Tell two recruited companions “Piper, wait here. Nick, follow me.” | Group dialogue recognizes character names and configured nicknames. A confirmed command can reach the game before the NPC answers. Saying “Do not follow me” won't issue a follow command. |
| Meet again and pick up an earlier conversation. | Each participant gets a summary after the conversation ends. Open **Character memories** to find, read or edit entries by player and NPC. |

**In Skyrim**, choose “Join our conversation.” with another NPC to invite them, or “Let's talk later.” to say goodbye. Holding <kbd>V</kbd> during a reply pauses it. Release the key without speaking and the line resumes. Nearby scripted dialogue takes priority. The Skyrim client also supports positional audio, lip sync, teleporting, casting spells and gestures. [Skyrim client settings](clients/skyrim/README.md)

**In Fallout 4**, press <kbd>F8</kbd> in another NPC's dialogue menu to invite them. Press it outside the menu to end the session. Replies appear as HUD notifications and play through the default Windows audio device. The client handles eight actions. Companions can wait, resume following or be dismissed. The other actions walk to a target, attack, stand down, open a teammate's inventory or invite someone nearby. Plugin prompts are in Chinese. [Fallout 4 client guide and SkyrimNet feature comparison (Chinese)](clients/fallout4/README.md)

## Architecture

Each game has its own native plugin. Both use the same local conversation service. The plugin reads the scene, plays lines and executes actions. AnimacyService manages the model connections, speech providers and character memories.

```mermaid
flowchart TD
    S["Skyrim SE · SKSE64"] <-->|"Scene, lines, actions"| A["AnimacyService · local sessions"]
    F["Fallout 4 · F4SE"] <--> A
    U["Browser settings and logs"] -.-> A
    A <-->|"Transcripts and audio"| V["ASR / TTS services"]
    A <-->|"Context and streamed replies"| M["Dialogue model · optional vision"]
    A <-->|"Read and save"| H[("Local character memories")]
```

Recognition can start while you hold <kbd>V</kbd>. Speech synthesis can begin as soon as the model finishes its first sentence, and the game plays lines in order. **Overview** shows where a turn spent its time, from transcription and model output to speech synthesis and handoff to the game. [Latency measurements and test conditions](docs/stability-report.en.md) · [HTTP and WebSocket protocol](docs/protocol.en.md)

## Troubleshooting

| Symptom | First check |
| --- | --- |
| The settings page won't open | Launch the script extender from MO2. Skyrim uses port `4998`. Fallout 4 uses `4997` and starts the service on the first F8 press in an NPC dialogue menu. |
| Typing works but V does nothing | Check the input device, recognition service and key under **Voice**. Use **Transcribe the recording** with a WAV sample, then switch back to the game to test V. |
| Subtitles are silent or a reply takes a long time | **Synthesise a preview** tests the voice provider on its own. **Overview** shows turn timings and links to the latest 200 lines from the service and plugin logs. |

<details>
<summary>See a turn in the Overview timing chart</summary>

![Example conversation in Overview with timings for the first model sentence and speech delivery](docs/screenshots/animacy-console.en.png)

</details>

[Player guide and troubleshooting](docs/features.en.md) · [Build the Skyrim package](clients/skyrim/README.md#build-and-package) · [Build the Fallout 4 package (Chinese)](clients/fallout4/README.md#编译与打包) · [AGPL v3 license](LICENSE)
