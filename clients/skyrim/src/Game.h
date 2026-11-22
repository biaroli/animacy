#pragma once

// Everything here touches game objects and must run on the game's main thread.
namespace game
{
	json        ActorJson(RE::Actor* actor, bool isPlayer);
	json        ContextJson(float nearbyMeters, const std::vector<RE::FormID>& participants);
	std::string WorldId();
	void        Notify(const std::string& text);
	bool        CanTalkTo(RE::Actor* actor);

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
}
