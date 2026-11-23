<p align="center">
  <img src="assets/logo.png" width="96" height="96" alt="">
</p>
<h1 align="center">Animacy</h1>
<p align="center">Talk to Skyrim NPCs in your own words.</p>
<p align="center">
  <a href="#install"><strong>Install</strong></a> ·
  <a href="#in-game">In game</a> ·
  <a href="docs/features.en.md">Player guide</a> ·
  <a href="docs/features.en.md#troubleshooting">Troubleshooting</a> ·
  <a href="README.md" lang="zh-Hans">简体中文</a>
</p>

Ask a follower what she saw on the road. When you reach town, invite someone else into the conversation. NPC replies appear in Skyrim's subtitles and you hear them from where the character is standing. The next time you meet, you can pick up where you left off.

<p align="center">
  <a href="docs/screenshots/animacy-console.en.png"><img src="docs/screenshots/animacy-console.en.png" alt="Animacy Overview showing model, speech synthesis, and delivery timings for four example replies"></a>
  <br><sub>An example session in Overview. Each bar shows how long one reply took to reach the game.</sub>
</p>

## Install

The tested setup is **Skyrim Special Edition 1.5.97 on Windows with Mod Organizer 2**. Install [SKSE](https://skse.silverlock.org/) and [Address Library](https://www.nexusmods.com/skyrimspecialedition/mods/32444) for your game version.

The SKSE plugin, `Animacy.esp`, and the local service come in one ZIP that MO2 installs as one mod. [Build the ZIP from source](clients/skyrim/README.md#build-and-package).

1. In MO2, choose **Install a new mod from an archive** and select the Animacy ZIP. Enable Animacy in the left pane and tick `Animacy.esp` in the right pane.
2. Select **SKSE** in MO2's executable menu and run it. If MO2 prompts for Steam, you can choose **Skip Steam**. The Animacy service starts and stops with the game.
3. With Skyrim running, open [Animacy settings](http://127.0.0.1:4998/ui/?lang=en). Under **Language models**, enter your endpoint, model, and any required API key. Save, then select **Test every model**.
4. Back in Skyrim, look at an NPC and press <kbd>Enter</kbd> to type a line. Once you see a reply in the subtitles, open **Voice** to set up your microphone and NPC voices. [Model and speech settings](docs/features.en.md#models-and-recognition)

## In game

| To | Do this |
| --- | --- |
| Start a conversation | Choose “I'd like to talk with you.” in an NPC's dialogue menu, or cast the **Converse** power or **Converse Spell** at them. |
| Speak or interrupt | During a conversation, hold <kbd>V</kbd> while you speak and release it to send. You can do this while the NPC is talking. |
| Type | Look at an NPC and press <kbd>Enter</kbd> for a single input line. Press <kbd>Enter</kbd> to send it or <kbd>Esc</kbd> to close it. |
| Invite someone or leave | Choose “Join our conversation.” with another NPC. When you're ready to go, use “Let's talk later.” with someone in the conversation. |

If you hold <kbd>V</kbd> and change your mind, let go without speaking and the NPC will carry on. Lines you've already heard stay in the conversation history.

NPCs can start speaking as soon as the first sentence is ready. When Skyrim plays nearby scripted dialogue, Animacy pauses its own voice and subtitles until the game line finishes.

## How it works

```mermaid
flowchart TD
    Game["Skyrim<br/>Animacy SKSE plugin"] <-->|"Scene and dialogue"| Local["AnimacyService<br/>Local service"]
    Browser["Browser settings"] <--> Local
    Local <-->|"Models and speech"| Providers["Local or hosted services"]
    classDef component fill:#1b1d25,stroke:#686873,color:#f5eee2
    classDef service fill:#edb45a,stroke:#9b662b,color:#251912
    class Game,Browser,Providers component
    class Local service
```

The game plugin reads the scene and handles Skyrim's subtitles, character audio, lip sync, and actions. The local service starts with the game. It records the microphone, handles dialogue and memory, and calls the models and speech services you configured. The plugin reports playback progress so Animacy can keep the part of a line you heard before an interruption.

## Player guide

| What to find | Where to look |
| --- | --- |
| Releasing V, interrupting twice, and talking with a group | [Starting and interrupting a conversation](docs/features.en.md#starting-and-interrupting-a-conversation) |
| What NPCs know and how to edit their backgrounds and memories | [Scene and vision](docs/features.en.md#scene-and-vision) · [Characters and memory](docs/features.en.md#characters-and-memory) |
| Connecting a model, setting up your microphone, and assigning voices | [Models and recognition](docs/features.en.md#models-and-recognition) · [Character voices](docs/features.en.md#character-voices) |
| Turning actions on or off and seeing where a reply is waiting | [NPC actions](docs/features.en.md#npc-actions) · [Overview](docs/features.en.md#overview) |

<p align="center">
  <a href="docs/screenshots/voice-settings.en.png"><img src="docs/screenshots/voice-settings.en.png" alt="Animacy Speech output settings showing the default voice and an example voice mapping by NPC name"></a>
  <br><sub>Assign voices by a character's in-game name or Skyrim voice type.</sub>
</p>

## License

[GNU AGPL v3.0](LICENSE)
