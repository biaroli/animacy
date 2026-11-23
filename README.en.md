<p align="center">
  <img src="assets/logo.png" width="96" height="96" alt="">
</p>
<h1 align="center">Animacy</h1>
<p align="center">Talk to Skyrim NPCs in your own words.</p>
<p align="center">
  <a href="#install"><strong>Install</strong></a> ·
  <a href="#in-game">In game</a> ·
  <a href="#models-and-voices">Models and voices</a> ·
  <a href="#troubleshooting">Troubleshooting</a> ·
  <a href="README.md" lang="zh-Hans">简体中文</a>
</p>

Ask a follower what she saw on the road. When you reach town, invite someone else into the conversation. NPC replies appear in Skyrim's subtitles and you hear them from where the character is standing. The next time you meet, you can pick up where you left off.

<p align="center">
  <a href="docs/screenshots/animacy-console.en.png"><img src="docs/screenshots/animacy-console.en.png" alt="Animacy Overview showing model, speech synthesis, and delivery timings for four example replies"></a>
  <br><sub>An example session in Overview. Each bar is one reply.</sub>
</p>

## Install

Animacy has been tested on Skyrim Special Edition 1.5.97 on Windows through Mod Organizer 2. Install [SKSE](https://skse.silverlock.org/) and [Address Library](https://www.nexusmods.com/skyrimspecialedition/mods/32444) for your game version.

One ZIP contains the game plugin, the dialogue topics and spells, and the local service that runs with Skyrim. Follow the [client build and packaging guide](clients/skyrim/README.md#编译和打包) to create the archive.

1. In MO2, choose **Install a new mod from an archive** and select the Animacy ZIP. Enable Animacy in the left pane and tick `Animacy.esp` in the right pane.
2. Select **SKSE** in MO2's executable menu and run it. If MO2 prompts for Steam, you can choose **Skip Steam**. The Animacy service starts and stops with the game.
3. With Skyrim running, open [Animacy settings](http://127.0.0.1:4998/ui/?lang=en). Under **Language models**, enter your endpoint, model, and any required API key. Save, then select **Test every model**. To speak or hear NPC replies, set up **Voice** as well.

## In game

| To | Do this |
| --- | --- |
| Start a conversation | Choose “I'd like to talk with you.” in an NPC's dialogue menu, or cast the **Converse** power or **Converse Spell** at them. |
| Speak or interrupt | During a conversation, hold <kbd>V</kbd> while you speak and release it to send. You can do this while the NPC is talking. |
| Type | Look at an NPC and press <kbd>Enter</kbd> for a single input line. Press <kbd>Enter</kbd> to send it or <kbd>Esc</kbd> to close it. |
| Invite someone or leave | Choose “Join our conversation.” with another NPC. When you're ready to go, use “Let's talk later.” with someone in the conversation. |

If you hold <kbd>V</kbd> and change your mind, let go without speaking and the NPC will carry on. Lines you've already heard stay in the conversation history.

NPCs can start speaking as soon as the first sentence is ready. When Skyrim plays nearby scripted dialogue, Animacy pauses its own voice and subtitles until the game line finishes.

### Scene, memory, and actions

NPCs can respond to the current location, time, and people nearby. When you move to a new scene, the next turn uses the updated context. To let an NPC see the game, enable window capture in **Game & vision** and use a model that accepts images.

In **Dialogue & memory**, you can edit a character's memories and background or set the language NPCs speak. Ask a follower to “wait here” and they can stay put. You can switch actions like following and waiting on or off under **NPC actions**.

## Models and voices

You can mix local and hosted services. A dialogue model is enough to start typing to NPCs and reading replies in Skyrim. Speech input and voice output can be enabled independently. Add a backup model if you want Animacy to try another when the main model errors or takes too long to start.

| What to set up | Settings page | Supported interfaces |
| --- | --- | --- |
| Dialogue model | Language models | OpenAI Chat Completions-compatible endpoints |
| Speech input | Voice → Speech input | ElevenLabs Scribe, OpenAI-compatible transcription, custom HTTP |
| Speech output | Voice → Speech output | ElevenLabs, OpenAI-compatible speech, GPT-SoVITS, custom HTTP |

To give a particular NPC a voice, pair their in-game name with the voice in **Speech output → Voice mapping**. For ElevenLabs, use the account's `voice_id`.

```json
{
  "Iri": "YOUR_VOICE_ID"
}
```

Replace the example name and ID with yours, then save. Skyrim voice types such as `FemaleEvenToned` work as keys too. In **Voice**, select **Synthesise a preview** to check the service, then speak to the NPC in Skyrim to hear their assigned voice. If synthesis fails, Animacy retries and keeps the subtitle if the retries fail too.

<p align="center">
  <a href="docs/screenshots/voice-settings.en.png"><img src="docs/screenshots/voice-settings.en.png" alt="Animacy Speech output settings showing the default voice and an example voice mapping by NPC name"></a>
  <br><sub>An example of a character's voice mapping in Speech output.</sub>
</p>

## Troubleshooting

<details>
<summary>The settings page won't open</summary>

Check that Skyrim is running and was launched through SKSE in MO2. If you changed <code>Port</code> in <code>Animacy.ini</code>, use that port in the settings URL.

</details>

<details>
<summary>Typing works, but V does nothing</summary>

Select and save a speech recognition service under **Speech input**. Check **Microphone** and **Push-to-talk key**, then return to Skyrim and hold the key while speaking. To check the service, upload a WAV file under **Connection tests** and select **Transcribe the recording**.

</details>

<details>
<summary>Subtitles appear without sound, or an NPC has the wrong voice</summary>

Use **Synthesise a preview** to check the service. For a character-specific voice, verify the NPC's exact display name and voice ID in **Voice mapping**. Start a new conversation in Skyrim to hear the result.

</details>

## License

[GNU AGPL v3.0](LICENSE)
