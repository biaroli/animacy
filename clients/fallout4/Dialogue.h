#pragma once

#include <atomic>
#include <functional>
#include <nlohmann/json.hpp>

class Http;

struct DialogueScene
{
	nlohmann::json update;
	bool paused;
};

struct DialogueGame
{
	const std::atomic_bool& stopped;
	std::function<DialogueScene()> scene;
	std::function<void(std::string)> notice;
	std::function<void(nlohmann::json)> actions;
};

void RunDialogue(Http& http, const nlohmann::json& request, const DialogueGame& game);
