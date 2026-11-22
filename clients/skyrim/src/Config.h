#pragma once

// Settings read from Data\SKSE\Plugins\Animacy.ini. Every value has a default, so a missing file still works.
struct Config
{
	std::wstring  host = L"127.0.0.1";
	std::uint16_t port = 4999;
	std::uint32_t talkKey = 0x3D;     // DirectInput scan code; 0x3D is F3
	bool          serverListens = true;  // the server records the microphone while its push-to-talk key is held
	std::wstring  serverCommand;      // command line that starts the Animacy server; empty: start it yourself
	std::wstring  serverDirectory;    // working folder for serverCommand
	float         nearbyMeters = 20.0f;
	std::string   language = "zh";   // language of the notifications this plugin shows

	static const Config& Get();
	static void          Load();

	[[nodiscard]] const char* Text(const char* zh, const char* en) const { return language == "en" ? en : zh; }
};
