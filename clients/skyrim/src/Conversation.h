#pragma once

#include "Http.h"
#include "Subtitles.h"

namespace voice
{
	struct Clip;
}

// Game objects are only read on the game thread. The polling and input paths run
// separately so a long poll or a spoken line cannot delay a player's input.
class Conversation
{
public:
	static Conversation& Get();

	[[nodiscard]] bool Active() const;
	[[nodiscard]] bool Contains(RE::FormID actor) const;

	void Start(RE::Actor* actor);
	void Join(RE::Actor* actor);
	void Leave(RE::FormID actor);
	void Stop();
	void Submit(std::string text);
	void WarmServer();

private:
	struct Playback
	{
		std::string id;
		subtitles::Token subtitle = 0;
		std::shared_ptr<voice::Clip> clip;
		bool interrupted = false;
		bool completed = false;
		bool subtitleBlocked = true;
		std::atomic<bool> subtitleQueued{ false };
		double elapsed = 0.0;
	};

	struct Input
	{
		std::string id;
		std::string text;
	};

	struct Run
	{
		std::atomic<bool> stop{ false };
		std::mutex mutex;
		std::vector<RE::FormID> participants;
		std::deque<Input> inputs;
		std::shared_ptr<Playback> playback;
		std::uint64_t nextInput = 0;
		bool inputInFlight = false;
		bool paused = false;
		bool voiceHandoff = false;
		std::string playedLine;
		std::string appliedLine;
	};

	[[nodiscard]] std::shared_ptr<Run> Current() const;
	void Finish(const std::shared_ptr<Run>& run);
	void UpdateListeners(const std::shared_ptr<Run>& run);
	void Work(const std::shared_ptr<Run>& run, const json& request);
	void Control(const std::shared_ptr<Run>& run, const std::string& route, std::stop_token stop);
	bool EnsureServer(const Run& run);
	bool CaptureContext(const std::shared_ptr<Run>& run, const std::string& route, json& previous,
		bool& gamePaused);
	bool SendInput(const std::shared_ptr<Run>& run, const std::string& route, json packet);
	void PlayLine(const std::shared_ptr<Run>& run, const std::string& route, const json& line);
	void ApplyActions(const std::shared_ptr<Run>& run, json actions);
	void SetPaused(Run& run, bool paused);

	Http& http();
	std::unique_ptr<Http> http_;
	mutable std::mutex mutex_;
	std::mutex startup_;
	std::shared_ptr<Run> current_;
};
