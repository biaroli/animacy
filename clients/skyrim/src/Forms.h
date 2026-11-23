#pragma once

// Records in Animacy.esp (built by tools/build_plugin.py). The local ids here must match that script;
// tests/test_skyrim_plugin_file.py checks both sides.
namespace forms
{
	inline constexpr const char* kPlugin = "Animacy.esp";

	inline constexpr RE::FormID kActiveGlobal = 0x800;
	inline constexpr RE::FormID kParticipantFaction = 0x801;
	inline constexpr RE::FormID kEffect = 0x803;
	inline constexpr RE::FormID kPower = 0x804;
	inline constexpr RE::FormID kSpell = 0x805;
	inline constexpr RE::FormID kTopicStart = 0x811;
	inline constexpr RE::FormID kInfoStart = 0x812;
	inline constexpr RE::FormID kTopicJoin = 0x814;
	inline constexpr RE::FormID kInfoJoin = 0x815;
	inline constexpr RE::FormID kTopicLeave = 0x817;
	inline constexpr RE::FormID kInfoLeave = 0x818;

	// Skyrim.esm
	inline constexpr RE::FormID kDialogueFollowerQuest = 0x000750BA;

	template <class T>
	T* Get(RE::FormID localId)
	{
		const auto data = RE::TESDataHandler::GetSingleton();
		return data ? data->LookupForm<T>(localId, kPlugin) : nullptr;
	}

	// Full form id of a record in Animacy.esp in this load order, or 0 when the plugin is not active.
	RE::FormID Full(RE::FormID localId);

	// Names in the game's language, the mark on people in the conversation, and the power and spell.
	void Prepare();
	bool Loaded();

	void SetActive(bool active);
	void MarkParticipant(RE::Actor* actor, bool inConversation);
	void ClearMarks();  // after loading a save: nobody is in a conversation
	void GiveMagic();
}
