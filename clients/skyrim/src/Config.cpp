#include "Config.h"

namespace
{
	Config         g_config;
	std::filesystem::path g_file;

	std::wstring ReadString(const wchar_t* section, const wchar_t* key, const std::wstring& fallback)
	{
		wchar_t buffer[2048]{};
		GetPrivateProfileStringW(section, key, fallback.c_str(), buffer, static_cast<DWORD>(std::size(buffer)), g_file.c_str());
		return buffer;
	}

	int ReadInt(const wchar_t* section, const wchar_t* key, int fallback)
	{
		return static_cast<int>(GetPrivateProfileIntW(section, key, fallback, g_file.c_str()));
	}

	bool ReadBool(const wchar_t* section, const wchar_t* key, bool fallback)
	{
		return ReadInt(section, key, fallback ? 1 : 0) != 0;
	}

	float ReadPercent(const wchar_t* section, const wchar_t* key, int fallback, int low, int high)
	{
		return static_cast<float>(std::clamp(ReadInt(section, key, fallback), low, high)) / 100.0f;
	}

	std::string Narrow(const std::wstring& text)
	{
		if (text.empty()) {
			return {};
		}
		const int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
		std::string out(static_cast<std::size_t>(size), '\0');
		WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), size, nullptr, nullptr);
		return out;
	}
}

const Config& Config::Get()
{
	return g_config;
}

void Config::Load()
{
	std::wstring executable(32768, L'\0');
	const auto length = GetModuleFileNameW(nullptr, executable.data(), static_cast<DWORD>(executable.size()));
	if (length && length < executable.size()) {
		executable.resize(length);
		g_file = std::filesystem::path(executable).parent_path();
	}
	g_file /= L"Data\\SKSE\\Plugins\\Animacy.ini";
	Config c;
	c.host = ReadString(L"Server", L"Host", c.host);
	const int port = ReadInt(L"Server", L"Port", c.port);
	if (port >= 1 && port <= 65535) {
		c.port = static_cast<std::uint16_t>(port);
	}
	c.serverCommand = ReadString(L"Server", L"Command", L"");
	c.serverDirectory = ReadString(L"Server", L"Directory", L"");
	c.chatKey = static_cast<std::uint32_t>(ReadInt(L"Controls", L"ChatKey", static_cast<int>(c.chatKey)));
	c.talkKey = static_cast<std::uint32_t>(ReadInt(L"Controls", L"TalkKey", 0));
	c.serverListens = ReadBool(L"Voice", L"ServerPushToTalk", true);
	c.volume = ReadPercent(L"Voice", L"Volume", 100, 0, 200);
	c.spatial = ReadBool(L"Voice", L"Spatial", true);
	c.lipSync = ReadBool(L"Face", L"LipSync", true);
	c.lipStrength = ReadPercent(L"Face", L"LipStrength", 80, 0, 150);
	c.headTracking = ReadBool(L"Face", L"HeadTracking", true);
	c.textInput = ReadBool(L"TextInput", L"Enabled", ReadBool(L"Overlay", L"Enabled", true));
	c.overlayScale = ReadPercent(L"TextInput", L"Scale", ReadInt(L"Overlay", L"Scale", 100), 50, 250);
	c.fontPath = ReadString(L"TextInput", L"FontPath", ReadString(L"Overlay", L"FontPath", L""));
	c.givePower = ReadBool(L"Magic", L"GivePower", true);
	c.giveSpell = ReadBool(L"Magic", L"GiveSpell", true);
	c.nearbyMeters = static_cast<float>(std::clamp(ReadInt(L"Context", L"NearbyMeters", 20), 1, 200));
	c.language = Narrow(ReadString(L"General", L"Language", L"auto"));
	if (c.language != "zh" && c.language != "en") {
		c.language = "auto";
	}
	g_config = std::move(c);
	SKSE::log::info("config: {}:{} chat key 0x{:X} talk key 0x{:X} push-to-talk {} spatial {} lips {} text input {}",
		Narrow(g_config.host), g_config.port, g_config.chatKey, g_config.talkKey, g_config.serverListens,
		g_config.spatial, g_config.lipSync, g_config.textInput);
}

void Config::ResolveLanguage()
{
	if (g_config.language != "auto") {
		return;
	}
	std::string game;
	if (const auto ini = RE::INISettingCollection::GetSingleton()) {
		if (const auto setting = ini->GetSetting("sLanguage:General"); setting && setting->GetString()) {
			game = setting->GetString();
		}
	}
	std::ranges::transform(game, game.begin(), [](unsigned char c) { return static_cast<char>(std::toupper(c)); });
	g_config.language = game == "CHINESE" ? "zh" : "en";
	SKSE::log::info("language: {} (game says '{}')", g_config.language, game);
}
