#pragma once

// Settings read from Data\SKSE\Plugins\Animacy.ini. Every value has a default, so a missing file still works.
struct Config
{
	std::wstring  host = L"127.0.0.1";
	std::uint16_t port = 4998;
	std::wstring  serverCommand;    // empty uses the service bundled with the plugin
	std::wstring  serverDirectory;  // working folder for serverCommand

	std::uint32_t chatKey = 0x1C;   // DirectInput scan code; 0x1C is Enter. Opens the chat box.
	std::uint32_t talkKey = 0;      // optional key that starts or joins a conversation with the NPC you look at

	bool  serverListens = true;     // the server records the microphone while its push-to-talk key is held
	float volume = 1.0f;
	bool  spatial = true;           // voices come from where the NPC stands
	bool  lipSync = true;
	float lipStrength = 0.8f;
	bool  headTracking = true;      // people in the conversation look at whoever speaks

	bool         textInput = true;
	float        overlayScale = 1.0f;
	std::wstring fontPath;          // empty: Microsoft YaHei, then other system fonts

	bool givePower = true;
	bool giveSpell = true;

	float       nearbyMeters = 20.0f;
	std::string language = "auto";  // auto follows the game's language

	static const Config& Get();
	static void          Load();
	static void          ResolveLanguage();  // after the game's settings are loaded

	[[nodiscard]] bool        Chinese() const { return language != "en"; }
	[[nodiscard]] const char* Text(const char* zh, const char* en) const { return Chinese() ? zh : en; }
};
