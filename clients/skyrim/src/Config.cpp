#include "Config.h"

namespace
{
	Config g_config;

	std::wstring ReadString(const wchar_t* file, const wchar_t* section, const wchar_t* key, const std::wstring& fallback)
	{
		wchar_t buffer[2048]{};
		GetPrivateProfileStringW(section, key, fallback.c_str(), buffer, static_cast<DWORD>(std::size(buffer)), file);
		return buffer;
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
	const wchar_t* file = L"Data\\SKSE\\Plugins\\Animacy.ini";
	Config         config;
	config.host = ReadString(file, L"Server", L"Host", config.host);
	config.port = static_cast<std::uint16_t>(GetPrivateProfileIntW(L"Server", L"Port", config.port, file));
	config.serverCommand = ReadString(file, L"Server", L"Command", L"");
	config.serverDirectory = ReadString(file, L"Server", L"Directory", L"");
	config.serverListens = GetPrivateProfileIntW(L"Voice", L"ServerPushToTalk", 1, file) != 0;
	config.talkKey = GetPrivateProfileIntW(L"Controls", L"TalkKey", static_cast<int>(config.talkKey), file);
	config.nearbyMeters = static_cast<float>(GetPrivateProfileIntW(L"Context", L"NearbyMeters", 20, file));
	config.language = Narrow(ReadString(file, L"General", L"Language", L"zh"));
	if (config.language != "en") {
		config.language = "zh";
	}
	g_config = std::move(config);
	SKSE::log::info("config: {}:{} talk key 0x{:X} server push-to-talk {} start command {}",
		Narrow(g_config.host), g_config.port, g_config.talkKey, g_config.serverListens,
		g_config.serverCommand.empty() ? "none" : "set");
}
