#include "Config.h"
#include "Conversation.h"
#include "Events.h"

namespace
{
	void SetupLog()
	{
		auto folder = SKSE::log::log_directory();
		if (!folder) {
			return;
		}
		auto sink = std::make_shared<spdlog::sinks::basic_file_sink_mt>((*folder / "Animacy.log").string(), true);
		auto logger = std::make_shared<spdlog::logger>("animacy", std::move(sink));
		logger->set_level(spdlog::level::info);
		logger->flush_on(spdlog::level::info);
		spdlog::set_default_logger(std::move(logger));
	}

	void OnMessage(SKSE::MessagingInterface::Message* message)
	{
		switch (message->type) {
		case SKSE::MessagingInterface::kDataLoaded:
			events::Register();
			break;
		case SKSE::MessagingInterface::kPreLoadGame:
		case SKSE::MessagingInterface::kNewGame:
			Conversation::Get().Stop();
			break;
		default:
			break;
		}
	}
}

SKSEPluginLoad(const SKSE::LoadInterface* skse)
{
	SKSE::Init(skse, false);
	SetupLog();
	SKSE::log::info("Animacy game client {} on {}", "0.1.0", skse->RuntimeVersion().string());
	Config::Load();
	SKSE::GetMessagingInterface()->RegisterListener(OnMessage);
	return true;
}
