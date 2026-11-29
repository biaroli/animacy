#include "Actions.h"

#include "Config.h"
#include "Forms.h"
#include "Game.h"

namespace
{
	std::vector<std::string> Strings(const json& value)
	{
		std::vector<std::string> out;
		if (value.is_string()) {
			out.push_back(value.get<std::string>());
		} else if (value.is_array()) {
			for (const auto& item : value) {
				if (item.is_string()) {
					out.push_back(item.get<std::string>());
				}
			}
		}
		return out;
	}

	std::string Joined(const std::vector<RE::Actor*>& actors)
	{
		std::string out;
		for (const auto actor : actors) {
			out += (out.empty() ? "" : Config::Get().Text("、", ", ")) + game::Name(actor);
		}
		return out;
	}

	// Calls a function of the script on the vanilla follower quest. Follower frameworks replace that script, so the
	// same call reaches whichever one is installed.
	template <class... Args>
	bool CallFollowerQuest(const char* function, Args... args)
	{
		const auto quest = RE::TESForm::LookupByID<RE::TESQuest>(forms::kDialogueFollowerQuest);
		const auto vm = RE::BSScript::Internal::VirtualMachine::GetSingleton();
		if (!quest || !vm) {
			return false;
		}
		const auto policy = vm->GetObjectHandlePolicy();
		const auto handle = policy ? policy->GetHandleForObject(static_cast<RE::VMTypeID>(RE::TESQuest::FORMTYPE), quest) : 0;
		RE::BSTSmartPointer<RE::BSScript::Object> object;
		if (!handle || !vm->FindBoundObject(handle, "DialogueFollowerScript", object) || !object) {
			return false;
		}
		RE::BSTSmartPointer<RE::BSScript::IStackCallbackFunctor> callback;
		return vm->DispatchMethodCall(object, function, RE::MakeFunctionArguments(std::move(args)...), callback);
	}

	bool InVanillaFollowerSlot(RE::Actor* actor)
	{
		const auto quest = RE::TESForm::LookupByID<RE::TESQuest>(forms::kDialogueFollowerQuest);
		if (!quest) {
			return false;
		}
		for (const auto alias : quest->aliases) {
			const bool isRef = alias && std::string_view(alias->GetTypeString().c_str()) == "Ref";
			const auto ref = isRef ? static_cast<RE::BGSRefAlias*>(alias) : nullptr;
			if (ref && ref->GetActorReference() == actor) {
				return true;
			}
		}
		return false;
	}

	void SetWaiting(RE::Actor* actor, bool waiting)
	{
		actor->AsActorValueOwner()->SetActorValue(RE::ActorValue::kWaitingForPlayer, waiting ? 1.0f : 0.0f);
		actor->EvaluatePackage(true, false);
	}

	RE::SpellItem* FindSpell(RE::Actor* actor, const std::string& name)
	{
		std::vector<RE::SpellItem*> known;
		if (const auto base = actor->GetActorBase(); base && base->GetSpellList()) {
			const auto list = base->GetSpellList();
			for (std::uint32_t i = 0; i < list->numSpells; ++i) {
				known.push_back(list->spells[i]);
			}
		}
		for (const auto spell : actor->GetActorRuntimeData().addedSpells) {
			known.push_back(spell);
		}
		RE::SpellItem* partial = nullptr;
		for (const auto spell : known) {
			const char* own = spell ? spell->GetName() : nullptr;
			if (!own || !*own) {
				continue;
			}
			if (name == own) {
				return spell;
			}
			if (!partial && (std::string(own).find(name) != std::string::npos || name.find(own) != std::string::npos)) {
				partial = spell;
			}
		}
		return partial;
	}
}

namespace
{
	std::string Follow(const std::vector<RE::Actor*>& who)
	{
		std::vector<RE::Actor*> accepted;
		for (const auto actor : who) {
			if (actor->IsPlayerTeammate()) {
				SetWaiting(actor, false);  // a follower who was told to wait picks up again
			} else if (!CallFollowerQuest("SetFollower", static_cast<RE::TESObjectREFR*>(actor))) {
				SKSE::log::warn("could not make {} a follower", game::Name(actor));
				continue;
			}
			accepted.push_back(actor);
		}
		return accepted.empty() ? Config::Get().Text("随从系统没有接受跟随指令。", "The follower system could not accept the request.") :
			Joined(accepted) + Config::Get().Text(" 已收到跟随指令", " received the follow command");
	}

	std::string Wait(const std::vector<RE::Actor*>& who)
	{
		std::vector<RE::Actor*> followers;
		for (const auto actor : who) {
			if (actor->IsPlayerTeammate()) {
				SetWaiting(actor, true);
				followers.push_back(actor);
			}
		}
		return followers.empty() ? Config::Get().Text("只有当前随从可以使用原地等待。", "Only current followers can wait here.") :
			Joined(followers) + Config::Get().Text(" 在原地等你", " waits here");
	}

	std::string Unfollow(const std::vector<RE::Actor*>& who)
	{
		std::vector<RE::Actor*> accepted;
		for (const auto actor : who) {
			if (!actor->IsPlayerTeammate()) {
				continue;
			}
			// A framework's per-follower dismissal first, then the vanilla one for the single vanilla follower.
			const bool done = CallFollowerQuest("SFF_DismissActor", actor, 0, 0) ||
			                  (InVanillaFollowerSlot(actor) && CallFollowerQuest("DismissFollower", 0, 0));
			if (!done) {
				SKSE::log::warn("{} has no follower system Animacy can dismiss them from", game::Name(actor));
			} else {
				accepted.push_back(actor);
			}
		}
		return accepted.empty() ? Config::Get().Text("请通过该随从的对话菜单解散。", "Use this follower's dialogue menu to dismiss them.") :
			Joined(accepted) + Config::Get().Text(" 已收到解散指令", " received the dismissal command");
	}

	std::string Teleport(const std::vector<RE::Actor*>& who)
	{
		const auto player = RE::PlayerCharacter::GetSingleton();
		for (const auto actor : who) {
			if (player && actor != player) {
				actor->MoveTo(player);
			}
		}
		return Joined(who) + Config::Get().Text(" 来到你身边", " arrives at your side");
	}

	std::string Attack(const std::vector<RE::Actor*>& who, RE::Actor* target)
	{
		if (!target) {
			return Config::Get().Text("没找到明确的攻击目标。", "No matching target for the attack.");
		}
		for (const auto actor : who) {
			if (actor != target) {
				actor->StartCombat(target);
			}
		}
		return Joined(who) + Config::Get().Text(" 向 ", " attacks ") + game::Name(target) + Config::Get().Text(" 动手了", "");
	}

	std::string StandDown(const std::vector<RE::Actor*>& who)
	{
		const auto lists = RE::ProcessLists::GetSingleton();
		for (const auto actor : who) {
			actor->StopCombat();
			if (lists) {
				lists->StopCombatAndAlarmOnActor(actor, false);
			}
		}
		return Joined(who) + Config::Get().Text(" 收手了", " stands down");
	}

	std::string OpenInventory(RE::Actor* actor)
	{
		const auto factory = RE::IFormFactory::GetConcreteFormFactoryByType<RE::Script>();
		const auto script = factory ? factory->Create() : nullptr;
		if (!script) {
			return {};
		}
		script->SetCommand("OpenActorContainer 1");
		script->CompileAndRun(actor);
		delete script;
		return {};
	}

	std::string Cast(RE::Actor* actor, const std::string& spellName, RE::Actor* target)
	{
		const auto spell = FindSpell(actor, spellName);
		const auto caster = actor->GetMagicCaster(RE::MagicSystem::CastingSource::kInstant);
		if (!spell || !caster) {
			SKSE::log::info("{} does not know a spell called {}", game::Name(actor), spellName);
			return {};
		}
		caster->CastSpellImmediate(spell, false, target ? target : actor, 1.0f, false, 0.0f, actor);
		return game::Name(actor) + Config::Get().Text(" 施放了 ", " casts ") + spell->GetName();
	}

	std::string Gesture(const std::vector<RE::Actor*>& who, const json& arguments)
	{
		const auto id = arguments.value("emote_name_id", 0);
		const auto idle = id > 0 ? RE::TESForm::LookupByID<RE::TESIdleForm>(static_cast<RE::FormID>(id)) : nullptr;
		if (!idle || idle->animEventName.empty()) {
			return {};
		}
		for (const auto actor : who) {
			actor->NotifyAnimationGraph(idle->animEventName);
		}
		return {};
	}
}

namespace actions
{
	const std::vector<std::string>& Supported()
	{
		static const std::vector<std::string> names{ "follow_player", "wait_here", "stop_following", "teleport_to",
			"walk_to", "attack", "stand_down", "open_inventory", "cast_spell", "invite_to_talk", "gesture" };
		return names;
	}

	std::string Run(const json& action, const Context& context)
	{
		const auto name = action.value("name", "");
		const auto arguments = action.contains("arguments") && action["arguments"].is_object() ? action["arguments"] : json::object();
		std::vector<RE::Actor*> who;
		for (const auto& person : Strings(arguments.value("source", json())) ) {
			if (const auto actor = game::FindByName(person, context.participants); actor && !actor->IsPlayerRef() &&
				std::ranges::find(who, actor) == who.end()) {
				who.push_back(actor);
			}
		}
		const auto target = game::FindByName(arguments.value("target", ""), context.participants);
		const auto player = RE::PlayerCharacter::GetSingleton();
		SKSE::log::info("action {} for {} people", name, who.size());
		if (who.empty() && name != "invite_to_talk") {
			return {};
		}
		if (name == "follow_player") {
			return Follow(who);
		}
		if (name == "wait_here") {
			return Wait(who);
		}
		if (name == "stop_following") {
			return Unfollow(who);
		}
		if (name == "teleport_to") {
			return Teleport(who);
		}
		if (name == "walk_to") {
			// Walking up to you is what followers do once they stop waiting; others keep their own plans.
			std::vector<RE::Actor*> followers;
			for (const auto actor : who) {
				if (actor->IsPlayerTeammate()) {
					followers.push_back(actor);
				}
			}
			return (!target || target == player) && !followers.empty() ? Follow(followers) : std::string();
		}
		if (name == "attack") {
			return Attack(who, target);
		}
		if (name == "stand_down") {
			return StandDown(who);
		}
		if (name == "open_inventory") {
			return OpenInventory(who.front());
		}
		if (name == "cast_spell") {
			return Cast(who.front(), arguments.value("spellName", ""), target);
		}
		if (name == "gesture") {
			return Gesture(who, arguments);
		}
		if (name == "invite_to_talk" && context.invite) {
			for (const auto actor : who) {
				context.invite(actor);
			}
			return {};
		}
		SKSE::log::info("action {} is not one this client carries out", name);
		return {};
	}
}
