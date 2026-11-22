#pragma once

#include "Http.h"

// One conversation with the Animacy server, driven from a detached worker thread. The worker never touches game
// objects directly: it asks the main thread through SKSE tasks, so a slow or missing server never stalls the game,
// and leaving a conversation never waits for a network call.
class Conversation
{
public:
	static Conversation& Get();

	[[nodiscard]] bool Active() const;

	// Main thread: the player pressed the talk key at an NPC.
	void Start(json request, std::vector<RE::FormID> participants);
	// Main thread: leave the conversation (talk key again, loading a save, quitting).
	void Stop();

private:
	struct Run
	{
		std::atomic<bool>       stop{ false };
		std::atomic<bool>       finished{ false };
		std::mutex              mutex;
		std::string             session;
		std::vector<RE::FormID> participants;
	};

	void Work(std::shared_ptr<Run> run, json request);
	void Heartbeat(std::shared_ptr<Run> run, std::string session);
	bool EnsureServer(const Run& run);
	void PlayLine(Run& run, const std::string& session, const json& line);
	void RefreshContext(const Run& run, const std::string& session);

	Http&                 http();
	std::unique_ptr<Http> http_;
	mutable std::mutex    mutex_;
	std::shared_ptr<Run>  current_;
};
