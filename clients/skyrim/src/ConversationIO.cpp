#include "Conversation.h"

#include "Config.h"
#include "Game.h"

namespace
{
	// PlaySound reads the clip from memory while it plays, so the buffer must outlive the sound. Two slots let
	// the next line start while the previous buffer is still being released.
	std::string g_clips[2];
	int         g_slot = 0;

	void SleepUnlessStopped(const std::atomic<bool>& stop, std::chrono::milliseconds total)
	{
		const auto until = std::chrono::steady_clock::now() + total;
		while (!stop && std::chrono::steady_clock::now() < until) {
			std::this_thread::sleep_for(50ms);
		}
	}
}

bool Conversation::EnsureServer(const Run& run)
{
	if (http().Get("/health", 1500).Ok()) {
		return true;
	}
	const auto& config = Config::Get();
	if (config.serverCommand.empty()) {
		return false;
	}
	std::wstring        command = config.serverCommand;
	STARTUPINFOW        startup{ sizeof(startup) };
	PROCESS_INFORMATION process{};
	const BOOL          started = CreateProcessW(nullptr, command.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW, nullptr,
				 config.serverDirectory.empty() ? nullptr : config.serverDirectory.c_str(), &startup, &process);
	if (!started) {
		SKSE::log::error("could not start the Animacy server ({})", GetLastError());
		return false;
	}
	CloseHandle(process.hThread);
	CloseHandle(process.hProcess);
	SKSE::log::info("started the Animacy server");
	for (int attempt = 0; attempt < 60 && !run.stop; ++attempt) {
		std::this_thread::sleep_for(300ms);
		if (http().Get("/health", 1000).Ok()) {
			return true;
		}
	}
	return false;
}

void Conversation::Heartbeat(std::shared_ptr<Run> run, std::string session)
{
	while (!run->stop && !run->finished) {
		const auto ui = RE::UI::GetSingleton();
		const bool paused = ui && ui->GameIsPaused();
		http().Post("/v1/sessions/" + session + "/heartbeat", json{ { "paused", paused } }, 3000);
		SleepUnlessStopped(run->stop, 5s);
	}
}

void Conversation::PlayLine(Run& run, const std::string& session, const json& line)
{
	const auto& config = Config::Get();
	const auto  speaker = line.value("speaker", "");
	const auto  text = line.value("text", "");
	const auto  lineId = line.value("line_id", "");
	const double seconds = line.value("duration", 0.0);
	SKSE::GetTaskInterface()->AddTask([caption = speaker + config.Text("：", ": ") + text]() { game::Notify(caption); });

	const auto url = line.value("audio_url", "");
	if (!url.empty() && !line.value("silent", false)) {
		auto audio = http().Get(url, 15000);
		if (audio.Ok() && audio.body.size() > 44 && !run.stop) {
			g_slot = 1 - g_slot;
			g_clips[g_slot] = std::move(audio.body);
			PlaySoundW(reinterpret_cast<LPCWSTR>(g_clips[g_slot].data()), nullptr, SND_MEMORY | SND_ASYNC | SND_NODEFAULT);
		} else {
			SKSE::log::warn("no audio for line {}: HTTP {} {}", lineId, audio.status, audio.error);
		}
	}
	SleepUnlessStopped(run.stop, std::chrono::milliseconds(static_cast<int>(seconds * 1000.0) + 150));
	if (run.stop) {
		return;
	}
	http().Post("/v1/sessions/" + session + "/playback", json{ { "line_id", lineId } }, 5000);
}

void Conversation::RefreshContext(const Run& run, const std::string& session)
{
	const auto meters = Config::Get().nearbyMeters;
	const auto participants = run.participants;
	const auto context = game::OnMainThread([meters, participants]() { return game::ContextJson(meters, participants); }, 2s);
	if (context && !run.stop) {
		http().Post("/v1/sessions/" + session + "/context", json{ { "context", *context } }, 5000);
	}
}
