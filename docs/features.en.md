# Animacy player guide

[Home](../README.en.md) · [Install](../README.en.md#install) · [简体中文](features.md)

[Conversation](#starting-and-interrupting-a-conversation) · [Scene and vision](#scene-and-vision) · [Memory](#characters-and-memory) · [Models and recognition](#models-and-recognition) · [Voices](#character-voices) · [Actions](#npc-actions) · [Timings](#overview) · [Troubleshooting](#troubleshooting)

## Starting and interrupting a conversation

Choose “I'd like to talk with you.” with an NPC, or cast **Converse** or **Converse Spell** at them. During the conversation, hold <kbd>V</kbd> to speak and release it to send. For text, <kbd>Enter</kbd> opens a single input line. Press it again to send, or use <kbd>Esc</kbd> to close the input. Replies use Skyrim's subtitles.

| In game | What happens |
| --- | --- |
| You hold <kbd>V</kbd> while an NPC is speaking | Playback pauses. If Animacy recognises a new line, the NPC replies to you. |
| You change your mind and release the key without speaking | The NPC carries on. Lines already spoken stay in the conversation record. |
| You release <kbd>V</kbd> and press it again almost immediately | Recordings are processed in the order you pressed the key. |
| A nearby NPC starts a scripted line | Skyrim plays its line first. Animacy then resumes its own subtitles and voice. |

Choose “Join our conversation.” to invite another NPC. With at least two NPCs present and voice input on, they can keep talking after a pause. Set how long they wait and how many rounds they get under **Dialogue & memory**. Use “Let's talk later.” to say goodbye, or cast **Converse** at a participant again to let them leave.

## Scene and vision

The game plugin updates the location, game time, and people nearby, as well as the weather outdoors. When you change rooms or locations, pending events from the old scene are cleared. A reply that has yet to reach the game can be regenerated for the new scene. If you step out of an inn and ask about the weather, the NPC gets the outdoor context.

To let an NPC look at the game window, set **Let NPCs see the game** under **Game & vision** to `on_request` and say something like “take a look over there.” Choose `every_turn` to include a picture with each turn. Use a dialogue model that accepts images. The default is `off`.

Skyrim reports items in the player’s and NPCs’ hands. Fallout 4 reports equipped weapons. An NPC can answer “What am I holding?” from that data. To ask about a painting across the room, enable screenshots and use “take a look.” The image goes to your configured dialogue model. Check the service log in **Overview** to see whether the game window was captured.

## Characters and memory

Under **Dialogue & memory → Character overrides**, you can give an NPC a biography, voice, or voice language. You can specify a Ref ID if multiple characters go by the same name. Use **Nicknames** for what you call an NPC in conversation and **Misheard names** if the recogniser consistently gets a name wrong.

When a conversation ends, Animacy saves the talk and writes a memory summary for each participating NPC in the background. Later conversations can use those summaries and recent exchanges. During a long conversation, Animacy summarises older lines in the background and keeps the latest messages word for word.

To change an entry, open **Character memories**, select **Load memories**, pick the player and NPC, then edit the entry and select **Save this entry**. The Skyrim client uses your player character's name to identify the adventure. Saves for that character share the same memories.

<p align="center">
  <a href="screenshots/character-memory.en.png"><img src="screenshots/character-memory.en.png" alt="The Animacy Character memories panel showing an editable conversation summary"></a>
  <br><sub>An example entry in Character memories.</sub>
</p>

## Models and recognition

| Job | Settings page | Supported interfaces |
| --- | --- | --- |
| Writing NPC replies | Language models | OpenAI Chat Completions-compatible endpoints |
| Recognising your voice | Voice → Speech input | ElevenLabs Scribe, OpenAI-compatible transcription, custom HTTP |
| Speaking NPC replies | Voice → Speech output | ElevenLabs, OpenAI-compatible speech, GPT-SoVITS, custom HTTP |

You can use a different service for each job and mix local and hosted endpoints. To chat by keyboard, set up a dialogue model. Under **Language models**, enter the API base URL (usually ending in `/v1`), model name, and any required key. Save and select **Test every model**.

If the main model fails, Animacy can try a backup you configured. If the main model is slow to start, Animacy can also ask a backup and use the one that starts answering first. The wait is adjustable under **Language models**.

For microphone input, choose a recognition service and check **Microphone** and **Push-to-talk key** under **Speech input**. An empty microphone field uses the Windows default recording device. With supported ElevenLabs services, recognition can start while you hold the key. If the live connection fails, Animacy can send the recording after release.

## Character voices

To give an NPC a specific voice, put their display name in **Voice mapping** under **Speech output**. With ElevenLabs, use the voice's `voice_id` as the value.

```json
{
  "Iri": "YOUR_IRI_VOICE_ID",
  "FemaleEvenToned": "YOUR_FEMALE_EVEN_TONED_VOICE_ID"
}
```

A character's name takes priority. A Skyrim voice type such as `FemaleEvenToned` can cover a group of characters. Voice pools and the default voice cover other NPCs. Save, then use **Synthesise a preview** to check the service. Talk to the named NPC in Skyrim to hear their assigned voice.

The game plays speech with lip sync and positional audio. You can adjust volume and positional audio in the [game client settings](../clients/skyrim/README.md#配置). Animacy retries speech synthesis on errors and timeouts. If those attempts fail, Skyrim still shows the subtitle.

## NPC actions

Ask a current follower to “wait here” and the game sets their waiting state. Ask them to “follow me” when you want them to catch up.

In a group you can address two characters in one turn, for example “Piper, wait here. Nick, follow me.” If you correct a movement order for the same person in a later sentence, the last one wins. Asking “What if I said follow me?” lets you discuss an order without sending it to the game.

Under **NPC actions → Per-action controls**, you can switch actions on or off and choose which ones NPCs may start unasked. The game plugin checks whether the action fits the target and their current state. For example, waiting applies to current followers.

| In game | Skyrim | Fallout 4 |
| --- | --- | --- |
| With a companion | Follow, wait, dismiss, walk to the player or teleport to the player | Wait, resume following or dismiss a recruited companion. A participant can walk to a named target |
| Items and combat | Open inventory, attack, stand down or cast a known spell | Open a teammate’s inventory, attack or stand down |
| With a group | Invite nearby actors or play a gesture | Press F8 in dialogue or ask a nearby actor to join by name |

## Overview

**Overview** shows the active conversation and the last few turns. Hover over a segment to see how long the model took to start and write the first line, how long speech synthesis took, or how long the handoff to Skyrim took.

Run `python -m tools.measure_realtime` from a checkout with the test dependencies to measure first WAV delivery and direct commands on both games' protocols. [Timings and test conditions](stability-report.en.md)

To investigate a missing reply, open the service log in **Overview**. For an action that did not reach the game, open the game plugin log next to it. Each link shows up to 200 recent lines.

Animacy can voice one sentence while the model is still writing the next, then hand over lines in order. The bar ends when the first line reaches the game. If Skyrim is playing a scripted line, the plugin waits for it to finish before playing its own.

## Troubleshooting

<details>
<summary>The settings page won't open, or choosing a topic doesn't start a conversation</summary>

Keep Skyrim running and check that you launched it through SKSE in MO2 with <code>Animacy.esp</code> enabled in the right pane. The default settings URL is <code>http://127.0.0.1:4998/ui/</code>. If you changed <code>Port</code> in the game client config, use the matching port. With the page open, check the AI switch in the top right, then try the dialogue topic again and look for a session in **Overview**.

</details>

<details>
<summary>A conversation has started, but the NPC takes a long time to reply</summary>

Look at the active stage in **Overview**. If it's waiting on the model, use **Test every model** under **Language models** and check the endpoint, model ID, and key. If it's waiting on speech, use **Synthesise a preview** under **Voice**. If nearby scripted dialogue is playing, let it finish.

</details>

<details>
<summary>Typing works, but V does nothing</summary>

Check that you selected and saved the recognition service, microphone, and key. Return to the Skyrim window and hold the key while speaking. To check recognition on its own, upload a short PCM WAV under **Connection tests** and select **Transcribe the recording**.

</details>

<details>
<summary>I see subtitles without sound, or an NPC has the wrong voice</summary>

Check the selected **Speech service** and use **Synthesise a preview**. If one NPC sounds wrong, verify their in-game name and voice ID in **Voice mapping**. Start a new conversation to hear the result.

</details>
