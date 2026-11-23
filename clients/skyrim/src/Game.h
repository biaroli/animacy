#pragma once

// Everything here touches game objects and must run on the game's main thread.
namespace game
{
	json        ActorJson(RE::Actor* actor, bool isPlayer);
	json        ActorsJson(const std::vector<RE::FormID>& participants);
	json        ContextJson(float nearbyMeters, const std::vector<RE::FormID>& participants);
	std::string WorldId();
	void        Notify(const std::string& text);
	bool        CanTalkTo(RE::Actor* actor);
	std::string Name(RE::Actor* actor);

	RE::FormID ParseFormId(const std::string& hex);
	// Match an unambiguous name in the conversation first, then among nearby actors.
	RE::Actor* FindByName(const std::string& name, const std::vector<RE::FormID>& participants, float meters = 60.0f);

	// Run `work` on the main thread and wait for its result, at most `timeout`. Empty when it timed out or threw.
	template <class F>
	auto OnMainThread(F work, std::chrono::milliseconds timeout) -> std::optional<decltype(work())>
	{
		using Result = decltype(work());
		auto promise = std::make_shared<std::promise<Result>>();
		auto future = promise->get_future();
		SKSE::GetTaskInterface()->AddTask([promise, work]() {
			try {
				promise->set_value(work());
			} catch (...) {
				promise->set_exception(std::current_exception());
			}
		});
		if (future.wait_for(timeout) != std::future_status::ready) {
			return std::nullopt;
		}
		try {
			return future.get();
		} catch (...) {
			return std::nullopt;
		}
	}

	// Run `work` on the main thread later, without waiting.
	template <class F>
	void Later(F work)
	{
		SKSE::GetTaskInterface()->AddTask([work = std::move(work)]() mutable {
			try {
				work();
			} catch (const std::exception& error) {
				SKSE::log::error("main thread task: {}", error.what());
			}
		});
	}
}
