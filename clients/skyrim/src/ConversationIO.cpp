#include "Conversation.h"

#include "Config.h"
#include "Game.h"
#include "Overlay.h"
#include "Voice.h"

namespace
{
	json Parse(const HttpResponse& reply)
	{
		auto body = json::parse(reply.body, nullptr, false);
		return body.is_object() ? std::move(body) : json::object();
	}

	bool Animacy(const HttpResponse& reply)
	{
		const auto info = Parse(reply);
		return reply.Ok() && info.value("name", "") == "animacy" &&
			std::ranges::any_of(info.value("protocols", json::array()),
				[](const auto& protocol) { return protocol == "native_v1"; }) &&
			info.value("capabilities", json::object()).value("voice_handoff", false);
	}

	std::filesystem::path BundledServer()
	{
		HMODULE module = nullptr;
		if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
				reinterpret_cast<LPCWSTR>(&BundledServer), &module)) {
			return {};
		}
		std::wstring path(32768, L'\0');
		const auto length = GetModuleFileNameW(module, path.data(), static_cast<DWORD>(path.size()));
		if (!length || length >= path.size()) {
			return {};
		}
		path.resize(length);
		return std::filesystem::path(path).parent_path() / L"Animacy" / L"Service" / L"AnimacyService.exe";
	}
}

void Conversation::WarmServer()
{
	std::thread([this] {
		try {
			const Run startup;
			EnsureServer(startup);
		} catch (const std::exception& error) {
			SKSE::log::warn("server startup: {}", error.what());
		}
	}).detach();
}

bool Conversation::EnsureServer(const Run& run)
{
	std::lock_guard start(startup_);
	const auto found = http().Get("/v1/info", 1100);
	if (Animacy(found)) {
		return true;
	}
	const auto& config = Config::Get();
	if (found.status || run.stop) {
		if (found.status) {
			SKSE::log::warn("port {} answered without the Animacy native API", config.port);
		}
		return false;
	}
	std::wstring command = config.serverCommand;
	std::wstring directory = config.serverDirectory;
	std::filesystem::path bundled;
	if (command.empty()) {
		if (config.host != L"127.0.0.1" && config.host != L"localhost") {
			return false;
		}
		bundled = BundledServer();
		std::error_code error;
		if (bundled.empty() || !std::filesystem::is_regular_file(bundled, error)) {
			return false;
		}
		command = std::format(L"\"{}\" serve --host 127.0.0.1 --port {} --game {} --parent-pid {}",
			bundled.wstring(), config.port, REL::Module::IsVR() ? L"skyrimvr" : L"skyrim", GetCurrentProcessId());
		directory = bundled.parent_path().wstring();
	}
	STARTUPINFOW startup{ sizeof(startup) };
	PROCESS_INFORMATION process{};
	if (!CreateProcessW(bundled.empty() ? nullptr : bundled.c_str(), command.data(), nullptr, nullptr, FALSE,
			CREATE_NO_WINDOW, nullptr, directory.empty() ? nullptr : directory.c_str(), &startup, &process)) {
		SKSE::log::error("could not start the Animacy server ({})", GetLastError());
		return false;
	}
	CloseHandle(process.hThread);
	CloseHandle(process.hProcess);
	const auto deadline = std::chrono::steady_clock::now() + 20s;
	while (!run.stop && std::chrono::steady_clock::now() < deadline) {
		if (Animacy(http().Get("/v1/info", 800))) {
			return true;
		}
		std::this_thread::sleep_for(250ms);
	}
	return false;
}

void Conversation::SetPaused(Run& run, bool paused)
{
	std::lock_guard lock(run.mutex);
	run.paused = paused;
	if (run.playback && !run.inputInFlight) {
		const bool blocked = run.playback->subtitleBlocked;
		voice::Pause(run.playback->clip, paused || blocked, !blocked);
	}
}

bool Conversation::CaptureContext(const std::shared_ptr<Run>& run, const std::string& route, json& previous,
	bool& gamePaused)
{
	std::vector<RE::FormID> ids;
	{
		std::lock_guard lock(run->mutex);
		ids = run->participants;
	}
	const auto meters = Config::Get().nearbyMeters;
	const auto scene = game::OnMainThread([ids, meters] {
		const auto ui = RE::UI::GetSingleton();
		return json{ { "context", game::ContextJson(meters, ids) }, { "actors", game::ActorsJson(ids) },
			{ "paused", ui && ui->GameIsPaused() } };
	}, 220ms);
	if (!scene || run->stop) {
		return false;
	}
	gamePaused = scene->value("paused", false);
	json state{ { "context", (*scene)["context"] } };
	const auto& roster = (*scene)["actors"];
	if (roster.size() >= 2) {
		state["actors"] = roster;
	}
	if (state != previous) {
		const auto response = http().Post(route + "/context", state, 1000);
		if (response.Ok()) {
			previous = std::move(state);
		} else if (response.status == 404 || response.status == 409) {
			run->stop = true;
		}
	}
	return !run->stop;
}

bool Conversation::SendInput(const std::shared_ptr<Run>& run, const std::string& route, json packet)
{
	std::shared_ptr<Playback> playback;
	{
		std::lock_guard lock(run->mutex);
		if (run->stop) {
			return false;
		}
		run->inputInFlight = true;
		playback = run->playback;
		if (playback && !playback->interrupted) {
			voice::Pause(playback->clip, true, !playback->subtitleBlocked);
			packet["playback"] = { { "line_id", playback->id } };
			if (!playback->completed) {
				const double heard = playback->clip ? voice::Position(playback->clip) : playback->elapsed;
				packet["playback"]["played_ms"] = heard * 1000.0;
			}
		}
	}

	auto reply = http().Post(route + "/input", packet, 2200);
	if (reply.status == 409 && Parse(reply).value("code", "") == "stale_line" && packet.contains("playback")) {
		packet.erase("playback");
		reply = http().Post(route + "/input", packet, 2200);
	}
	{
		std::lock_guard lock(run->mutex);
		run->inputInFlight = false;
		if (playback && reply.Ok()) {
			playback->interrupted = true;
			voice::Stop(playback->clip);
		} else if (playback) {
			voice::Pause(playback->clip, run->paused || playback->subtitleBlocked, !playback->subtitleBlocked);
		}
	}
	return reply.Ok();
}

void Conversation::Control(const std::shared_ptr<Run>& run, const std::string& route, std::stop_token stop)
{
	using Clock = std::chrono::steady_clock;
	auto nextScene = Clock::time_point{};
	auto nextHeartbeat = Clock::time_point{};
	json previous;
	bool gamePaused = false;
	bool voicePaused = false;
	bool wasTyping = false;
	while (!run->stop && !stop.stop_requested()) {
		const auto now = Clock::now();
		if (now >= nextScene) {
			CaptureContext(run, route, previous, gamePaused);
			nextScene = now + 750ms;
		}
		const bool typing = overlay::Typing();
		if ((now >= nextHeartbeat || typing != wasTyping) && !run->stop) {
			http().Post(route + "/heartbeat", { { "paused", gamePaused || typing } }, 1000);
			nextHeartbeat = now + 4s;
			wasTyping = typing;
		}
		if (run->stop || stop.stop_requested()) {
			break;
		}

		json heard = json::object();
		if (run->voiceHandoff) {
			const auto reply = http().Get(route + "/voice", 800);
			if (reply.Ok()) {
				const auto body = Parse(reply);
				voicePaused = body.value("paused", false);
				if (body.contains("input") && body["input"].is_object()) {
					heard = body["input"];
				}
			}
		}
		SetPaused(*run, gamePaused || voicePaused || typing);

		Input typed;
		{
			std::lock_guard lock(run->mutex);
			if (!run->inputs.empty()) {
				typed = run->inputs.front();
			}
		}
		if (!heard.empty() || !typed.id.empty()) {
			CaptureContext(run, route, previous, gamePaused);
			if (!heard.empty()) {
				SendInput(run, route, { { "voice_input_id", heard.value("id", "") } });
			} else if (SendInput(run, route, { { "request_id", typed.id }, { "text", typed.text } })) {
				std::lock_guard lock(run->mutex);
				run->inputs.pop_front();
			}
		}
		std::this_thread::sleep_for(heard.empty() ? 80ms : 30ms);
	}
}

void Conversation::PlayLine(const std::shared_ptr<Run>& run, const std::string& route, const json& line)
{
	const auto id = line.value("line_id", "");
	if (id.empty()) {
		return;
	}
	if (run->playedLine != id) {
		const auto text = std::make_shared<const std::string>(line.value("text", ""));
		const auto speakerId = game::ParseFormId(line.value("speaker_ref_id", ""));
		const auto seconds = std::clamp(line.value("duration", 0.0), 0.2, 120.0);
		if (run->stop) {
			return;
		}
		auto output = std::make_shared<Playback>();
		output->id = id;
		output->subtitle = subtitles::NextToken();
		{
			std::lock_guard lock(run->mutex);
			run->playback = output;
		}

		const auto url = line.value("audio_url", "");
		if (url.starts_with("/v1/audio/") && !line.value("silent", false)) {
			const auto response = http().Get(url, 4000);
			auto pcm = response.Ok() ? audio::ParseWav(response.body) : std::nullopt;
			if (pcm) {
				const auto& config = Config::Get();
				auto track = config.lipSync ? lips::Analyze(pcm->samples, pcm->rate, config.lipStrength) : lips::Track{};
				std::lock_guard lock(run->mutex);
				if (!output->interrupted && !run->stop) {
					output->clip = voice::Play(std::move(*pcm), std::move(track), speakerId, true);
				}
			} else {
				SKSE::log::warn("no playable audio for line {}", id);
			}
		}

		auto previous = std::chrono::steady_clock::now();
		auto nextSubtitle = previous;
		while (!run->stop) {
			const auto now = std::chrono::steady_clock::now();
			if (now >= nextSubtitle && !output->subtitleQueued.exchange(true)) {
				game::Later([run, output, speakerId, text] {
					std::lock_guard lock(run->mutex);
					output->subtitleQueued = false;
					if (run->stop || output->interrupted || output->completed) {
						return;
					}
					const bool blocked = !subtitles::Show(output->subtitle, speakerId, *text);
					if (blocked && !output->subtitleBlocked) {
						SKSE::log::info("line {} paused for game dialogue or menus", output->id);
					}
					output->subtitleBlocked = blocked;
					voice::Pause(output->clip, run->paused || run->inputInFlight || blocked, !blocked);
				});
				nextSubtitle = now + 32ms;
			}
			{
				std::lock_guard lock(run->mutex);
				const bool paused = run->paused || run->inputInFlight || output->subtitleBlocked;
				if (!paused) {
					output->elapsed += std::chrono::duration<double>(now - previous).count();
				}
				previous = now;
				const bool finished = output->clip ? !voice::Playing(output->clip) : output->elapsed >= seconds;
				if (output->interrupted || (finished && !paused)) {
					output->completed = !output->interrupted;
					break;
				}
			}
			std::this_thread::sleep_for(20ms);
		}
		game::Later([token = output->subtitle] { subtitles::Clear(token); });

		bool interrupted = false;
		{
			std::lock_guard lock(run->mutex);
			interrupted = output->interrupted;
			if (interrupted || run->stop) {
				run->playback.reset();
			}
		}
		if (run->stop) {
			const auto played = output->clip ? voice::Position(output->clip) : output->elapsed;
			voice::Stop(output->clip);
			if (played > 0.0) {
				http().Post(route + "/playback", { { "line_id", id }, { "played_ms", played * 1000.0 } }, 1200);
			}
			return;
		}
		if (interrupted) {
			return;
		}
		run->playedLine = id;
	}

	const auto ack = http().Post(route + "/playback", { { "line_id", id } }, 1500);
	bool preempted = false;
	{
		std::lock_guard lock(run->mutex);
		if (const auto output = run->playback; output && output->id == id) {
			preempted = output->interrupted;
			if (ack.Ok() || ack.status == 409) {
				run->playback.reset();
			}
		}
	}
	if (ack.Ok() && !preempted && run->appliedLine != id) {
		run->appliedLine = id;
		ApplyActions(run, line.value("actions", json::array()));
	}
}
