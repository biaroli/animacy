#include "Game.h"

namespace
{
	constexpr float kUnitsPerMeter = 70.0f;

	std::string Text(const char* value)
	{
		return value ? std::string(value) : std::string();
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
			}
		}
		return row;
	}

	json ContextJson(float nearbyMeters, const std::vector<RE::FormID>& participants)
	{
		json context = json::object();
		const auto player = RE::PlayerCharacter::GetSingleton();
		if (!player) {
			return context;
		}
		std::string place;
		if (const auto location = player->GetCurrentLocation()) {
			place = Text(location->GetName());
		}
		const auto cell = player->GetParentCell();
		if (place.empty() && cell) {
			place = Text(cell->GetName());
		}
		if (!place.empty()) {
			context["location"] = place;
		}
		if (const auto calendar = RE::Calendar::GetSingleton()) {
			context["hour"] = static_cast<int>(calendar->GetHour());
			context["game_days"] = calendar->GetDaysPassed();
		}
		if (cell && !cell->IsInteriorCell()) {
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
}
