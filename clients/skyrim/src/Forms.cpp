#include "Forms.h"

#include "Config.h"

namespace
{
	std::atomic<bool> g_loaded{ false };

	void Rename(RE::TESForm* form, const char* text)
	{
		if (const auto named = form ? form->As<RE::TESFullName>() : nullptr) {
			named->fullName = text;
		}
	}
}

namespace forms
{
	RE::FormID Full(RE::FormID localId)
	{
		const auto data = RE::TESDataHandler::GetSingleton();
		const auto form = data ? data->LookupForm(localId, kPlugin) : nullptr;
		return form ? form->GetFormID() : 0;
	}

	bool Loaded()
	{
		return g_loaded;
	}

	void Prepare()
	{
		const auto data = RE::TESDataHandler::GetSingleton();
		const auto file = data ? data->LookupModByName(kPlugin) : nullptr;
		g_loaded = false;
		if (!file || file->GetCompileIndex() == 0xFF) {
			SKSE::log::warn("{} is not active: enable the plugin to use the dialogue choices and Converse spells", kPlugin);
			return;
		}
		const auto effect = Full(kEffect);
		const auto start = Full(kInfoStart);
		if (!effect || !start) {
			SKSE::log::warn("{} is active (index {:02X}, light {:03X}) but its effect or dialogue records are missing",
				kPlugin, file->GetCompileIndex(), file->GetSmallFileCompileIndex());
			return;
		}
		const auto& c = Config::Get();
		// Animacy.esp ships in one language; follow the language this game is set to.
		Rename(Get<RE::TESTopic>(kTopicStart), c.Text("我想和你聊聊。", "I'd like to talk with you."));
		Rename(Get<RE::TESTopic>(kTopicJoin), c.Text("一起聊聊吧。", "Join our conversation."));
		Rename(Get<RE::TESTopic>(kTopicLeave), c.Text("先聊到这儿。", "Let's talk later."));
		Rename(Get<RE::SpellItem>(kPower), c.Text("交谈", "Converse"));
		Rename(Get<RE::SpellItem>(kSpell), c.Text("交谈术", "Converse Spell"));
		Rename(Get<RE::EffectSetting>(kEffect), c.Text("交谈", "Converse"));
		g_loaded = true;
		SKSE::log::info("{} loaded: effect {:08X}, start choice {:08X}", kPlugin, effect, start);
	}

	void SetActive(bool active)
	{
		if (const auto global = Get<RE::TESGlobal>(kActiveGlobal)) {
			global->value = active ? 1.0f : 0.0f;
		}
	}

	void MarkParticipant(RE::Actor* actor, bool inConversation)
	{
		const auto faction = Get<RE::TESFaction>(kParticipantFaction);
		if (!actor || !faction) {
			return;
		}
		if (inConversation) {
			actor->AddToFaction(faction, 0);
		} else if (actor->IsInFaction(faction)) {
			actor->RemoveFromFaction(faction);
		}
	}

	void ClearMarks()
	{
		SetActive(false);
		const auto faction = Get<RE::TESFaction>(kParticipantFaction);
		const auto lists = RE::ProcessLists::GetSingleton();
		if (!faction || !lists) {
			return;
		}
		for (auto& handle : lists->highActorHandles) {
			if (const auto actor = handle.get(); actor && actor->IsInFaction(faction)) {
				actor->RemoveFromFaction(faction);
			}
		}
	}

	void GiveMagic()
	{
		const auto player = RE::PlayerCharacter::GetSingleton();
		const auto& c = Config::Get();
		for (const auto& [wanted, id] : { std::pair{ c.givePower, kPower }, std::pair{ c.giveSpell, kSpell } }) {
			const auto spell = Get<RE::SpellItem>(id);
			if (player && spell && wanted && !player->HasSpell(spell)) {
				player->AddSpell(spell);
				SKSE::log::info("gave the player {}", spell->GetName());
			}
		}
	}
}
