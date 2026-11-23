#include "Game.h"
#include "Config.h"

namespace
{
	constexpr float kUnitsPerMeter = 70.0f;

	std::string Text(const char* value)
	{
		if (!value || !*value) {
			return {};
		}
		if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, value, -1, nullptr, 0)) {
			return value;
		}
		// Some translated plugins still store names in the Windows code page.
		const UINT codePage = Config::Get().Chinese() ? 936 : CP_ACP;
		const int chars = MultiByteToWideChar(codePage, 0, value, -1, nullptr, 0);
		if (!chars) {
			return {};
		}
		std::wstring wide(static_cast<std::size_t>(chars), L'\0');
		MultiByteToWideChar(codePage, 0, value, -1, wide.data(), chars);
		const int bytes = WideCharToMultiByte(CP_UTF8, 0, wide.data(), chars - 1, nullptr, 0, nullptr, nullptr);
		std::string output(static_cast<std::size_t>(bytes), '\0');
		if (bytes) {
			WideCharToMultiByte(CP_UTF8, 0, wide.data(), chars - 1, output.data(), bytes, nullptr, nullptr);
		}
		return output;
	}

	std::string Hex(RE::FormID id)
	{
		return std::format("{:08X}", id);
	}

	// Weather classification as the game stores it: 0 pleasant, 1 cloudy, 2 rainy, 3 snow; -1 unknown.
	int WeatherClass(const RE::TESWeather* weather)
	{
		if (!weather) {
			return -1;
		}
		const auto bits = static_cast<std::uint32_t>(weather->data.flags.underlying());
		if (bits & 0x8) {
			return 3;
		}
		if (bits & 0x4) {
			return 2;
		}
		if (bits & 0x2) {
			return 1;
		}
		return (bits & 0x1) ? 0 : -1;
	}
}

namespace game
{
	bool CanTalkTo(RE::Actor* actor)
	{
		if (!actor || actor->IsPlayerRef() || actor->IsDead() || !actor->Is3DLoaded() || !actor->GetActorBase()) {
			return false;
		}
		const char* name = actor->GetDisplayFullName();
		return name && *name;
	}

	json ActorJson(RE::Actor* actor, bool isPlayer)
	{
		json row = json::object();
		if (!actor) {
			return row;
		}
		row["name"] = Text(actor->GetDisplayFullName());
		row["ref_id"] = Hex(actor->GetFormID());
		row["is_player"] = isPlayer;
		row["in_combat"] = actor->IsInCombat();
		if (const auto base = actor->GetActorBase()) {
			row["base_id"] = Hex(base->GetFormID());
			row["gender"] = base->GetSex() == RE::SEX::kFemale ? 1 : 0;
			if (const auto voice = base->voiceType) {
				const auto editorId = Text(voice->GetFormEditorID());
				row["voice_type"] = editorId.empty() ? Hex(voice->GetFormID()) : editorId;
			}
		}
		if (const auto race = actor->GetRace()) {
			const auto editorId = Text(race->GetFormEditorID());
			row["race"] = editorId.empty() ? Text(race->GetName()) : editorId;
		}
		if (!isPlayer) {
			if (const auto player = RE::PlayerCharacter::GetSingleton()) {
				row["distance"] = player->GetPosition().GetDistance(actor->GetPosition()) / kUnitsPerMeter;
				row["is_enemy"] = actor->IsHostileToActor(player);
			}
		}
		json gear = json::object();
		for (const auto& [left, slot] : { std::pair{ false, "right_hand" }, std::pair{ true, "left_hand" } }) {
			if (const auto item = actor->GetEquippedObject(left)) {
				if (auto name = Text(item->GetName()); !name.empty()) {
					gear[slot] = std::move(name);
				}
			}
		}
		if (!gear.empty()) {
			row["equipment"] = std::move(gear);
		}
		return row;
	}

	json ActorsJson(const std::vector<RE::FormID>& participants)
	{
		auto actors = json::array();
		for (const auto id : participants) {
			const auto actor = RE::TESForm::LookupByID<RE::Actor>(id);
			if (actor && !actor->IsDead() && !Name(actor).empty()) {
				actors.push_back(ActorJson(actor, actor->IsPlayerRef()));
			}
		}
		return actors;
	}

	json ContextJson(float nearbyMeters, const std::vector<RE::FormID>& participants)
	{
		json context = json::object();
		const auto player = RE::PlayerCharacter::GetSingleton();
		if (!player) {
			return context;
		}
		std::string place;
		const auto location = player->GetCurrentLocation();
		if (location) {
			place = Text(location->GetName());
		}
		const auto cell = player->GetParentCell();
		if (cell && (cell->IsInteriorCell() || place.empty())) {
			const auto room = Text(cell->GetName());
			if (!room.empty()) {
				place = room;
			}
		}
		const auto world = player->GetWorldspace();
		const RE::FormID scene = cell && cell->IsInteriorCell() ? cell->GetFormID() :
			location ? location->GetFormID() : world ? world->GetFormID() : 0;
		if (scene) {
			context["scene_id"] = Hex(scene);
		}
		if (!place.empty()) {
			context["location"] = place;
		}
		if (const auto calendar = RE::Calendar::GetSingleton()) {
			context["hour"] = static_cast<int>(calendar->GetHour());
			context["game_days"] = calendar->GetDaysPassed();
		}
		if (cell && cell->IsInteriorCell()) {
			context["weather"] = "";
		} else if (cell) {
			if (const auto sky = RE::Sky::GetSingleton()) {
				const int weather = WeatherClass(sky->currentWeather);
				if (weather >= 0) {
					context["weather_classification"] = weather;
				}
			}
		}
		json nearby = json::array();
		if (const auto lists = RE::ProcessLists::GetSingleton()) {
			for (auto& handle : lists->highActorHandles) {
				const auto pointer = handle.get();
				const auto actor = pointer.get();
				if (!actor || actor->IsDead() || std::ranges::find(participants, actor->GetFormID()) != participants.end()) {
					continue;
				}
				const float meters = player->GetPosition().GetDistance(actor->GetPosition()) / kUnitsPerMeter;
				const auto  name = Text(actor->GetDisplayFullName());
				if (meters <= nearbyMeters && !name.empty()) {
					nearby.push_back({ { "name", name }, { "distance", meters } });
				}
				if (nearby.size() >= 12) {
					break;
				}
			}
		}
		context["nearby"] = std::move(nearby);
		return context;
	}

	std::string WorldId()
	{
		const auto player = RE::PlayerCharacter::GetSingleton();
		const auto name = player ? Text(player->GetDisplayFullName()) : std::string();
		return name.empty() ? std::string("skyrim") : name;
	}

	void Notify(const std::string& text)
	{
		if (!text.empty()) {
			RE::SendHUDMessage::ShowHUDMessage(text.c_str());
		}
	}

	std::string Name(RE::Actor* actor)
	{
		return Text(actor ? actor->GetDisplayFullName() : nullptr);
	}

	RE::FormID ParseFormId(const std::string& hex)
	{
		try {
			std::size_t end = 0;
			const auto form = std::stoul(hex, &end, 16);
			return end == hex.size() ? static_cast<RE::FormID>(form) : 0;
		} catch (...) {
			return 0;
		}
	}

	RE::Actor* FindByName(const std::string& name, const std::vector<RE::FormID>& participants, float meters)
	{
		if (name.empty()) {
			return nullptr;
		}
		const auto player = RE::PlayerCharacter::GetSingleton();
		if (player && (Name(player) == name || name == "player" || name == "玩家" || name == "你")) {
			return player;
		}
		RE::Actor* match = nullptr;
		for (const auto id : participants) {
			if (const auto actor = RE::TESForm::LookupByID<RE::Actor>(id); CanTalkTo(actor) && Name(actor) == name) {
				if (match && match != actor) {
					return nullptr;
				}
				match = actor;
			}
		}
		if (match) {
			return match;
		}
		if (const auto lists = RE::ProcessLists::GetSingleton(); lists && player) {
			for (auto& handle : lists->highActorHandles) {
				const auto pointer = handle.get();
				const auto actor = pointer.get();
				if (CanTalkTo(actor) && Name(actor) == name &&
					player->GetPosition().GetDistance(actor->GetPosition()) <= meters * kUnitsPerMeter) {
					if (match && match != actor) {
						return nullptr;
					}
					match = actor;
				}
			}
		}
		return match;
	}
}
