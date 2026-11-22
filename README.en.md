<p align="center"><img src="assets/logo.png" width="144" alt=""></p>
<h1 align="center">Animacy</h1>
<p align="center">Talk to the people you meet in Skyrim.</p>
<p align="center"><a href="README.md">简体中文</a> · <a href="#skyrim">Setup</a> · <a href="LICENSE">AGPL-3.0</a></p>

<img src="docs/screenshots/animacy-console.png" width="1280" alt="Animacy overview showing model, audio and delivery timings for a demo conversation">

Animacy runs on your PC and sends spoken dialogue back to the game. NPCs speak in their own voices and can use the current location, who is nearby, and what you talked about before.

Hold `V` to speak and release it to send. You can press it again while the first recording is being transcribed. If you change your mind midway through, the lines you already heard stay in the transcript. When you move to a new location, the conversation follows the current scene.

## Skyrim

Run these from the project folder with Python 3.10 or later.

```powershell
python -m pip install ".[audio]"
python -m animacy serve
```

Open the [local settings page](http://127.0.0.1:4999/ui/). Enter your OpenAI-compatible endpoint and model under **Language models**. Select Skyrim SE or Skyrim VR under **Game & vision**, then choose your microphone, voices and push-to-talk key under **Voice**.

The Mantella game mod provides the in-game spells, subtitles and playback. If you use Mod Organizer 2, [install the MO2 bridge](tools/mo2/README.md) and launch the game through your usual SKSE entry.

## Settings

The overview shows how long recognition, model output, speech synthesis and delivery took. Test the model connection or preview a voice from the settings page.

<img src="docs/screenshots/voice-settings.png" width="1280" alt="Animacy speech output and voice settings">

## License

Animacy is independently written and licensed under the [GNU Affero General Public License v3.0](LICENSE).
