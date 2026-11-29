#include "Http.h"
#include "Dialogue.h"
#include <iostream>

int main(int argc, char** argv)
{
	if (argc != 2) return 2;
	try {
		Http http(L"127.0.0.1", static_cast<std::uint16_t>(std::stoi(argv[1])));
		std::atomic_bool stopped = false;
		json roster = { { { "name", "Sole Survivor" }, { "is_player", true } }, { { "name", "Piper" } } };
		json request{ { "actors", roster }, { "game", "fallout4" }, { "world_id", "fallout4-replay" },
			{ "options", { { "listen", "ptt" }, { "voice_handoff", true }, { "actions", { "wait_here" } } } } };
		RunDialogue(http, request, { stopped, [&] {
			return DialogueScene{ { { "actors", roster }, { "context", { { "location", "Diamond City" } } } }, false };
		}, [](std::string message) { std::cout << message << std::endl; },
		[&](json actions) {
			for (const auto& action : actions) {
				if (action.value("name", "") == "wait_here") {
					std::cout << "WAIT " << action.dump() << std::endl;
					stopped = true;
				}
			}
		} });
		return stopped ? 0 : 1;
	} catch (const std::exception& error) {
		std::cerr << error.what() << std::endl;
		return 1;
	}
}
