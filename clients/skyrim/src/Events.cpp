#include "Events.h"

#include "Config.h"
#include "Conversation.h"
#include "Forms.h"
#include "Game.h"
#include "Overlay.h"

namespace
{
	std::atomic<RE::FormID> g_crosshair{ 0 };

	void OpenAt(RE::Actor* target, bool edit)
	{
		if (!game::CanTalkTo(target)) {
			return;
		}
		auto& conversation = Conversation::Get();
		if (conversation.Active()) {
			conversation.Join(target);
		} else {
			conversation.Start(target);
		}
		if (edit && conversation.Active()) {
			overlay::OpenInput();
		}
	}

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

	class InputSink final : public RE::BSTEventSink<RE::InputEvent*>
	{
	public:
		RE::BSEventNotifyControl ProcessEvent(RE::InputEvent* const* events,
			RE::BSTEventSource<RE::InputEvent*>*) override
		{
			const bool typing = overlay::Typing();
			const auto ui = RE::UI::GetSingleton();
			if (!events || !ui || (!typing && (ui->GameIsPaused() || ui->IsMenuOpen(RE::Console::MENU_NAME)
				|| ui->IsMenuOpen(RE::DialogueMenu::MENU_NAME)))) {
				return RE::BSEventNotifyControl::kContinue;
			}
			const auto& config = Config::Get();
			for (auto event = *events; event; event = event->next) {
				const auto button = event->AsButtonEvent();
				if (!button || !button->IsDown() || button->GetDevice() != RE::INPUT_DEVICE::kKeyboard) {
					continue;
				}
				const auto key = button->GetIDCode();
				if (typing) {
					overlay::HandleGameKey(key);
					continue;
				}
				auto& conversation = Conversation::Get();
				if (config.talkKey && key == config.talkKey) {
					if (conversation.Active()) {
						conversation.Stop();
					} else {
						OpenAt(RE::TESForm::LookupByID<RE::Actor>(g_crosshair), false);
					}
					return RE::BSEventNotifyControl::kStop;
				}
				if (config.chatKey && key == config.chatKey && overlay::Ready()) {
					if (conversation.Active()) {
						overlay::OpenInput();
					} else {
						OpenAt(RE::TESForm::LookupByID<RE::Actor>(g_crosshair), true);
					}
					if (conversation.Active()) {
						return RE::BSEventNotifyControl::kStop;
					}
				}
			}
			return typing ? RE::BSEventNotifyControl::kStop : RE::BSEventNotifyControl::kContinue;
		}
	};

	class DialogueSink final : public RE::BSTEventSink<RE::TESTopicInfoEvent>,
		public RE::BSTEventSink<RE::TESMagicEffectApplyEvent>
	{
	public:
		RE::BSEventNotifyControl ProcessEvent(const RE::TESTopicInfoEvent* event,
			RE::BSTEventSource<RE::TESTopicInfoEvent>*) override
		{
			if (!event || !event->speakerRef || !forms::Loaded() ||
				!event->type.any(RE::TESTopicInfoEvent::TopicInfoEventType::kTopicEnd)) {
				return RE::BSEventNotifyControl::kContinue;
			}
			const auto info = event->topicInfoFormID;
			const auto actor = event->speakerRef->GetFormID();
			if (info && (info == forms::Full(forms::kInfoStart) || info == forms::Full(forms::kInfoJoin))) {
				SKSE::log::info("Animacy dialogue choice {:08X} for {:08X}", info, actor);
				game::Later([actor] { OpenAt(RE::TESForm::LookupByID<RE::Actor>(actor), false); });
			} else if (info && info == forms::Full(forms::kInfoLeave)) {
				game::Later([actor] { Conversation::Get().Leave(actor); });
			}
			return RE::BSEventNotifyControl::kContinue;
		}

		RE::BSEventNotifyControl ProcessEvent(const RE::TESMagicEffectApplyEvent* event,
			RE::BSTEventSource<RE::TESMagicEffectApplyEvent>*) override
		{
			if (!event || !event->target || !event->caster || !event->caster->IsPlayerRef() ||
				!event->magicEffect || event->magicEffect != forms::Full(forms::kEffect)) {
				return RE::BSEventNotifyControl::kContinue;
			}
			const auto id = event->target->GetFormID();
			SKSE::log::info("Animacy Converse spell hit {:08X}", id);
			game::Later([id] {
				auto& conversation = Conversation::Get();
				if (conversation.Contains(id)) {
					conversation.Leave(id);
				} else {
					OpenAt(RE::TESForm::LookupByID<RE::Actor>(id), false);
				}
			});
			return RE::BSEventNotifyControl::kContinue;
		}
	};

	CrosshairSink g_crosshairSink;
	InputSink g_inputSink;
	DialogueSink g_dialogueSink;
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
		if (const auto scripts = RE::ScriptEventSourceHolder::GetSingleton()) {
			scripts->AddEventSink<RE::TESTopicInfoEvent>(&g_dialogueSink);
			scripts->AddEventSink<RE::TESMagicEffectApplyEvent>(&g_dialogueSink);
		}
		overlay::SetSubmit([](std::string text) { Conversation::Get().Submit(std::move(text)); });
		SKSE::log::info("Animacy input, dialogue and magic events registered");
	}
}
