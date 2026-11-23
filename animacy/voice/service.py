"""Voice services shared by both game transports."""
from __future__ import annotations

from animacy.engine.characters import Character
from animacy.engine.tts import AudioClip
from animacy.games.profiles import GameProfile
from animacy.voice.capture import Listener
from animacy.voice.http import VoiceHTTP
from animacy.voice.lip import LipSync
from animacy.voice.playback import LocalPlayback
from animacy.voice.stt_providers import Recognition
from animacy.voice.tts_providers import PCMConsumer, Speech


class GameSpeech:
    def __init__(self, speech: Speech, lip: LipSync | None, profile: GameProfile):
        self.speech, self.lip, self.profile = speech, lip, profile
        self.sample_rate = profile.sample_rate

    async def synthesize(self, text: str, speaker: Character, language: str) -> AudioClip:
        return await self.synthesize_streaming(text, speaker, language, None)

    async def synthesize_streaming(self, text: str, speaker: Character, language: str,
                                   on_pcm: PCMConsumer | None) -> AudioClip:
        audio = await self.speech.synthesize(text, speaker, language, self.sample_rate, on_pcm)
        if self.lip is not None and not audio.silent:
            audio.lip = await self.lip.create(self.profile, audio.wav, text)
        return audio


class VoiceServices:
    def __init__(self, settings, keys):
        self.http = VoiceHTTP(settings)
        self.speech = Speech(settings, keys, self.http)
        self.recognition = Recognition(settings, keys, self.http)
        self.listener = Listener(settings, self.recognition)
        self.lip = LipSync(settings)
        self.playback = LocalPlayback(settings)

    def tts(self, profile: GameProfile, *, lip_files: bool = True) -> GameSpeech:
        return GameSpeech(self.speech, self.lip if lip_files else None, profile)

    async def close(self) -> None:
        await self.playback.close()
        await self.speech.sockets.close()
        await self.http.close()
