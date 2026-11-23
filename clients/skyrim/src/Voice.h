#pragma once

#include "LipSync.h"
#include "Wav.h"

// NPC voices through XAudio2 (part of Windows 10 and 11), placed between the ears by where the speaker stands
// relative to the camera, with the speaker's mouth moving to the sound. While a clip plays, a pump thread asks the
// game's main thread 60 times a second for the positions and writes the mouth shape.
namespace voice
{
	struct Clip;

	bool Ready();

	// Starts playing `pcm` as `speaker`'s voice. Empty when the clip could not start.
	std::shared_ptr<Clip> Play(audio::Pcm pcm, lips::Track track, RE::FormID speaker, bool paused = false);

	[[nodiscard]] bool   Playing(const std::shared_ptr<Clip>& clip);
	[[nodiscard]] double Position(const std::shared_ptr<Clip>& clip);  // seconds played
	void                 Pause(const std::shared_ptr<Clip>& clip, bool paused, bool ownsMouth);
	void                 Stop(const std::shared_ptr<Clip>& clip);
	void                 StopAll();

	// Who else is in the conversation: they turn their heads to the speaker.
	void SetListeners(std::vector<RE::FormID> listeners);
}
