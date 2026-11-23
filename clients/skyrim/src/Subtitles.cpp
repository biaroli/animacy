#include "Subtitles.h"

namespace
{
	std::atomic<subtitles::Token> g_next{ 0 };

	// The engine may move array entries. The string allocation identifies the owned entry.
	struct VisibleLine
	{
		subtitles::Token token = 0;
		RE::ObjectRefHandle speaker;
		std::string text;
		const char* storage = nullptr;
	};
	VisibleLine g_line;

	auto FindOwned(RE::SubtitleManager& manager)
	{
		return std::ranges::find_if(manager.subtitles, [](const RE::SubtitleInfo& entry) {
			return entry.subtitle.c_str() == g_line.storage && entry.speaker == g_line.speaker &&
				std::string_view(entry.subtitle.c_str()) == g_line.text;
		});
	}

	void ClearLocked(RE::SubtitleManager& manager)
	{
		if (const auto owned = FindOwned(manager); owned != manager.subtitles.end()) {
			manager.subtitles.erase(owned);
		}
		g_line = {};
	}
}

namespace subtitles
{
	Token NextToken()
	{
		return ++g_next;
	}

	bool Show(Token token, RE::FormID id, const std::string& text)
	{
		const auto manager = RE::SubtitleManager::GetSingleton();
		if (!manager || text.empty()) {
			return true;
		}
		const auto ui = RE::UI::GetSingleton();
		if (!ui || ui->GameIsPaused() || ui->IsMenuOpen(RE::DialogueMenu::MENU_NAME)) {
			Clear(token);
			return false;
		}
		RE::BSSpinLockGuard lock(manager->lock);
		const auto owned = FindOwned(*manager);
		if (manager->subtitles.size() > (owned == manager->subtitles.end() ? 0u : 1u)) {
			ClearLocked(*manager);
			return false;
		}
		if (owned != manager->subtitles.end() && g_line.token == token) {
			return true;
		}
		ClearLocked(*manager);
		auto speaker = RE::TESForm::LookupByID<RE::Actor>(id);
		if (!speaker || !speaker->Is3DLoaded()) {
			speaker = RE::PlayerCharacter::GetSingleton();
		}
		if (!speaker) {
			return false;
		}
		RE::SubtitleInfo entry{};
		entry.speaker = speaker->CreateRefHandle();
		entry.subtitle = text.c_str();
		entry.forceDisplay = true;
		g_line = { token, entry.speaker, text, entry.subtitle.c_str() };
		manager->subtitles.push_back(std::move(entry));
		g_line.storage = manager->subtitles.back().subtitle.c_str();
		return true;
	}

	void Clear(Token token)
	{
		if (token != g_line.token) {
			return;
		}
		if (const auto manager = RE::SubtitleManager::GetSingleton()) {
			RE::BSSpinLockGuard lock(manager->lock);
			ClearLocked(*manager);
		} else {
			g_line = {};
		}
	}
}
