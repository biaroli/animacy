#include "Events.h"

#include "Config.h"
#include "Conversation.h"
#include "Game.h"

namespace
{
	std::atomic<RE::FormID> g_crosshair{ 0 };

	class CrosshairSink final : public RE::BSTEventSink<SKSE::CrosshairRefEvent>
	{
	public:
		RE::BSEventNotifyControl ProcessEvent(const SKSE::CrosshairRefEvent* event,
			RE::BSTEventSource<SKSE::CrosshairRefEvent>*) override
		{
			g_crosshair = event && event->crosshairRef ? event->crosshairRef->GetFormID() : 0;
			return RE::BSEventNotifyControl::kContinue;
		}
	};

	void TalkKeyPressed()
	{
		const auto& config = Config::Get();
		auto&       conversation = Conversation::Get();
		if (conversation.Active()) {
			conversation.Stop();
			game::Notify(config.Text("你离开了对话", "You left the conversation"));
			return;
		}
		const auto player = RE::PlayerCharacter::GetSingleton();
		const auto target = RE::TESForm::LookupByID<RE::Actor>(g_crosshair.load());
		if (!player || !game::CanTalkTo(target)) {
			game::Notify(config.Text("先把准星对准一个人，再按对话键", "Point the crosshair at someone, then press the talk key"));
			return;
		}
		std::vector<RE::FormID> participants{ player->GetFormID(), target->GetFormID() };
		json request{
			{ "game", REL::Module::IsVR() ? "skyrimvr" : "skyrim" },
			{ "world_id", game::WorldId() },
			{ "actors", json::array({ game::ActorJson(player, true), game::ActorJson(target, false) }) },
			{ "context", game::ContextJson(config.nearbyMeters, participants) },
			{ "options", { { "playback_ack", true }, { "listen", config.serverListens ? "ptt" : "" } } },
		};
		const std::string name = target->GetDisplayFullName() ? target->GetDisplayFullName() : "";
		conversation.Start(std::move(request), std::move(participants));
		game::Notify(std::format("{}{}{}", config.Text("和", "Talking with "), name,
			config.Text("说话中。再按一次对话键离开", ". Press the talk key again to leave")));
	}

	class InputSink final : public RE::BSTEventSink<RE::InputEvent*>
	{
	public:
		RE::BSEventNotifyControl ProcessEvent(RE::InputEvent* const* events, RE::BSTEventSource<RE::InputEvent*>*) override
		{
			if (!events) {
				return RE::BSEventNotifyControl::kContinue;
			}
			for (auto event = *events; event; event = event->next) {
				if (event->GetEventType() != RE::INPUT_EVENT_TYPE::kButton) {
					continue;
				}
				const auto button = event->AsButtonEvent();
				if (!button || !button->IsDown() || button->GetDevice() != RE::INPUT_DEVICE::kKeyboard ||
					button->GetIDCode() != Config::Get().talkKey) {
					continue;
				}
				const auto ui = RE::UI::GetSingleton();
				if (!ui || ui->GameIsPaused() || ui->IsMenuOpen(RE::Console::MENU_NAME)) {
					continue;
				}
				try {
					TalkKeyPressed();
				} catch (const std::exception& error) {
					SKSE::log::error("talk key: {}", error.what());
				}
			}
			return RE::BSEventNotifyControl::kContinue;
		}
	};

	CrosshairSink g_crosshairSink;
	InputSink     g_inputSink;
}

namespace events
{
	void Register()
	{
		if (const auto source = SKSE::GetCrosshairRefEventSource()) {
			source->AddEventSink(&g_crosshairSink);
		}
		if (const auto input = RE::BSInputDeviceManager::GetSingleton()) {
			input->AddEventSink(&g_inputSink);
		}
		SKSE::log::info("listening for the talk key");
	}
}
